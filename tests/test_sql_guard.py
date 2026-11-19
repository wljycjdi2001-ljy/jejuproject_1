import pytest

from src.agent.sql_guard import QueryRejected, QueryTimeout, SqlGuard


@pytest.fixture(scope="module")
def guard(data_dir):
    d, _ = data_dir
    g = SqlGuard(d, max_rows=100, timeout_s=1.0)
    yield g
    g.close()


@pytest.mark.parametrize("sql", [
    "SELECT count(*) FROM vw_lc_daily",
    "WITH t AS (SELECT * FROM vw_lc_daily) SELECT count(*) FROM t",
    "SELECT * FROM main.vw_bc_monthly_area LIMIT 1",
    "SELECT * FROM vw_lc_daily WHERE emd IN (SELECT emd FROM crosswalk_region) LIMIT 1",
])
def test_allowed(guard, sql):
    assert len(guard.run(sql).df) >= 1


@pytest.mark.parametrize("sql,reason", [
    ("DELETE FROM tb_local_currency", "SELECT"),
    ("SELECT 1; SELECT 2", "한 문장"),
    ("ATTACH 'x.db'", "SELECT"),
    ("SELECT * FROM read_csv('/etc/passwd')", "테이블 함수"),
    ("SELECT * FROM duckdb_settings()", "테이블 함수"),
    ("SELECT * FROM information_schema.tables", "스키마"),
    ("SELECT * FROM not_allowed", "허용되지 않은 테이블"),
    ("", "빈 쿼리"),
])
def test_rejected(guard, sql, reason):
    with pytest.raises(QueryRejected, match=reason):
        guard.run(sql)


def test_row_limit(guard):
    r = guard.run("SELECT * FROM vw_lc_daily")
    assert r.truncated and len(r.df) == 100


def test_timeout(guard):
    with pytest.raises(QueryTimeout):
        guard.run("SELECT count(*) FROM vw_lc_daily a, vw_lc_daily b")
