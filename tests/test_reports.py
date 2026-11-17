import duckdb
import pandas as pd
from docx import Document
import io

from src.documents import applied_xlsx, report_docx
from src.export_guard import is_masked
from src.config import get_paths
from src.reports import build_report


def _db(data_dir):
    return duckdb.connect(str(get_paths(data_dir[0]).db), read_only=True)


def _con(rows):
    con = duckdb.connect()
    df = pd.DataFrame(rows, columns=["ym", "emd", "biz_nm", "card_nm", "mrkt_nm", "amount", "cnt"])
    con.register("t", df)
    con.execute("CREATE VIEW vw_lc_daily AS SELECT * FROM t")
    return con


def test_small_delivery_cells_masked_with_derived_values():
    rows = [("202401", "연동", "일반한식", "BC카드", None, 1_000_000, 500),
            ("202401", "연동", "일반한식", "먹깨비", None, 30_000, 3),
            ("202402", "연동", "일반한식", "BC카드", None, 1_100_000, 520),
            ("202402", "연동", "일반한식", "먹깨비", None, 300_000, 40)]
    r = build_report(_con(rows), "delivery", "202401", "202402")
    jan = r.simple[r.simple["ym"] == "202401"]
    # 1월: 먹깨비 3건 → 가림, 남은 1칸만 보이면 합계로 역산되므로 그 외 결제도 가림
    assert is_masked(jan["건수"]).all()
    assert is_masked(r.applied[r.applied["ym"] == "202401"]["비중(%)"]).all()
    feb = r.applied[(r.applied["ym"] == "202402") & (r.applied["구분"] == "먹깨비")].iloc[0]
    assert is_masked(pd.Series([feb["전월 대비(%)"]])).all()         # 직전 달이 가려졌으면 증감률도 가림
    assert not any("먹깨비" in b and "1월" in b for b in r.bullets)


def test_urban_rural_shares_sum_to_100(data_dir):
    con = _db(data_dir)
    r = build_report(con, "urban_rural", "202401", "202403")
    s = r.applied[r.applied["ym"] == "202403"]["비중(%)"].astype(float).sum()
    assert abs(s - 100) < 0.5
    assert len(r.bullets) >= 2


def test_documents_have_no_simple_totals_in_excel(data_dir):
    con = _db(data_dir)
    r = build_report(con, "market", "202401", "202406")
    x = pd.read_excel(io.BytesIO(applied_xlsx(r)), sheet_name=None)
    for sheet in x.values():                      # 어느 시트에도 금액·건수(단순집계)가 없다
        assert "결제액" not in sheet.columns and "건수" not in sheet.columns
    assert list(x)[:3] == ["비중(월별)", "전월 대비(월별)", "연도별"]
    doc = Document(io.BytesIO(report_docx(r)))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "제주빅데이터센터" in text and "검토" in text


def test_growth_only_against_previous_month_and_rank_skips_masked():
    rows = [("202401", "연동", "a", "BC카드", None, 1_000_000, 100),
            ("202401", "연동", "a", "먹깨비", None, 500_000, 50),
            ("202403", "연동", "a", "BC카드", None, 1_500_000, 150),   # 2월 없음
            ("202403", "연동", "a", "먹깨비", None, 600_000, 60)]
    r = build_report(_con(rows), "delivery", "202401", "202403")
    mar = r.applied[r.applied["ym"] == "202403"]
    assert mar["전월 대비(%)"].isna().all()          # 1월과 비교해 '전월 대비'라 하지 않음


def test_rank_counts_only_visible_cells():
    rows = [("202401", e, "a", "BC카드", None, amt, cnt) for e, amt, cnt in
            [("연동", 900, 100), ("노형동", 800, 90), ("한림읍", 700, 3), ("우도면", 600, 4), ("조천읍", 500, 80)]]
    r = build_report(_con(rows), "urban_rural", "202401", "202401")
    ranks = [v for v in r.applied["순위"] if not isinstance(v, str)]
    assert sorted(ranks) == list(range(1, len(ranks) + 1))   # 빠진 순위 없음


def test_word_report_contains_charts(data_dir):
    con = _db(data_dir)
    r = build_report(con, "area", "202401", "202412", area="노형동")
    doc = Document(io.BytesIO(report_docx(r)))
    assert len(doc.inline_shapes) == 2          # 월별 결제액 + 구분별 비중
    assert r.highlight and r.highlight[1] == "일반한식"
