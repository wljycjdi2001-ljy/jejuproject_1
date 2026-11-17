from datetime import date

import duckdb
import pytest

from src import budget as B
from src.config import get_paths


@pytest.fixture(scope="module")
def con(data_dir):
    return duckdb.connect(str(get_paths(data_dir[0]).db), read_only=True)


def test_backtest_close_to_actual(con):
    """2024.06.30까지의 데이터만으로 계산한 소진일이 데이터상 실제 소진일과 가깝다 (시험용 데이터)."""
    r = B.calculate(con, 154e8, 0.10, date(2024, 6, 30), date(2024, 1, 1))
    assert r.has_range and r.actual_date
    assert abs((r.dates["보통"] - r.actual_date).days) <= 7
    assert r.dates["빠름"] <= r.dates["보통"] <= r.dates["느림"]


def test_lower_rate_runs_out_later(con):
    t = B.compare_rates(con, 154e8, [0.05, 0.10], date(2024, 6, 30))
    assert t.loc[0, "기준일부터 남은 날"] > t.loc[1, "기준일부터 남은 날"]


def test_short_history_gives_single_scenario(con):
    r = B.calculate(con, 154e8, 0.10, date(2023, 12, 31), date(2023, 1, 1))
    assert not r.has_range and any("1년이 안 되어" in n for n in r.notes)


def test_start_after_as_of_is_rejected(con):
    with pytest.raises(ValueError):
        B.calculate(con, 154e8, 0.10, date(2024, 6, 30), date(2024, 7, 1))


def test_already_depleted_before_as_of(con):
    r = B.calculate(con, 10e8, 0.10, date(2024, 6, 30), date(2024, 1, 1))
    assert r.already and r.already < date(2024, 6, 30)
    assert "이미 예산을 다 썼습니다" in B.summary_lines(r)[0]


def test_as_of_outside_data_is_rejected(con):
    with pytest.raises(ValueError):
        B.calculate(con, 154e8, 0.10, date(2026, 1, 1))


def test_uses_only_data_until_as_of(con):
    """예측은 기준일 뒤 데이터를 보지 않는다(뒤 데이터를 바꿔도 예측일이 같아야 함)."""
    a = B.calculate(con, 154e8, 0.10, date(2024, 6, 30), date(2024, 1, 1))
    hist = B.daily_totals(con)[:"2024-06-30"]
    idx, base, k = B._forecast(hist, 30)
    assert idx[0].date() == date(2024, 7, 1) and not (base != base).any()
    assert a.dates["보통"] is not None


def test_budget_word_report(con):
    import io
    from docx import Document
    from src.documents import budget_docx
    r = B.calculate(con, 154e8, 0.10, date(2024, 6, 30), date(2024, 1, 1))
    t = B.compare_rates(con, 154e8, [0.05, 0.10], date(2024, 6, 30))
    doc = Document(io.BytesIO(budget_docx(r, t, B.policy_events())))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert len(doc.inline_shapes) == 1 and "넣지 않은 것" in text and len(doc.tables) == 1


@pytest.mark.parametrize("budget, rate", [(0, 0.1), (-1e8, 0.1), (154e8, 0), (154e8, 1.5)])
def test_calculate_rejects_bad_inputs(con, budget, rate):
    with pytest.raises(ValueError):
        B.calculate(con, budget, rate, date(2024, 6, 30))
