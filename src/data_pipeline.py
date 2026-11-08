"""데이터 엔진: 원본(또는 시험용) 데이터를 DuckDB에 적재하고 분석용 뷰를 만든다.

- 원본: data/raw/tb_local_currency.(csv|parquet), data/raw/tb_bc_jeju_emd_v02.(csv|parquet)
  (센터 PC 안에서만 존재. 반출 불가)
- 원본이 없으면 시험용 데이터를 생성해서 사용한다.
- 같은 형식의 CSV를 추가로 넣으면(add_lc_csv) 탐나는전 데이터에 합쳐 분석한다.

실행: python -m src.data_pipeline [--source auto|raw|synthetic]
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import duckdb

from . import seeder
from .config import BC_COLUMNS, BC_TABLE, LC_COLUMNS, LC_TABLE, MERCHANT_TABLE, Paths, get_paths

LC_TYPES = {c: "VARCHAR" for c in LC_COLUMNS} | {"amount": "BIGINT", "cnt": "INTEGER"}
BC_TYPES = {c: "VARCHAR" for c in BC_COLUMNS} | {"user_cnt": "INTEGER", "use_cnt": "INTEGER", "use_amt": "BIGINT"}


class SchemaError(ValueError):
    """입력 파일의 컬럼이 명세서와 다를 때."""


def _find(base: Path, name: str) -> Path | None:
    for ext in (".parquet", ".csv"):
        p = base / f"{name}{ext}"
        if p.exists():
            return p
    return None


def _reader(path: Path) -> str:
    p = str(path).replace("'", "''")
    if path.suffix == ".parquet":
        return f"read_parquet('{p}')"
    return f"read_csv('{p}', header=true, all_varchar=true)"


def _check_columns(con: duckdb.DuckDBPyConnection, path: Path, expected: list[str]) -> None:
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {_reader(path)}").fetchall()]
    missing = [c for c in expected if c not in cols]
    if missing:
        raise SchemaError(f"{path.name}: 명세서 컬럼이 없습니다 → {missing} (파일 컬럼: {cols})")


def _load(con, table: str, path: Path, types: dict[str, str]) -> None:
    _check_columns(con, path, list(types))
    select = ", ".join(f"CAST({c} AS {t}) AS {c}" for c, t in types.items())
    con.execute(f"CREATE TABLE {table} AS SELECT {select} FROM {_reader(path)}")


def resolve_source(paths: Paths, source: str = "auto") -> str:
    has_raw = _find(paths.raw, LC_TABLE) is not None
    if source == "auto":
        return "raw" if has_raw else "synthetic"
    if source == "raw" and not has_raw:
        raise FileNotFoundError(f"원본 데이터가 없습니다: {paths.raw}/{LC_TABLE}.csv 또는 .parquet")
    return source


def build(source: str = "auto", data_dir: str | Path | None = None) -> dict:
    """데이터베이스를 새로 만든다. 반환값: 데이터 품질 요약."""
    paths = get_paths(data_dir)
    source = resolve_source(paths, source)

    if source == "synthetic":
        base = paths.synthetic
        if _find(base, LC_TABLE) is None:
            seeder.generate(base)
        region_xwalk = base / "region_crosswalk.csv"
        merchant = _find(base, MERCHANT_TABLE)
    else:
        base = paths.raw
        region_xwalk = paths.mapping / "region_crosswalk.csv"
        merchant = _find(paths.public, MERCHANT_TABLE)

    lc_path = _find(base, LC_TABLE)
    bc_path = _find(base, BC_TABLE)
    if bc_path is None:
        raise FileNotFoundError(f"1-08 데이터가 없습니다: {base}/{BC_TABLE}.csv 또는 .parquet")

    paths.processed.mkdir(parents=True, exist_ok=True)
    tmp = paths.db.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        _load(con, LC_TABLE, lc_path, LC_TYPES)
        _load(con, BC_TABLE, bc_path, BC_TYPES)
        if merchant is not None:
            con.execute(f"CREATE TABLE {MERCHANT_TABLE} AS SELECT * FROM {_reader(merchant)}")
        else:
            con.execute(f"CREATE TABLE {MERCHANT_TABLE} (merchant_id VARCHAR, biz_nm VARCHAR, zip_code VARCHAR, emd VARCHAR)")
        _load_crosswalks(con, paths, region_xwalk)
        _create_views(con)
        quality = _data_quality(con, source)
        con.execute("CREATE TABLE meta_build (key VARCHAR, value VARCHAR)")
        con.executemany("INSERT INTO meta_build VALUES (?, ?)", [
            ("source", source),
            ("synthetic", str(source == "synthetic").lower()),
            ("built_at", datetime.now().isoformat(timespec="seconds")),
            ("lc_file", lc_path.name),
            ("bc_file", bc_path.name),
        ])
        con.execute("CHECKPOINT")
    finally:
        con.close()
    paths.db.unlink(missing_ok=True)
    tmp.rename(paths.db)
    return quality


def _load_crosswalks(con, paths: Paths, region_xwalk: Path) -> None:
    biz = paths.mapping / "biz_crosswalk.csv"
    con.execute(f"""
        CREATE TABLE crosswalk_biz AS
        SELECT lc_biz_nm, NULLIF(TRIM(bc_biz_cd), '') AS bc_biz_cd
        FROM read_csv('{biz}', header=true, all_varchar=true)
    """)
    if region_xwalk.exists():
        con.execute(f"""
            CREATE TABLE crosswalk_region AS
            SELECT emd, city, bjd, CAST(COALESCE(NULLIF(weight, ''), '1') AS DOUBLE) AS weight
            FROM read_csv('{region_xwalk}', header=true, all_varchar=true)
        """)
    else:
        # 연결표가 아직 없으면: 1-32 emd와 1-08 bjd 이름이 같고, 그 이름이 한 곳뿐인 경우만 연결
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
    con.execute(f"""
        CREATE VIEW vw_merchant_density AS
        SELECT zip_code, biz_nm, count(*) AS merchant_cnt
        FROM {MERCHANT_TABLE}
        GROUP BY ALL
    """)


def _data_quality(con, source: str) -> dict:
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    total_amt = q(f"SELECT SUM(amount) FROM {LC_TABLE} WHERE cnt > 0 AND amount > 0") or 0
    metrics = {
        "source": source,
        "lc_rows": q(f"SELECT count(*) FROM {LC_TABLE}"),
        "lc_excluded_rows": q(f"SELECT count(*) FROM {LC_TABLE} WHERE NOT (cnt > 0 AND amount > 0)"),
        "lc_date_min": q("SELECT min(d)::VARCHAR FROM vw_lc_daily"),
        "lc_date_max": q("SELECT max(d)::VARCHAR FROM vw_lc_daily"),
        "bc_rows": q(f"SELECT count(*) FROM {BC_TABLE}"),
        "bc_ym_min": q(f"SELECT min(base_year_month) FROM {BC_TABLE}"),
        "bc_ym_max": q(f"SELECT max(base_year_month) FROM {BC_TABLE}"),
        "merchant_rows": q(f"SELECT count(*) FROM {MERCHANT_TABLE}"),
        # 지역 연결 실패: 1-32 읍면동 중 연결표에 없는 곳의 결제액 비중
        "region_unmatched_share": q(f"""
            SELECT COALESCE(SUM(amount) FILTER (WHERE emd NOT IN (SELECT emd FROM crosswalk_region)), 0)::DOUBLE
                   / {total_amt or 1} FROM vw_lc_daily"""),
        # 업종 연결표에 아예 없는 업종의 결제액 비중 (연결표 보완 필요)
        "biz_unlisted_share": q(f"""
            SELECT COALESCE(SUM(amount) FILTER (WHERE biz_nm NOT IN (SELECT lc_biz_nm FROM crosswalk_biz)), 0)::DOUBLE
                   / {total_amt or 1} FROM vw_lc_daily"""),
        # 1-08 42개 업종에 대응되지 않아 일반 카드와 비교할 수 없는 업종의 결제액 비중
        "biz_noncomparable_share": q(f"""
            SELECT COALESCE(SUM(l.amount) FILTER (WHERE x.bc_biz_cd IS NULL), 0)::DOUBLE / {total_amt or 1}
            FROM vw_lc_daily l LEFT JOIN crosswalk_biz x ON l.biz_nm = x.lc_biz_nm"""),
    }
    con.execute("CREATE TABLE data_quality (metric VARCHAR, value VARCHAR)")
    con.executemany("INSERT INTO data_quality VALUES (?, ?)", [(k, str(v)) for k, v in metrics.items()])
    con.execute("CREATE VIEW vw_data_quality AS SELECT * FROM data_quality")
    return metrics


def connect_readonly(data_dir: str | Path | None = None) -> duckdb.DuckDBPyConnection:
    """분석·에이전트용 읽기 전용 연결. 파일 읽기 등 외부 접근도 막는다."""
    db = get_paths(data_dir).db
    if not db.exists():
        raise FileNotFoundError(f"데이터베이스가 없습니다. 먼저 실행하세요: python -m src.data_pipeline ({db})")
    con = duckdb.connect(str(db), read_only=True)
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def add_lc_csv(csv_path: str | Path, data_dir: str | Path | None = None) -> int:
    """같은 형식(1-32)의 CSV를 탐나는전 테이블에 추가한다. 추가한 행 수를 반환.

    당월 일별 데이터나 운영 데이터를 넣는 경로. 컬럼이 다르면 SchemaError.
    """
    db = get_paths(data_dir).db
    con = duckdb.connect(str(db))
    try:
        path = Path(csv_path)
        _check_columns(con, path, LC_COLUMNS)
        select = ", ".join(f"CAST({c} AS {t})" for c, t in LC_TYPES.items())
        before = con.execute(f"SELECT count(*) FROM {LC_TABLE}").fetchone()[0]
        con.execute(f"INSERT INTO {LC_TABLE} SELECT {select} FROM {_reader(path)}")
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
