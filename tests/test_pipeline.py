import shutil

import pandas as pd
import pytest

from src.data_pipeline import SchemaError, add_lc_csv, connect_readonly


def test_quality_summary(data_dir):
    _, q = data_dir
    assert q["source"] == "synthetic"
    assert q["lc_rows"] > 1_000_000
    assert q["region_unmatched_share"] == 0
    assert q["biz_unlisted_share"] == 0
    assert 0 < q["biz_noncomparable_share"] < 0.3


def test_views_exist_and_readonly(data_dir):
    d, _ = data_dir
    con = connect_readonly(d)
    for v in ["vw_lc_daily", "vw_lc_monthly_area", "vw_bc_monthly_area", "vw_merchant_density", "vw_data_quality"]:
        assert con.execute(f"SELECT count(*) FROM {v}").fetchone()[0] > 0
    with pytest.raises(Exception):
        con.execute("CREATE TABLE x (a INT)")
    assert con.execute("SELECT value FROM meta_build WHERE key='synthetic'").fetchone()[0] == "true"


def _monthly(con, bjd, biz_cd):
    return con.execute("""
        SELECT ym, lc.amount AS lc, bc.amount AS bc, bc.tourist_amount AS tourist
        FROM vw_lc_monthly_area lc JOIN vw_bc_monthly_area bc USING (ym, city, bjd, biz_cd)
        WHERE bjd = ? AND biz_cd = ? ORDER BY ym""", [bjd, biz_cd]).df().set_index("ym")


def test_injected_anomaly_diverges_from_card(data_dir):
    d, _ = data_dir
    m = _monthly(connect_readonly(d), "노형동", "I56111")
    base = m.loc["202311":"202404"].median()
    assert m.at["202405", "lc"] / base["lc"] > 2.0     # 탐나는전만 급증
    assert m.at["202405", "bc"] / base["bc"] < 1.4     # 일반 카드는 그대로


def test_tourism_control_moves_together(data_dir):
    d, _ = data_dir
    m = _monthly(connect_readonly(d), "중문동", "I55112")
    base = m.loc["202402":"202407"].median()
    assert m.at["202408", "lc"] / base["lc"] > 2.0
    assert m.at["202408", "bc"] / base["bc"] > 2.0      # 일반 카드도 같이 증가
    assert m.at["202408", "tourist"] / base["tourist"] > 2.5


def test_add_lc_csv(data_dir, tmp_path):
    d, _ = data_dir
    copy = tmp_path / "data"
    shutil.copytree(d, copy)
    con = connect_readonly(copy)
    sample = con.execute("SELECT * FROM tb_local_currency LIMIT 5").df()
    con.close()
    sample["base_ymd"] = "20250102"
    csv = tmp_path / "month.csv"
    sample.to_csv(csv, index=False)
    assert add_lc_csv(csv, copy) == 5
    bad = tmp_path / "bad.csv"
    sample.drop(columns=["amount"]).to_csv(bad, index=False)
    with pytest.raises(SchemaError):
        add_lc_csv(bad, copy)
