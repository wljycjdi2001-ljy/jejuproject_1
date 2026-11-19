"""보기 좋은 표(월별 가로 표·연도별 표)와 그래프 보조값의 가림·표시 규칙."""
import math

import duckdb
import pandas as pd

from src import charts
from src.export_guard import MASK
from src.reports import build_report, wide_table, yearly_table


def _con():
    """시장 3곳 + 시장 외, 2023.01~2024.12. '오일시장'은 2023년 6월에 3건뿐이라 가려진다."""
    rows = []
    for y in (2023, 2024):
        for m in range(1, 13):
            ym = f"{y}{m:02d}"
            rows += [(ym, "일도1동", "a", "BC카드", "동문시장", 5_000_000 + m * 10_000, 200),
                     (ym, "일도1동", "a", "BC카드", "오일시장", 3_500_000, 3 if ym == "202306" else 150),
                     (ym, "일도1동", "a", "BC카드", "서문시장", 3_000_000 + m * 50_000, 120),
                     (ym, "일도1동", "a", "BC카드", None, 4_000_000, 200)]
    con = duckdb.connect()
    con.register("t", pd.DataFrame(rows, columns=["ym", "emd", "biz_nm", "card_nm", "mrkt_nm", "amount", "cnt"]))
    con.execute("CREATE VIEW vw_lc_daily AS SELECT * FROM t")
    return con


def _hidden(v):
    return isinstance(v, str) and v == MASK


def test_wide_table_hides_masked_cells_and_puts_hidden_rows_below_ranked():
    r = build_report(_con(), "market", "202301", "202412")
    w = wide_table(r, "비중(%)")
    rows = w.set_index("시장")
    assert _hidden(rows.at["오일시장", "23.06"])                     # 3건인 달은 '비공개'
    assert _hidden(rows.at["오일시장", "기간 전체"])                  # 한 달이라도 가렸으면 기간 비중도 가림
    names, ranks = list(w["시장"]), list(w["순위"])
    # 순위 있는 줄이 먼저, 가린 시장, 맨 끝 '시장 외'. 가린 시장은 결제액이 커도 순위 사이에 끼지 않는다.
    first_unranked = next(i for i, x in enumerate(ranks) if x == "-")
    assert all(x == "-" for x in ranks[first_unranked:])
    assert names[-1] == "시장 외"
    assert ranks[names.index("오일시장")] == "-"
    # 기간 전체에서 가린 시장은 2곳 이상(하나만 가리면 100%에서 빼서 드러남)
    assert sum(_hidden(v) for v in w["기간 전체"]) != 1


def test_yearly_table_hides_what_period_hides_in_every_year():
    r = build_report(_con(), "market", "202301", "202412")
    y = yearly_table(r).set_index("시장")
    period_hidden = {c for c, v in zip(r.period_share["구분"], r.period_share["비중(%)"]) if _hidden(v)}
    assert period_hidden
    for c in period_hidden:
        assert _hidden(y.at[c, "2023년"]) and _hidden(y.at[c, "2024년"])
        assert _hidden(y.at[c, "2024 작년 대비(%p)"])
    for col in ("2023년", "2024년"):
        assert sum(_hidden(v) for v in y[col]) != 1


def test_yearly_compares_only_same_months():
    con = _con()
    cross = yearly_table(build_report(con, "market", "202311", "202402"))
    assert "2023년(11~12월)" in cross.columns and "2024년(1~2월)" in cross.columns
    assert not any("대비" in c for c in cross.columns)            # 11~12월과 1~2월은 비교하지 않음
    same = yearly_table(build_report(con, "market", "202301", "202412"))
    assert "2024 작년 대비(%p)" in same.columns


def test_focus_share_keeps_every_month_with_gap_for_masked():
    r = build_report(_con(), "market", "202301", "202412")
    sh = charts.focus_share(r, "오일시장")
    assert len(sh) == 24                                          # 위 막대와 달이 맞는다
    assert math.isnan(sh.set_index("ym").at["202306", "비중(%)"])   # 가린 달은 빈칸(선이 끊김)


def test_month_marks_and_small_amount_format():
    assert charts.value_marks(24, 2)[-1] == 23                    # 마지막 달은 늘 표시
    assert charts.value_marks(5, 1) == [0, 1, 2, 3, 4]
    assert format(0.73, charts.amount_fmt(0.9)) == "0.7"          # 1억 미만이 '1'로 보이지 않게
    assert format(256.4, charts.amount_fmt(300)) == "256"


def test_highlight_sentence_says_it_is_amount_change():
    r = build_report(_con(), "market", "202301", "202412")
    assert all("전월 대비" not in b or "결제액 전월 대비" in b for b in r.bullets if b.startswith("가장 크게"))
