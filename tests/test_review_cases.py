"""외부 실무 검토(2026.11.10, 커밋 cf3b509)에서 재현된 결함 8건 + 개선 1건의 회귀 시험.

각 시험 이름 앞의 번호가 검토 보고서의 항목 번호다.
"""
import json
import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from src import public_data, reports, screening
from src.agent import planner, tools, verifier
from src.config import get_paths
from src.data_pipeline import SchemaError, build_from_files


@pytest.fixture(scope="module")
def con(data_dir):
    return duckdb.connect(str(get_paths(data_dir[0]).db), read_only=True)


# ---------------------------------------------------------------------------
# 01 외부 AI 전송 전 검사
def test_01_small_count_area_not_sent_to_ai():
    """건수 3인 동네는 '결제액 상위 읍면동' 순위·비중으로 AI에 가지 않는다."""
    c = duckdb.connect()
    c.execute("CREATE TABLE vw_lc_daily AS SELECT * FROM (VALUES ('A동', 900000000, 3), ('B동', 500000000, 500)) "
              "t(emd, amount, cnt)")
    c.execute("CREATE TABLE vw_data_quality (metric VARCHAR, value VARCHAR)")
    c.execute("CREATE TABLE vw_bc_monthly_area (ym VARCHAR)")
    view = json.dumps(tools.ai_safe(tools.data_summary(c).ai_view), ensure_ascii=False)
    assert "A동" not in view and "B동" in view


def test_01_screening_names_not_sent_to_ai(con):
    """확인 필요 구역은 AI에 '수'만 간다(구역 이름·배수·결제 채널은 센터 안 화면 전용, 종합 보고서와 같은 기준)."""
    for name in ("compare_with_card", "check_daily"):
        res = tools.run_tool(con, name, {})
        view = json.dumps(tools.ai_safe(res.ai_view), ensure_ascii=False)
        assert "후보" not in tools.ai_safe(res.ai_view) and "후보 수" in view
        for emd in res.local.candidates["읍면동"]:
            assert emd not in view


@pytest.mark.parametrize("name, args", [
    ("data_summary", {}), ("make_report", {"kind": "area", "area": "노형동"}), ("make_report", {"kind": "market"}),
    ("compare_with_card", {}), ("check_daily", {}), ("budget_calc", {}),
    ("query_data", {"sql": "SELECT zip_code, amount, cnt FROM vw_lc_daily LIMIT 5"})])
def test_01_final_gate_blocks_amounts_and_zip(con, name, args):
    """모든 도구: 최종 전송 객체에 금액·건수 항목, 우편번호(5자리 63xxx)가 남지 않는다."""
    view = tools.ai_safe(tools.run_tool(con, name, args).ai_view)
    text = json.dumps(view, ensure_ascii=False)
    assert not (set(re.findall(r'"([^"]+)":', text)) & tools.AI_BLOCKED_KEYS)
    assert not re.search(r"(?<!\d)63\d{3}(?!\d)", text)


# ---------------------------------------------------------------------------
# 02 생성 답변의 수치 검증
def test_02_sign_flip_rejected():
    assert verifier.check("전월 대비 −12.5% 감소", [{"증감률": "+12.5%"}])
    assert verifier.check("전월 대비 12.5% 감소했습니다", [{"전월 대비(%)": 12.5}])
    assert verifier.check("12.5% 늘었습니다", [{"전월 대비(%)": -12.5}])
    assert verifier.check("전월 대비 +12.5% 증가", [{"증감률": "+12.5%"}]) == []
    assert verifier.check("전월 대비 -3.1%", [{"전월 대비(%)": -3.1}]) == []


def test_02_unit_change_rejected():
    """근거는 비중 12.5인데 '12.5억 원'이라고 쓰면 거부(금액은 AI에 보내지 않으므로 근거에 있을 수 없음)."""
    assert verifier.check("결제액은 12.5억 원입니다", [{"비중%": 12.5}])
    assert verifier.check("결제액이 3,000원입니다", [{"후보 수": 3000}])
    assert verifier.check("비중은 12.5%입니다", [{"비중%": 12.5}]) == []
    # 기간 '202407~202506'의 길이(12개월)는 근거로 인정
    assert verifier.check("최근 12개월 동안", [{"기간": "202407~202506"}]) == []
    assert verifier.check("최근 13개월 동안", [{"기간": "202407~202506"}])


# ---------------------------------------------------------------------------
# 03 요청 기간 유지
def test_03_missing_period_is_not_success(con):
    r = tools.run_tool(con, "make_report", {"kind": "market", "start": "202601", "end": "202603"})
    assert not r.ok and "가능한 기간" in r.ai_view
    b = tools.run_tool(con, "budget_calc", {"as_of": "2026-03-01"})
    assert not b.ok and "가능한 기간" in b.ai_view


def test_03_no_period_uses_default(con):
    r = tools.run_tool(con, "make_report", {"kind": "market"})
    assert r.ok and r.args["end"] == reports.months(con)[-1]


# ---------------------------------------------------------------------------
# 04 MAD가 0일 때 단독 급증
def test_04_single_spike_found_when_others_identical():
    c = duckdb.connect()
    months = [f"2024{m:02d}" for m in range(1, 9)]
    lc = [(ym, "제주시", f"동{i}", "B1", 1000.0 * (10 if (i == 0 and ym == months[-1]) else 1), 100)
          for ym in months for i in range(8)]
    bc = [(ym, "제주시", f"동{i}", "B1", "업종", 5000.0, 100, 10.0) for ym in months for i in range(8)]
    c.execute("CREATE TABLE vw_lc_monthly_area (ym VARCHAR, city VARCHAR, bjd VARCHAR, biz_cd VARCHAR, "
              "amount DOUBLE, cnt INT)")
    c.executemany("INSERT INTO vw_lc_monthly_area VALUES (?, ?, ?, ?, ?, ?)", lc)
    c.execute("CREATE TABLE vw_bc_monthly_area (ym VARCHAR, city VARCHAR, bjd VARCHAR, biz_cd VARCHAR, "
              "biz_nm VARCHAR, amount DOUBLE, cnt INT, tourist_amount DOUBLE)")
    c.executemany("INSERT INTO vw_bc_monthly_area VALUES (?, ?, ?, ?, ?, ?, ?, ?)", bc)
    out = screening.compare_with_card(c, screening.load_config())
    assert list(out["bjd"]) == ["동0"]


# ---------------------------------------------------------------------------
# 05 이상일 목록으로 기간 필터
def test_05_period_filter_counts_real_anomaly_days():
    from ui.screen import pick
    df = pd.DataFrame([{"구분": "일별 이상", "읍면동": "연동", "업종": "귀금속", "q_emds": ["연동"],
                        "q_start": "2024-02-01", "q_end": "2024-12-01",
                        "q_days": ["2024-02-01", "2024-02-02", "2024-12-01"]}])
    assert pick(df, reports.ALL, "202406", "202406").empty          # 6월에는 이상일이 없다
    assert pick(df, reports.ALL, "202402", "202402").empty          # 2월만이면 2일 < 기준 3일
    assert len(pick(df, reports.ALL, "202401", "202412")) == 1


# ---------------------------------------------------------------------------
# 06 전년 동기간 비교: 빠진 달이 있으면 증감률을 내지 않음
def test_06_no_yoy_when_prior_months_missing():
    from ui.briefing import _money
    c = duckdb.connect()
    rows = [("202301", 1e8, 100), ("202303", 1e8, 100),               # 2023.02 빠짐
            ("202401", 1e8, 100), ("202402", 1e8, 100), ("202403", 1e8, 100)]
    c.execute("CREATE TABLE vw_lc_daily (ym VARCHAR, amount DOUBLE, cnt INT, emd VARCHAR, d DATE)")
    c.executemany("INSERT INTO vw_lc_daily VALUES (?, ?, ?, '노형동', strptime(?, '%Y%m')::DATE)",
                  [r + (r[0],) for r in rows])
    val, sub, _ = _money(c, reports.ALL, "202401", "202403")
    assert "작년 같은 기간 대비" not in sub and "계산하지 않음" in sub


# ---------------------------------------------------------------------------
# 07 두 데이터의 공통 월이 없으면 '판단 불가'
def test_07_no_common_months_is_undecidable():
    c = duckdb.connect()
    c.execute("CREATE TABLE vw_lc_daily AS SELECT DATE '2023-01-01' + i::INT AS d, strftime(DATE '2023-01-01' + i::INT, '%Y%m') ym "
              "FROM range(5) t(i)")
    c.execute("CREATE TABLE vw_bc_monthly_area AS SELECT '2024' || lpad(i::VARCHAR, 2, '0') ym FROM range(1, 8) t(i)")
    res = screening.run(c)
    assert res.candidates.empty
    assert any("겹치는 달 0개" in m for m in res.skipped)


# ---------------------------------------------------------------------------
# 08 결측 금액과 빈 분석 자료
def _lc_csv(path: Path, amounts):
    pd.DataFrame({"base_ymd": [f"202401{d + 1:02d}" for d in range(len(amounts))], "zip_code": "63000",
                  "card_nm": "x", "biz_nm": "a", "amount": amounts, "cnt": "20", "emd": "노형동"}).to_csv(path, index=False)


def test_08_empty_amounts_rejected(tmp_path):
    _lc_csv(tmp_path / "lc.csv", ["", ""])
    with pytest.raises(SchemaError, match="분석할 수 있는 행이 없습니다"):
        build_from_files([tmp_path / "lc.csv"], [], tmp_path / "e.duckdb")
    assert not (tmp_path / "e.duckdb").exists() and not (tmp_path / "e.building").exists()


def test_08_null_amount_counted_as_excluded(tmp_path):
    _lc_csv(tmp_path / "lc.csv", ["1000", "", "2000"])
    q = build_from_files([tmp_path / "lc.csv"], [], tmp_path / "e.duckdb")
    assert q["lc_excluded_rows"] == 1


# ---------------------------------------------------------------------------
# 09 공개 실데이터만 있을 때도 질문할 수 있다
@pytest.mark.skipif(not public_data.available(), reason="공개 데이터 없음")
def test_09_question_on_public_data_only():
    run = planner.ask(None, "외국인 이용자 비중 알려줘", use_ai=False, hub=True)
    assert run.results["make_report"].ok
    assert run.results["make_report"].args["kind"] in reports.HUB_KINDS


# ---------------------------------------------------------------------------
# 총점검(11/16)에서 추가로 찾은 것
def test_failed_tool_reason_is_in_answer(con):
    run = planner.ask(con, "2020년 1월 1일 기준 예산 언제 바닥나", use_ai=False)
    assert not run.results["budget_calc"].ok
    assert any("기간" in a for a in run.answer) and run.answer != ["결과가 없습니다."]


def test_ai_context_has_no_small_count_area_or_amount_order():
    c = duckdb.connect()
    c.execute("CREATE TABLE vw_lc_daily AS SELECT * FROM (VALUES ('202401', 'A동', 900000000, 3), "
              "('202401', 'B동', 500000000, 500)) t(ym, emd, amount, cnt)")
    ctx = planner._context(c)
    assert "A동" not in ctx and "B동" in ctx and "결제액 순" not in ctx


def test_verifier_accepts_numbers_from_question_and_this_year():
    assert verifier.check("예산 3000억 원 기준으로 계산했습니다", [{"소진일": "2024-12-09"}, {"질문": "예산 3000억이면?"}]) == []
    assert verifier.check("전월 대비 -14.3%, 올해 들어 가장 낮습니다", [{"전월 대비(%)": -14.3}]) == []


def test_user_period_not_widened(con):
    ms = reports.months(con)
    run = planner.AgentRun("q", "기본 모드")
    planner._execute(con, run, "make_report", {"kind": "delivery", "start": ms[-1], "end": ms[-1]}, "시험", {})
    assert run.results["make_report"].args["start"] == ms[-1]


# ---------------------------------------------------------------------------
# 반복 점검 1차(11/16)
def test_query_row_count_not_sent_to_ai(con):
    sql = "SELECT 1 x FROM vw_lc_daily LIMIT (SELECT SUM(cnt) FROM vw_lc_daily WHERE emd='우도면')"
    view = tools.ai_safe(tools.run_tool(con, "query_data", {"sql": sql}).ai_view)
    assert not any(isinstance(v, int) for v in view.values())


def test_unknown_kind_is_rejected(con):
    assert not tools.run_tool(con, "make_report", {"kind": "없는종류"}).ok
    assert tools.run_tool(con, "budget_calc", {"budget_eok": None}).ok          # 빈 값은 기본값으로


@pytest.mark.parametrize("q, period", [
    ("2025년 업종별 현황", ("202501", "202512")),
    ("2024년 3월 노형동 현황", ("202403", "202403")),
    ("2024년 1월부터 6월까지 시장 현황", ("202401", "202406")),
])
def test_basic_mode_keeps_asked_period(con, q, period):
    step = planner.plan_basic(con, q)[0]
    assert (step[1]["start"], step[1]["end"]) == period


def test_basic_mode_area_and_rate(con):
    assert "area" not in planner.plan_basic(con, "서귀포시 업종 현황")[0][1]
    assert planner.plan_basic(con, "적립률 -5%면?")[0][1]["rate_pct"] == -5.0


def test_verifier_round1():
    assert verifier.check("2024년 12월 1위는 일반한식", [{"월": "202412", "순위": 1}]) == []
    assert verifier.check("24.01~24.12 동안", [{"기간": "202401~202412"}]) == []
    assert verifier.check("12월 11일 소진", [{"d": "2024-12-10"}])
    assert verifier.check("결제액이 6.7%로 크게 줄었습니다", [{"x": "+6.7%"}])


def test_area_reports_cannot_be_subtracted():
    """제주 전체 − 다른 지역 = 가린 칸 이 되지 않아야 한다(지역 보고서끼리 빼기)."""
    c = duckdb.connect()
    rows = [("한림읍", "먹깨비", 50), ("애월읍", "먹깨비", 40), ("구좌읍", "먹깨비", 3),
            ("한림읍", "x", 300), ("애월읍", "x", 300), ("구좌읍", "x", 300)]
    c.execute("CREATE TABLE vw_lc_daily AS SELECT '202401' ym, emd, card_nm, NULL::VARCHAR mrkt_nm, "
              "'b' biz_nm, cnt * 1000.0 amount, cnt FROM (VALUES " +
              ", ".join(f"('{e}', '{k}', {n})" for e, k, n in rows) + ") t(emd, card_nm, cnt)")
    total = reports.build_report(c, "delivery", "202401", "202401").simple
    shown = {e: reports.build_report(c, "delivery", "202401", "202401", e).simple for e in ("한림읍", "애월읍")}
    t = total.set_index("구분")["건수"]["먹깨비"]
    vis = [s.set_index("구분")["건수"]["먹깨비"] for s in shown.values()]
    assert isinstance(t, str) or any(isinstance(v, str) for v in vis)       # 최소 하나는 가려져 있어야 함


def test_same_day_in_two_files_counted_once(tmp_path):
    _lc_csv(tmp_path / "a.csv", ["1000", "2000"])
    pd.read_csv(tmp_path / "a.csv").assign(mrkt_nm="").to_csv(tmp_path / "c.csv", index=False)
    build_from_files([tmp_path / "a.csv", tmp_path / "c.csv"], [], tmp_path / "e.duckdb")
    c = duckdb.connect(str(tmp_path / "e.duckdb"), read_only=True)
    assert c.execute("SELECT SUM(amount) FROM vw_lc_daily").fetchone()[0] == 3000


def test_budget_text_when_not_depleted(con):
    from datetime import date

    from src import budget
    r = budget.calculate(con, 1e15, 0.001, date(2024, 6, 30))
    assert "2년 안에는 소진되지 않" in " ".join(budget.summary_lines(r)) and "같은 날" not in budget.range_text(r)
    r0 = budget.calculate(con, 154e8, 0.1, date(2024, 6, 30), remaining=0)
    assert "입력한" in budget.summary_lines(r0)[0]


# ---------------------------------------------------------------------------
# 반복 점검 2차(11/16)
def _grid_con(rows):
    c = duckdb.connect()
    c.execute("CREATE TABLE vw_lc_daily AS SELECT '202405' ym, emd, biz_nm, NULL::VARCHAR card_nm, NULL::VARCHAR mrkt_nm, "
              "cnt * 1000.0 amount, cnt FROM (VALUES " +
              ", ".join(f"('{e}', '{k}', {n})" for e, k, n in rows) + ") t(emd, biz_nm, cnt)")
    return c


def test_masked_cell_not_solvable_by_combining_reports():
    """행·열 합을 연립해도 가린 칸 값이 하나로 정해지지 않는다(선형대수 점검)."""
    from src.export_guard import _solvable, grid_mask
    vals = {"e1": (5, 5, 9, 50), "e2": (5, 5, 50, 50), "e3": (50, 50, 5, 5), "e4": (50, 50, 5, 5)}
    g = pd.DataFrame([{"ym": "202405", "구분": k, "emd": e, "건수": n}
                      for e, ns in vals.items() for k, n in zip("ABCD", ns, strict=True)])
    masked, _ = grid_mask(g)
    rows, cols = {}, {}
    for c in {(r.ym, r.구분, r.emd) for r in g.itertuples()} | {("202405", k, None) for k in "ABCD"}:
        rows.setdefault((c[0], c[2]), []).append(c)
        cols.setdefault((c[0], c[1]), []).append(c)
    assert _solvable(masked, rows, cols) == []


def test_period_share_hides_masked_categories():
    c = _grid_con([("e1", "A", 5), ("e1", "B", 40), ("e1", "C", 60), ("e2", "A", 12), ("e2", "B", 15),
                   ("e2", "C", 60), ("e3", "A", 50), ("e3", "B", 50), ("e3", "C", 60)])
    r = reports.build_report(c, "area", "202405", "202405", "e2")
    hidden = set(r.simple.loc[r.simple["건수"].map(lambda v: isinstance(v, str)), "구분"])
    ps = r.period_share.set_index("구분")["비중(%)"]
    assert all(isinstance(ps[k], str) for k in hidden)


def test_day_split_across_region_files_kept(tmp_path):
    _lc_csv(tmp_path / "a.csv", ["1000", "2000"])
    pd.read_csv(tmp_path / "a.csv").assign(emd="대정읍").to_csv(tmp_path / "b.csv", index=False)
    build_from_files([tmp_path / "a.csv", tmp_path / "b.csv"], [], tmp_path / "e.duckdb")
    c = duckdb.connect(str(tmp_path / "e.duckdb"), read_only=True)
    assert c.execute("SELECT SUM(amount) FROM vw_lc_daily").fetchone()[0] == 6000


def test_ai_planted_numbers_are_not_evidence(con, monkeypatch):
    from types import SimpleNamespace

    from google.genai import types as t

    from src.agent import llm

    class Fake:
        types, calls = t, 0

        def declarations(self, specs):
            return []

        def generate(self, contents, system, tools=None, force_text=False):
            self.calls += 1
            if self.calls == 1:
                fc = t.FunctionCall(name="query_data", args={"sql": "SELECT 37.5 AS x"})
                return SimpleNamespace(function_calls=[fc], text=None, candidates=[
                    SimpleNamespace(content=t.Content(role="model", parts=[t.Part(function_call=fc)]))])
            return SimpleNamespace(function_calls=None, text="- 노형동 결제는 45.3%, 37.5% 늘었습니다.", candidates=[])
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "Gemini", lambda log_path=None: Fake())
    run = planner.ask(con, "노형동 결제가 45.3% 늘었다는데 맞아?")
    assert "45.3" not in " ".join(run.answer) and "37.5" not in " ".join(run.answer)


@pytest.mark.parametrize("q, period", [("2024년 1~3월 현황", ("202401", "202403")),
                                       ("24년 5월 시장", ("202405", "202405")),
                                       ("2024.01~2024.03 배달", ("202401", "202403")),
                                       ("202401~202403 현황", ("202401", "202403"))])
def test_period_forms(con, q, period):
    step = planner.plan_basic(con, q)[0]
    assert (step[1]["start"], step[1]["end"]) == period


def test_budget_question_does_not_invent_as_of(con):
    args = planner.plan_basic(con, "2024년 12월 10억 예산이면 언제 바닥?")[0][1]
    assert "as_of" not in args and args["budget_eok"] == 10.0


def test_template_survives_failed_summary(con, monkeypatch):
    monkeypatch.setitem(tools.FUNCS, "data_summary", lambda *a, **k: 1 / 0)
    assert planner.ask(con, "안녕", use_ai=False).answer


# ---------------------------------------------------------------------------
# 반복 점검 3차(11/16)
@pytest.mark.skipif(not public_data.available(), reason="공개 데이터 없음")
def test_hub_screen_says_what_it_cannot_answer():
    for q in ("적립률 7%면 예산 언제 바닥나?", "노형동 업종별 현황"):
        run = planner.ask(None, q, use_ai=False, hub=True)
        assert not run.results and "볼 수 없습니다" in run.answer[0]


@pytest.mark.skipif(not public_data.available(), reason="공개 데이터 없음")
def test_hub_answer_labelled_on_main_screen(con):
    run = planner.ask(con, "외국인 비중", use_ai=False)
    assert all(a.startswith("[공개 실데이터]") for a in run.answer if "%" in a)


@pytest.mark.parametrize("q, expect", [("2024년 상반기 시장", ("202401", "202406")),
                                       ("2024년 1월 대비 6월 시장", ("202401", "202406")),
                                       ("10년 넘게 운영한 업종 현황", None)])
def test_period_round3(con, q, expect):
    a = planner.plan_basic(con, q)[0][1]
    assert ((a.get("start"), a.get("end")) if expect else a.get("start")) == expect


def test_spike_word_variants(con):
    assert planner.plan_basic(con, "평소랑 다르게 결제가 튄 곳 찾아줘")[0][0] == "compare_with_card"


def _mk_lc(rows):
    """rows: (ym, emd, mrkt_nm, cnt)"""
    c = duckdb.connect()
    c.execute("CREATE TABLE vw_lc_daily (ym VARCHAR, emd VARCHAR, mrkt_nm VARCHAR, card_nm VARCHAR, biz_nm VARCHAR, "
              "amount DOUBLE, cnt INT, d DATE)")
    c.executemany("INSERT INTO vw_lc_daily VALUES (?, ?, ?, NULL, 'b', ?, ?, strptime(?, '%Y%m')::DATE)",
                  [(ym, e, m, n * 1000.0, n, ym) for ym, e, m, n in rows])
    return c


def test_one_small_market_does_not_blank_other_areas():
    c = _mk_lc([("202401", "일도1동", "동문시장", 5), ("202401", "일도1동", None, 300), ("202401", "노형동", None, 500),
                ("202401", "연동", "서문시장", 40), ("202401", "연동", None, 400)])
    assert reports.build_report(c, "market", "202401", "202401", "노형동").simple["건수"].iloc[0] == 500


def test_card_total_skips_small_months():
    from ui.briefing import _money
    c = _mk_lc([("202401", "z동", None, 5), ("202402", "z동", None, 900)])
    val, sub, _ = _money(c, "z동", "202401", "202402")
    assert val == "90만 원" and "10 미만인 달 1개" in sub


def test_rows_differing_only_in_market_are_kept(tmp_path):
    df = pd.DataFrame({"base_ymd": "20240115", "zip_code": "63000", "card_nm": "x", "biz_nm": "a", "amount": "10000",
                       "cnt": "1", "emd": "일도1동", "mrkt_nm": ["동문시장", ""]})
    df.to_csv(tmp_path / "lc.csv", index=False)
    build_from_files([tmp_path / "lc.csv"], [], tmp_path / "e.duckdb")
    c = duckdb.connect(str(tmp_path / "e.duckdb"), read_only=True)
    assert c.execute("SELECT SUM(cnt) FROM vw_lc_daily").fetchone()[0] == 2


# ---------------------------------------------------------------------------
# 반복 점검 4차(11/16)
def test_mask_same_regardless_of_row_order():
    from src.export_guard import grid_mask
    rng = np.random.default_rng(0)
    g = pd.DataFrame([{"ym": ym, "구분": k, "emd": f"e{i}", "건수": int(rng.choice([3, 5, 8, 40, 200]))}
                      for ym in ("202401", "202402") for k in "ABCDE" for i in range(8)])
    base = grid_mask(g)[0]
    for seed in range(5):
        assert grid_mask(g.sample(frac=1, random_state=seed))[0] == base
    assert grid_mask(g[g.ym == "202401"])[0] == {c for c in base if c[0] == "202401"}   # 기간을 바꿔도 같은 달은 같게


def test_single_mask_label():
    from src.export_guard import MASK, MASK_SECONDARY
    assert MASK == MASK_SECONDARY


def test_round4_planner(con):
    assert planner.plan_basic(con, "노현동 업종별 현황")[0][1]["area"] == "노현동"         # 오타는 '찾지 못함'으로
    assert not tools.run_tool(con, "make_report", {"kind": "area", "area": "노현동"}).ok
    if public_data.available():
        assert planner._find_biz("편의점 이용자 구성") == "체인화 편의점"


@pytest.mark.parametrize("q", ["업종별로 정리하면?", "2024년 6월이면 업종별 현황은?", "전통시장 매출 정리해주면 좋겠어",
                               "소비활동 현황 보여줘", "매출변동 업종 현황", "배달앱 이용 추이 보여주면"])
def test_everyday_words_are_not_area_names(con, q):
    assert "area" not in planner.plan_basic(con, q)[0][1]


# ---------------------------------------------------------------------------
# 11/16 기획서 대조: 확인 필요 구역 이름은 AI에 보내지 않고 화면에서만 덧붙인다
def test_ai_answer_shows_area_names_locally(con, monkeypatch):
    from types import SimpleNamespace

    from google.genai import types as t

    from src.agent import llm

    class Fake:
        types, calls = t, 0

        def declarations(self, specs):
            return []

        def generate(self, contents, system, tools=None, force_text=False):
            self.calls += 1
            if self.calls == 1:
                fc = t.FunctionCall(name="compare_with_card", args={})
                return SimpleNamespace(function_calls=[fc], text=None, candidates=[
                    SimpleNamespace(content=t.Content(role="model", parts=[t.Part(function_call=fc)]))])
            return SimpleNamespace(function_calls=None, text="- 확인이 필요한 구역을 찾았습니다.", candidates=[])
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "Gemini", lambda log_path=None: Fake())
    run = planner.ask(con, "확인이 필요한 구역 찾아줘")
    names = list(run.results["compare_with_card"].local.candidates["읍면동"])
    assert any(n in " ".join(run.answer) for n in names) and any(a.startswith("🔒") for a in run.answer)
