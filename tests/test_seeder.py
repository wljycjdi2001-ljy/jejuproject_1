import pandas as pd

from src.config import BC_COLUMNS, LC_COLUMNS


def test_columns_follow_spec(data_dir):
    d, _ = data_dir
    lc = pd.read_parquet(d / "synthetic" / "tb_local_currency.parquet")
    bc = pd.read_parquet(d / "synthetic" / "tb_bc_jeju_emd_v02.parquet")
    assert list(lc.columns) == LC_COLUMNS
    assert list(bc.columns) == BC_COLUMNS
    assert set(lc["card_nm"]) <= {"BC카드", "국민카드", "먹깨비", "삼성카드", "직승인", "코나카드"}
    assert lc["pt_month"].str.len().eq(2).all() and bc["pt_month"].str.len().eq(2).all()
    assert lc["base_ymd"].min() == "20230104"
    assert bc["base_year_month"].min() == "202308"


def test_scale_matches_2024_budget(data_dir):
    d, _ = data_dir
    lc = pd.read_parquet(d / "synthetic" / "tb_local_currency.parquet", columns=["base_ymd", "amount"])
    m = lc["base_ymd"].between("20240101", "20241211")
    # 결제액 x 10% ≈ 154억 원 (이상 결제분만큼 약간 큼)
    assert 150e8 <= lc.loc[m, "amount"].sum() * 0.10 <= 160e8


def test_labels_cover_anomalies_and_controls(data_dir):
    d, _ = data_dir
    labels = pd.read_csv(d / "synthetic" / "labels.csv", dtype=str)
    assert set(labels["kind"]) == {"anomaly", "normal"}
    assert (labels["kind"] == "anomaly").sum() == 4
    assert labels.loc[labels["label_id"].isin(["B1", "B2"]), "bc_biz_cd"].isna().all()
