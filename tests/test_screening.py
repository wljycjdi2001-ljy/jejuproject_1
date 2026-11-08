"""시험용 데이터의 정답으로 채점: 심은 이상 패턴 4곳은 찾고, 관광 성수기 2곳은 고르지 않아야 한다."""
import duckdb
import pandas as pd

from src.config import get_paths
from src.screening import run


def test_finds_injected_and_skips_tourism(data_dir):
    d, _ = data_dir
    con = duckdb.connect(str(get_paths(d).db), read_only=True)
    res = run(con)
    labels = pd.read_csv(get_paths(d).synthetic / "labels.csv")
    found = set(zip(res.candidates["읍면동"], res.candidates["업종"]))
    for lab in labels.itertuples():
        hit = (lab.emd, lab.biz_nm) in found
        assert hit == (lab.kind == "anomaly"), lab.label_id
    assert len(res.candidates) == 4                       # 엉뚱한 구역 없음
    assert res.candidates["이유"].str.len().gt(10).all()   # 모든 후보에 이유


def test_too_little_data_is_reported_as_undecidable():
    con = duckdb.connect()
    con.execute("""CREATE VIEW vw_lc_daily AS SELECT DATE '2024-01-01' + CAST(i AS INTEGER) AS d, '202401' AS ym,
                   '63000' zip_code, '연동' emd, '일반한식' biz_nm, 'BC카드' card_nm, 1000 amount, 20 cnt
                   FROM range(20) t(i)""")
    con.execute("CREATE VIEW vw_bc_monthly_area AS SELECT '202401' ym WHERE false")
    res = run(con)
    assert res.candidates.empty and len(res.skipped) == 2


def test_every_candidate_has_daily_chart_data(data_dir):
    from src.screening import daily_series
    d, _ = data_dir
    con = duckdb.connect(str(get_paths(d).db), read_only=True)
    res = run(con)
    for c in res.candidates.itertuples():
        ds = daily_series(con, c.q_emds, c.q_bizs, c.q_start, c.q_end, c.q_zip)
        assert len(ds) > 30 and ds["in_period"].any(), c.읍면동
