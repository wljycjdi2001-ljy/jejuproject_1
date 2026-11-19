"""조회 잠금: 에이전트·사용자의 SQL을 안전하게 실행한다.

1. 문장 1개만, SELECT(WITH 포함)만 허용
2. 허용된 테이블·뷰만 조회
3. 읽기 전용 연결 + 파일·네트워크 접근 차단 (read_csv 등 불가)
4. 결과는 최대 max_rows행, 실행 시간은 timeout_s초로 제한
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

from ..data_pipeline import connect_readonly

DEFAULT_ALLOWED = frozenset({
    "tb_local_currency", "tb_bc_jeju_emd_v02",
    "vw_lc_daily", "vw_lc_monthly_area", "vw_bc_monthly_area",
    "vw_data_quality", "crosswalk_biz", "crosswalk_region", "meta_build",
})


class QueryRejected(ValueError):
    """규칙 위반으로 실행하지 않은 쿼리."""


class QueryTimeout(TimeoutError):
    """제한 시간 초과."""


@dataclass
class QueryResult:
    df: pd.DataFrame
    truncated: bool
    tables: set[str] = field(default_factory=set)


class SqlGuard:
    def __init__(self, data_dir: str | Path | None = None, *, db_path: str | Path | None = None,
                 allowed: frozenset[str] = DEFAULT_ALLOWED, max_rows: int = 10_000, timeout_s: float = 10.0,
                 con=None):
        # con: 이미 열린 읽기 전용 연결을 함께 쓴다(같은 파일에 연결을 또 열면 설정 잠금과 충돌)
        self._own = con is None
        self.con = con if con is not None else connect_readonly(data_dir, db_path=db_path)
        self.allowed = allowed
        self.max_rows = max_rows
        self.timeout_s = timeout_s

    def check(self, sql: str) -> set[str]:
        """실행 전 검사. 위반이면 QueryRejected. 통과하면 참조 테이블 목록."""
        text = sql.strip().rstrip(";").strip()
        if not text:
            raise QueryRejected("빈 쿼리입니다.")
        try:
            stmts = duckdb.extract_statements(text)
        except duckdb.Error as e:
            raise QueryRejected(f"SQL 문법 오류: {e}") from e
        if len(stmts) != 1:
            raise QueryRejected("한 번에 한 문장만 실행할 수 있습니다.")
        if stmts[0].type != duckdb.StatementType.SELECT:
            raise QueryRejected(f"조회(SELECT)만 허용됩니다. 받은 문장: {stmts[0].type.name}")
        refs, ctes = self._table_refs(text)
        tables = set()
        for kind, catalog, schema, name in refs:
            if kind == "TABLE_FUNCTION":
                raise QueryRejected("테이블 함수(read_csv, duckdb_settings 등)는 사용할 수 없습니다.")
            if name in ctes and not schema:
                continue
            if schema not in ("", "main") or catalog not in ("", None, self._catalog):
                raise QueryRejected(f"허용되지 않은 스키마입니다: {schema or catalog}.{name}")
            tables.add(name)
        denied = tables - self.allowed
        if denied:
            raise QueryRejected(f"허용되지 않은 테이블입니다: {sorted(denied)}")
        return tables

    @property
    def _catalog(self) -> str:
        return self.con.execute("SELECT current_database()").fetchone()[0]

    def _table_refs(self, text: str) -> tuple[list[tuple], set[str]]:
        """SQL 구문 트리에서 참조 테이블·테이블 함수와 CTE 이름을 모은다."""
        raw = self.con.execute("SELECT json_serialize_sql(?)", [text]).fetchone()[0]
        tree = json.loads(raw)
        if tree.get("error"):
            raise QueryRejected(f"SQL 해석 오류: {tree.get('error_message', '')}")
        refs, ctes = [], set()

        def walk(node):
            if isinstance(node, dict):
                t = node.get("type")
                if t in ("BASE_TABLE", "TABLE_FUNCTION"):
                    refs.append((t, node.get("catalog_name") or "", (node.get("schema_name") or "").lower(),
                                 (node.get("table_name") or "").lower()))
                cte_map = node.get("cte_map")
                if isinstance(cte_map, dict):
                    for entry in cte_map.get("map", []):
                        ctes.add(str(entry.get("key", "")).lower())
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(tree)
        return refs, ctes

    def run(self, sql: str, params: list | None = None) -> QueryResult:
        tables = self.check(sql)
        text = sql.strip().rstrip(";")
        wrapped = f"SELECT * FROM ({text}) AS q LIMIT {self.max_rows + 1}"
        timer = threading.Timer(self.timeout_s, self.con.interrupt)
        timer.start()
        try:
            df = self.con.execute(wrapped, params or []).df()
        except duckdb.InterruptException as e:
            raise QueryTimeout(f"{self.timeout_s:g}초 안에 끝나지 않아 중단했습니다.") from e
        except duckdb.Error as e:
            # 파일 읽기 등 외부 접근 시도도 여기서 막힌다
            raise QueryRejected(f"실행 오류: {e}") from e
        finally:
            timer.cancel()
        truncated = len(df) > self.max_rows
        return QueryResult(df.head(self.max_rows), truncated, tables)

    def close(self) -> None:
        if self._own:
            self.con.close()
