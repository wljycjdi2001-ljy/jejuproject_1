"""제주데이터허브 공개 데이터: 「업종별 성별 카드 이용 정보」(제공: 제주빅데이터센터).

- 출처: https://jejudatahub.net/data/view/data/1048 (허브 인증 데이터, 2018.01~2025.06, 월별)
- 컬럼: base_year_month, biz_nm(업종 43종), user_type(제주도민·내국인·법인·중국·일본·동남아·기타외국),
        sex, user_count(이용자 수), use_count(이용 건수), use_amount(이용 금액, 원)
- 센터 방문 없이 쓸 수 있는 실데이터라 제출물에 포함한다(대회 공식 답변: 허브 공개 데이터는 출처·전처리 명시 후 포함 가능).
- 이 데이터의 '내국인'은 제주도민이 아닌 국내 이용자(도외 내국인)다. 관광객이라고 단정하지 않는다.
"""
from __future__ import annotations

from functools import lru_cache

import duckdb

from .config import get_paths

FILE_NAME = "hub_card_by_biz_gender.csv"
SOURCE = "출처: 제주데이터허브 「업종별 성별 카드 이용 정보」(제공: 제주빅데이터센터)"
URL = "https://jejudatahub.net/data/view/data/1048"
GROUP_SQL = """CASE user_type WHEN '제주도민' THEN '제주도민' WHEN '내국인' THEN '도외 내국인'
                              WHEN '법인' THEN '법인' ELSE '외국인' END"""


def path():
    return get_paths().public / FILE_NAME


def available() -> bool:
    return path().exists()


@lru_cache(maxsize=1)
def connect() -> duckdb.DuckDBPyConnection:
    """공개 데이터 전용 메모리 DB (읽기만)."""
    con = duckdb.connect()
    p = str(path()).replace("'", "''")
    con.execute(f"""
        CREATE VIEW vw_hub_card AS
        SELECT CAST(base_year_month AS VARCHAR) AS ym, TRIM(biz_nm) AS biz_nm,
               {GROUP_SQL} AS grp, user_type, sex,
               CAST(user_count AS BIGINT) AS users, CAST(use_count AS BIGINT) AS cnt,
               CAST(use_amount AS DOUBLE) AS amount
        FROM read_csv('{p}', header = true, all_varchar = true)
    """)
    return con


def months() -> list[str]:
    return [r[0] for r in connect().execute("SELECT DISTINCT ym FROM vw_hub_card ORDER BY ym").fetchall()]


def biz_list() -> list[str]:
    return [r[0] for r in connect().execute(
        "SELECT biz_nm FROM vw_hub_card GROUP BY biz_nm ORDER BY SUM(amount) DESC").fetchall()]


GROUPS = ["제주도민", "도외 내국인", "외국인", "법인"]
