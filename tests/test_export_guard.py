import pandas as pd

from src.export_guard import MASK, is_exportable, suppress


def _table():
    return pd.DataFrame({"emd": ["연동", "노형동", "애월읍", "우도면"],
                         "cnt": [120, 85, 40, 3], "amount": [5_000_000, 3_000_000, 900_000, 70_000]})


def test_single_small_cell_needs_second_mask():
    out, rep = suppress(_table(), ["cnt"], ["amount"])
    assert out.loc[3, "cnt"] == MASK and out.loc[3, "amount"] == MASK
    assert out.loc[2, "cnt"] == MASK            # 하나만 가리면 합계로 역산 → 다음으로 작은 행도 가림
    assert rep.primary == 1 and rep.secondary == 1 and rep.ok
    assert not is_exportable(_table(), ["cnt"])


def test_masked_sum_below_threshold_is_extended():
    """[3, 4, 100]: 3과 4만 가리면 합계-100 = 7(10 미만)이 역산됨 → 100도 가려야 함."""
    t = pd.DataFrame({"cnt": [3, 4, 100]})
    out, rep = suppress(t, ["cnt"])
    assert out["cnt"].tolist() == [MASK, MASK, MASK]
    assert not rep.ok


def test_masked_sum_reaching_threshold_stops():
    t = pd.DataFrame({"cnt": [6, 7, 100, 200]})
    out, rep = suppress(t, ["cnt"])
    assert out["cnt"].tolist() == [MASK, MASK, 100, 200]   # 6+7=13 ≥ 10 → 더 가리지 않음
    assert rep.secondary == 0


def test_groups_checked_separately():
    t = pd.DataFrame({"ym": ["202401", "202401", "202402", "202402"], "cnt": [5, 50, 60, 70]})
    out, rep = suppress(t, ["cnt"], group_cols=["ym"])
    assert out["cnt"].tolist() == [MASK, MASK, 60, 70]     # 1월 묶음만 가림


def test_zero_kept_and_clean_table_untouched():
    t = pd.DataFrame({"cnt": [0, 50, 60]})
    out, rep = suppress(t, ["cnt"])
    assert out["cnt"].tolist() == [0, 50, 60] and rep.primary == 0
    assert is_exportable(t, ["cnt"])
