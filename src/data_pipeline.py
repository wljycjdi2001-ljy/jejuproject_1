"""데이터 엔진: 센터에서 내려받은 CSV(또는 시험용 데이터)를 DuckDB에 적재하고 분석용 뷰를 만든다.

센터 이용 방식 (대회 공식 안내)
- 에이전트는 센터 데이터 시스템에 직접 연결할 수 없다.
- 이용자가 센터 화면에서 표를 골라 **한 달씩 CSV로 내려받아** 에이전트에 넣는다.
  (컬럼명 영어, UTF-8. 운영자에게 여러 달을 미리 받아 둘 수도 있음)
→ 여러 개의 월별 CSV를 한꺼번에 받아, 컬럼을 보고 1-32/1-08을 자동 판별해 합친다.

실행: python -m src.data_pipeline [--source auto|raw|synthetic]
  - raw: data/raw/ 안의 CSV·parquet 전부 (파일 이름은 상관없음)
  - synthetic: 시험용 데이터
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import duckdb

from . import seeder
from .config import BC_COLUMNS, BC_TABLE, LC_COLUMNS, LC_TABLE, ROOT, get_paths

LC_TYPES = {c: "VARCHAR" for c in LC_COLUMNS} | {"amount": "BIGINT", "cnt": "INTEGER"}
BC_TYPES = {c: "VARCHAR" for c in BC_COLUMNS} | {"user_cnt": "INTEGER", "use_cnt": "INTEGER", "use_amt": "BIGINT"}

# 분석에 꼭 필요한 컬럼 (센터 화면에서 일부 컬럼만 골라 받았을 때를 대비해 나머지는 비워 둠)
LC_REQUIRED = ["base_ymd", "zip_code", "card_nm", "biz_nm", "amount", "cnt", "emd"]
BC_REQUIRED = ["base_year_month", "city", "bjd", "biz_cd", "biz_nm", "tour_type", "use_amt", "use_cnt"]
# 없으면 다른 컬럼에서 만들어 넣는 컬럼
LC_DERIVED = {"pt_year": "substr(base_ymd, 1, 4)", "pt_month": "substr(base_ymd, 5, 2)"}
BC_DERIVED = {"pt_year": "substr(base_year_month, 1, 4)", "pt_month": "substr(base_year_month, 5, 2)"}

DEFAULT_MAPPING = ROOT / "data" / "mapping"


class SchemaError(ValueError):
    """입력 파일의 컬럼이 명세서와 맞지 않을 때."""


@dataclass
class FileReport:
    path: str
    kind: str            # "lc" | "bc" | "unknown"
    columns: list[str]
    missing_required: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 파일 읽기·판별
def _q(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _reader(paths: list[Path]) -> str:
    if all(p.suffix == ".parquet" for p in paths):
        return f"read_parquet([{', '.join(map(_q, paths))}], union_by_name=true)"
    if any(p.suffix == ".parquet" for p in paths):
        raise SchemaError("CSV와 parquet을 한 번에 섞어 넣을 수 없습니다.")
    return (f"read_csv([{', '.join(map(_q, paths))}], header=true, all_varchar=true, "
            f"union_by_name=true, encoding='utf-8')")


def _columns(con, paths: list[Path]) -> list[str]:
    return [r[0].strip().lower() for r in con.execute(f"DESCRIBE SELECT * FROM {_reader(paths)}").fetchall()]


def inspect_file(path: str | Path, con: duckdb.DuckDBPyConnection | None = None) -> FileReport:
    """컬럼을 보고 1-32(탐나는전)인지 1-08(비씨카드 읍면동)인지 판별한다."""
    path = Path(path)
    own = con is None
    con = con or duckdb.connect()
    try:
        cols = _columns(con, [path])
    except duckdb.Error as e:
        return FileReport(str(path), "unknown", [], [f"읽기 실패: {e}"])
    finally:
        if own:
            con.close()
    lc_hit = len(set(LC_REQUIRED) & set(cols))
    bc_hit = len(set(BC_REQUIRED) & set(cols))
    if lc_hit == 0 and bc_hit == 0:
        return FileReport(str(path), "unknown", cols)
    if lc_hit >= bc_hit:
        return FileReport(str(path), "lc", cols, [c for c in LC_REQUIRED if c not in cols])
    return FileReport(str(path), "bc", cols, [c for c in BC_REQUIRED if c not in cols])


def classify(files: list[str | Path]) -> tuple[list[Path], list[Path], list[FileReport]]:
    """여러 파일을 1-32/1-08로 나눈다. 필수 컬럼이 빠진 파일은 SchemaError."""
    con = duckdb.connect()
    reports = [inspect_file(f, con) for f in files]
    con.close()
    problems = []
    for r in reports:
        name = Path(r.path).name
        if r.kind == "unknown" and r.missing_required:      # 읽기 자체가 실패
            problems.append(f"{name}: 파일을 읽을 수 없습니다")
        elif r.kind == "unknown":
            problems.append(f"{name}: 탐나는전(1-32)이나 카드 이용 현황(읍면동)_v02(1-08) 파일이 아닙니다")
        elif r.missing_required:
            problems.append(f"{name}: 필수 컬럼이 없습니다 {r.missing_required} — 센터 화면에서 이 컬럼을 포함해 다시 내려받아 주세요")
    if problems:
        raise SchemaError("\n".join(problems))
    lc = [Path(r.path) for r in reports if r.kind == "lc"]
    bc = [Path(r.path) for r in reports if r.kind == "bc"]
    return lc, bc, reports


def _select(cols: list[str], types: dict[str, str], derived: dict[str, str]) -> str:
    parts = []
    for c, t in types.items():
        if c in cols:
            parts.append(f"CAST(NULLIF(TRIM(CAST({c} AS VARCHAR)), '') AS {t}) AS {c}")
        elif c in derived:
            parts.append(f"CAST({derived[c]} AS {t}) AS {c}")
        else:
            parts.append(f"CAST(NULL AS {t}) AS {c}")
    return ", ".join(parts)


def _load(con, table: str, files: list[Path], types, required, derived) -> None:
    if not files:
        con.execute(f"CREATE TABLE {table} ({', '.join(f'{c} {t}' for c, t in types.items())})")
        return
    cols = _columns(con, files)
    missing = [c for c in required if c not in cols]
    if missing:
        raise SchemaError(f"{table}: 필수 컬럼이 없습니다 → {missing}")
    # 같은 달을 두 번 올려도 중복되지 않게: '모든 파일에 있는 컬럼'이 모두 같은 행은 한 번만 넣는다.
    #  - 선택 컬럼(시장명 등)이 어떤 파일에는 없으면 그 컬럼은 비교에서 빼고, 있는 값을 쓴다(두 번 더해지지 않게).
    #  - 모든 파일에 있는 선택 컬럼은 비교에 넣는다(같은 날·같은 금액이라도 시장이 다르면 다른 행).
    #  - 지역·행 수 때문에 같은 날을 여러 파일로 나눠 받아도 다른 행이므로 모두 들어간다.
    common = set.intersection(*(set(_columns(con, [f])) for f in files))
    key = [c for c in types if c in required or c in common or c in derived]
    outer = ", ".join(c if c in key else f"any_value({c}) AS {c}" for c in types)
    con.execute(f"""
        CREATE TABLE {table} AS
        SELECT {outer} FROM (SELECT {_select(cols, types, derived)} FROM {_reader(files)})
        GROUP BY {", ".join(key)}""")


# ---------------------------------------------------------------------------
# 데이터베이스 생성
def build_from_files(lc_files: list[Path], bc_files: list[Path], db_path: Path, *,
                     mapping_dir: Path = DEFAULT_MAPPING, region_xwalk: Path | None = None,
                     source: str = "upload") -> dict:
    """파일 목록으로 데이터베이스를 새로 만든다. 반환값: 데이터 품질 요약."""
    if not lc_files:
        raise SchemaError("탐나는전(1-32) 파일이 없습니다.")
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        _load(con, LC_TABLE, lc_files, LC_TYPES, LC_REQUIRED, LC_DERIVED)
        _load(con, BC_TABLE, bc_files, BC_TYPES, BC_REQUIRED, BC_DERIVED)
        _load_crosswalks(con, mapping_dir, region_xwalk)
        _create_views(con)
        valid = con.execute("SELECT count(*) FROM vw_lc_daily").fetchone()[0]
        if not valid:
            raise SchemaError("탐나는전 파일에 분석할 수 있는 행이 없습니다(금액·건수가 모두 0이거나 비어 있음). "
                              "센터 화면에서 금액(amount)·건수(cnt) 컬럼을 포함해 다시 내려받아 주세요.")
        quality = _data_quality(con, source, len(lc_files), len(bc_files))
        con.execute("CREATE TABLE meta_build (key VARCHAR, value VARCHAR)")
        con.executemany("INSERT INTO meta_build VALUES (?, ?)", [
            ("source", source),
            ("synthetic", str(source == "synthetic").lower()),
            ("built_at", datetime.now().isoformat(timespec="seconds")),
            ("lc_files", ", ".join(p.name for p in lc_files)),
            ("bc_files", ", ".join(p.name for p in bc_files)),
        ])
        con.execute("CHECKPOINT")
    except BaseException:
        con.close()
        tmp.unlink(missing_ok=True)          # 실패하면 만들던 파일을 남기지 않는다
        raise
    con.close()
    db_path.unlink(missing_ok=True)
    tmp.rename(db_path)
    return quality


def _data_files(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in (".csv", ".parquet"))


def resolve_source(data_dir=None, source: str = "auto") -> str:
    paths = get_paths(data_dir)
    has_raw = bool(_data_files(paths.raw))
    if source == "auto":
        return "raw" if has_raw else "synthetic"
    if source == "raw" and not has_raw:
        raise FileNotFoundError(f"원본 데이터가 없습니다: {paths.raw}에 센터에서 받은 CSV를 넣어 주세요.")
    return source


def build(source: str = "auto", data_dir: str | Path | None = None) -> dict:
    """프로젝트 데이터 폴더 기준으로 데이터베이스를 만든다."""
    paths = get_paths(data_dir)
    source = resolve_source(data_dir, source)
    mapping = paths.mapping if (paths.mapping / "biz_crosswalk.csv").exists() else DEFAULT_MAPPING
    if source == "synthetic":
        base = paths.synthetic
        if not (base / "tb_local_currency.parquet").exists():
            seeder.generate(base)
        return build_from_files(
            [base / "tb_local_currency.parquet"], [base / "tb_bc_jeju_emd_v02.parquet"], paths.db,
            mapping_dir=mapping, region_xwalk=base / "region_crosswalk.csv", source="synthetic")
    lc, bc, _ = classify(_data_files(paths.raw))
    return build_from_files(lc, bc, paths.db, mapping_dir=mapping,
                            region_xwalk=paths.mapping / "region_crosswalk.csv", source="raw")


def _load_crosswalks(con, mapping_dir: Path, region_xwalk: Path | None) -> None:
    con.execute(f"""
        CREATE TABLE crosswalk_biz AS
        SELECT lc_biz_nm, NULLIF(TRIM(bc_biz_cd), '') AS bc_biz_cd
        FROM read_csv({_q(Path(mapping_dir) / 'biz_crosswalk.csv')}, header=true, all_varchar=true)
    """)
    if region_xwalk is not None and Path(region_xwalk).exists():
        con.execute(f"""
            CREATE TABLE crosswalk_region AS
            SELECT emd, city, bjd, CAST(COALESCE(NULLIF(weight, ''), '1') AS DOUBLE) AS weight
            FROM read_csv({_q(Path(region_xwalk))}, header=true, all_varchar=true)
        """)
    else:
        # 연결표가 없으면: 1-32 emd와 1-08 bjd 이름이 같고, 그 이름이 한 곳뿐인 경우만 연결
        con.execute(f"""
            CREATE TABLE crosswalk_region AS
            WITH b AS (SELECT DISTINCT city, bjd FROM {BC_TABLE}),
                 u AS (SELECT bjd FROM b GROUP BY bjd HAVING count(*) = 1)
            SELECT DISTINCT l.emd, b.city, b.bjd, 1.0 AS weight
            FROM (SELECT DISTINCT emd FROM {LC_TABLE}) l
            JOIN b ON l.emd = b.bjd JOIN u ON u.bjd = b.bjd
        """)


def _create_views(con) -> None:
    con.execute(f"""
        CREATE VIEW vw_lc_daily AS
        SELECT CAST(strptime(base_ymd, '%Y%m%d') AS DATE) AS d,
               substr(base_ymd, 1, 6) AS ym,
               zip_code, card_nm, biz_cd, biz_nm, induty, emd, mrkt_nm,
               amount, cnt, amount::DOUBLE / cnt AS unit_price
        FROM {LC_TABLE}
        WHERE cnt > 0 AND amount > 0
    """)
    con.execute("""
        CREATE VIEW vw_lc_monthly_area AS
        SELECT l.ym, r.city, r.bjd, x.bc_biz_cd AS biz_cd,
               SUM(l.amount * r.weight) AS amount, SUM(l.cnt * r.weight) AS cnt
        FROM vw_lc_daily l
        JOIN crosswalk_region r USING (emd)
        JOIN crosswalk_biz x ON l.biz_nm = x.lc_biz_nm
        WHERE x.bc_biz_cd IS NOT NULL
        GROUP BY ALL
    """)
    con.execute(f"""
        CREATE VIEW vw_bc_monthly_area AS
        SELECT base_year_month AS ym, city, bjd, biz_cd, any_value(biz_nm) AS biz_nm,
               SUM(use_amt) AS amount, SUM(use_cnt) AS cnt,
               COALESCE(SUM(use_amt) FILTER (WHERE tour_type IN ('개별', '단체')), 0) AS tourist_amount,
               COALESCE(SUM(use_amt) FILTER (WHERE tour_type = '도민'), 0) AS resident_amount,
               COALESCE(SUM(use_amt) FILTER (WHERE tour_type IN ('개별', '단체')), 0)::DOUBLE
                   / NULLIF(SUM(use_amt), 0) AS tourist_share
        FROM {BC_TABLE}
        GROUP BY ALL
    """)


def _data_quality(con, source: str, n_lc_files: int, n_bc_files: int) -> dict:
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    total_amt = q(f"SELECT SUM(amount) FROM {LC_TABLE} WHERE cnt > 0 AND amount > 0") or 1
    metrics = {
        "source": source,
        "lc_files": n_lc_files,
        "bc_files": n_bc_files,
        "lc_rows": q(f"SELECT count(*) FROM {LC_TABLE}"),
        # 금액·건수가 0이거나 비어 있는(NULL) 행 — 분석 뷰(vw_lc_daily)에서 빠지는 행과 정확히 같은 조건
        "lc_excluded_rows": q(f"SELECT count(*) FROM {LC_TABLE} WHERE NOT COALESCE(cnt > 0 AND amount > 0, FALSE)"),
        "lc_date_min": q("SELECT min(d)::VARCHAR FROM vw_lc_daily"),
        "lc_date_max": q("SELECT max(d)::VARCHAR FROM vw_lc_daily"),
        "lc_months": q("SELECT count(DISTINCT ym) FROM vw_lc_daily"),
        "bc_rows": q(f"SELECT count(*) FROM {BC_TABLE}"),
        "bc_ym_min": q(f"SELECT min(base_year_month) FROM {BC_TABLE}"),
        "bc_ym_max": q(f"SELECT max(base_year_month) FROM {BC_TABLE}"),
        # 1-32 읍면동 중 연결표에 없는 곳의 결제액 비중
        "region_unmatched_share": q(f"""
            SELECT COALESCE(SUM(amount) FILTER (WHERE emd NOT IN (SELECT emd FROM crosswalk_region)), 0)::DOUBLE
                   / {total_amt} FROM vw_lc_daily"""),
        # 업종 연결표에 아예 없는 업종의 결제액 비중 (연결표 보완 필요)
        "biz_unlisted_share": q(f"""
            SELECT COALESCE(SUM(amount) FILTER (WHERE biz_nm NOT IN (SELECT lc_biz_nm FROM crosswalk_biz)), 0)::DOUBLE
                   / {total_amt} FROM vw_lc_daily"""),
        # 1-08 42개 업종에 대응되지 않아 일반 카드와 비교할 수 없는 업종의 결제액 비중
        "biz_noncomparable_share": q(f"""
            SELECT COALESCE(SUM(l.amount) FILTER (WHERE x.bc_biz_cd IS NULL), 0)::DOUBLE / {total_amt}
            FROM vw_lc_daily l LEFT JOIN crosswalk_biz x ON l.biz_nm = x.lc_biz_nm"""),
    }
    con.execute("CREATE TABLE data_quality (metric VARCHAR, value VARCHAR)")
    con.executemany("INSERT INTO data_quality VALUES (?, ?)", [(k, str(v)) for k, v in metrics.items()])
    con.execute("CREATE VIEW vw_data_quality AS SELECT * FROM data_quality")
    return metrics


# ---------------------------------------------------------------------------
def connect_readonly(data_dir: str | Path | None = None, *, db_path: str | Path | None = None
                     ) -> duckdb.DuckDBPyConnection:
    """분석·에이전트용 읽기 전용 연결. 파일 읽기 등 외부 접근도 막는다."""
    db = Path(db_path) if db_path else get_paths(data_dir).db
    if not db.exists():
        raise FileNotFoundError(f"데이터베이스가 없습니다. 먼저 데이터를 넣어 주세요: {db}")
    con = duckdb.connect(str(db), read_only=True)
    try:
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
    except duckdb.InvalidInputException:
        pass   # 같은 프로세스에서 이미 잠근 연결이 있으면 그 설정(외부 접근 차단)을 그대로 쓴다
    return con


def add_lc_csv(csv_path: str | Path, data_dir: str | Path | None = None, *,
               db_path: str | Path | None = None) -> int:
    """1-32 형식의 CSV를 기존 데이터베이스에 추가한다. 추가된 행 수(중복 제외)를 반환."""
    db = Path(db_path) if db_path else get_paths(data_dir).db
    path = Path(csv_path)
    con = duckdb.connect(str(db))
    try:
        cols = _columns(con, [path])
        missing = [c for c in LC_REQUIRED if c not in cols]
        if missing:
            raise SchemaError(f"{path.name}: 필수 컬럼이 없습니다 → {missing}")
        before = con.execute(f"SELECT count(*) FROM {LC_TABLE}").fetchone()[0]
        con.execute(f"""
            INSERT INTO {LC_TABLE}
            SELECT {_select(cols, LC_TYPES, LC_DERIVED)} FROM {_reader([path])}
            EXCEPT SELECT * FROM {LC_TABLE}
        """)
        after = con.execute(f"SELECT count(*) FROM {LC_TABLE}").fetchone()[0]
        con.execute("INSERT INTO meta_build VALUES ('added_csv', ?)", [path.name])
        return after - before
    finally:
        con.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="TamnaWatch 데이터베이스 생성")
    ap.add_argument("--source", choices=["auto", "raw", "synthetic"], default="auto")
    args = ap.parse_args()
    quality = build(args.source)
    if quality["source"] == "synthetic":
        print("⚠️  원본 데이터가 없어 시험용(합성) 데이터로 만들었습니다. 결과는 실제 제주 상황이 아닙니다.")
    print(json.dumps(quality, ensure_ascii=False, indent=2))
    print(f"✓ 데이터베이스: {get_paths().db}")


if __name__ == "__main__":
    main()
