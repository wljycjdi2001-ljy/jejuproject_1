"""에이전트: 기본 모드 실행 계획, 결과 점검 규칙, AI 모드 반복(가짜 Gemini), 숫자 대조, 외부 전송 범위."""
import json
from types import SimpleNamespace

import duckdb
import pytest

from src.agent import llm, planner, tools, verifier
from src.config import get_paths


@pytest.fixture(scope="module")
def con(data_dir):
    return duckdb.connect(str(get_paths(data_dir[0]).db), read_only=True)


@pytest.mark.parametrize("q, first_tool, page", [
    ("노형동 업종별 현황 보여줘", "make_report", "report"),
    ("확인이 필요한 구역 찾아줘", "compare_with_card", "screen"),
    ("적립률 7%면 예산 언제 바닥나?", "budget_calc", "budget"),
    ("전통시장 비중", "make_report", "report"),
    ("안녕", "data_summary", "home"),
])
def test_basic_mode_picks_tool(con, q, first_tool, page):
    run = planner.ask(con, q, use_ai=False)
    assert run.mode == "기본 모드" and run.steps[0].tool == first_tool and run.page == page
    assert run.answer


def test_basic_mode_reads_rate_from_question(con):
    run = planner.ask(con, "적립률 7%면 예산 언제 바닥나?", use_ai=False)
    assert run.results["budget_calc"].args["rate_pct"] == 7.0


def test_zero_candidates_retries_with_relaxed_criteria(con, monkeypatch):
    strict = tools.relaxed  # 원래 함수
    cfg = planner.load_config()
    cfg["compare_with_card"]["robust_z_threshold"] = 99      # 아무것도 안 걸리게
    cfg["compare_with_card"]["min_lc_ratio"] = 99
    monkeypatch.setattr(planner, "load_config", lambda: cfg)
    run = planner.AgentRun("q", "기본 모드")
    planner._execute(con, run, "compare_with_card", {}, "시험", {"cfg": cfg})
    assert any("한 단계 낮춰" in s.thought for s in run.steps)
    assert strict is tools.relaxed


def test_ai_view_has_no_simple_totals(con):
    """외부 AI로 가는 요약에는 금액 합계(원·억 원)가 없어야 한다."""
    for name, args in [("data_summary", {}), ("make_report", {"kind": "area", "area": "노형동"}),
                       ("budget_calc", {}), ("compare_with_card", {})]:
        view = json.dumps(tools.ai_safe(tools.run_tool(con, name, args).ai_view), ensure_ascii=False)
        assert "억 원" not in view and "amount" not in view and "결제액\": " not in view, name
    rb_view = tools.run_tool(con, "budget_calc", {}).ai_view
    assert "남은 예산" not in json.dumps(rb_view, ensure_ascii=False)


def test_verifier_flags_invented_numbers():
    views = [{"비중%": 21.6, "전월 대비": 148.9, "날짜": "2024-12-09"}]
    assert verifier.check("일반한식 비중 21.6%, 전월 대비 +148.9%, 2024-12-09 소진", views) == []
    assert verifier.check("비중은 35.2%입니다", views) == ["35.2%"]
    # 지어낸 날짜·작은 비율·배수·개수도 잡는다 (점검에서 발견된 구멍)
    assert verifier.check("소진 예상일은 2024.11.03입니다", views)
    assert verifier.check("비중 12%입니다", views) == ["12%"]
    assert verifier.check("평소 대비 1.4배", [{"배수": 2.5}]) == ["1.4배"]
    assert verifier.check("2024-12-09에 소진, 24.12.09", views) == []


class FakeGemini:
    """가짜 Gemini: 1회차에 make_report를 부르고, 2회차에 답한다."""
    def __init__(self, answer):
        from google.genai import types
        self.types, self.calls, self.answer = types, 0, answer

    def declarations(self, specs):
        return []

    def generate(self, contents, system, tools=None, force_text=False):
        self.calls += 1
        t = self.types
        if self.calls == 1 and not force_text:
            fc = t.FunctionCall(name="make_report", args={"kind": "area", "area": "노형동"})
            content = t.Content(role="model", parts=[t.Part(function_call=fc)])
            return SimpleNamespace(function_calls=[fc], text=None, candidates=[SimpleNamespace(content=content)])
        return SimpleNamespace(function_calls=None, text=self.answer, candidates=[])


def test_ai_loop_uses_tool_and_passes_number_check(con, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "Gemini", lambda log_path=None: FakeGemini(
        "- 노형동은 2024년 5월 '일반한식'이 전월 대비 +148.9%로 가장 크게 변했습니다."))
    run = planner.ask(con, "노형동 어떤 업종이 늘었어?")
    assert run.mode == "AI 모드" and run.steps[0].tool == "make_report" and run.page == "report"
    assert "148.9" in run.answer[0]
    assert "모두 일치" in run.steps[-1].thought


def test_ai_invented_number_falls_back_to_template(con, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "Gemini", lambda log_path=None: FakeGemini("- 일반한식이 777.7% 늘었습니다."))
    run = planner.ask(con, "노형동 어떤 업종이 늘었어?")
    assert "777.7" not in " ".join(run.answer) and "숫자 대조" in run.steps[-1].thought


def test_ai_failure_switches_to_basic_mode(con, monkeypatch):
    def boom(log_path=None):
        raise llm.LLMUnavailable("AI 사용 크레딧이 없습니다")
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "Gemini", boom)
    run = planner.ask(con, "확인이 필요한 구역 찾아줘")
    assert run.mode == "기본 모드" and "기본 모드로 전환" in run.note and run.page == "screen"


def test_query_tool_is_read_only(con, data_dir):
    db = get_paths(data_dir[0]).db
    bad = tools.run_tool(con, "query_data", {"sql": "DROP TABLE tb_local_currency"}, db_path=db)
    assert not bad.ok
    ok = tools.run_tool(con, "query_data", {"sql": "SELECT emd, SUM(cnt) cnt FROM vw_lc_daily GROUP BY emd"}, db_path=db)
    assert ok.ok and set(ok.ai_view) == {"결과", "컬럼"}          # AI에는 결과 유무·컬럼 이름만


def test_sql_error_text_never_reaches_ai(con, data_dir):
    """오류 원문에 섞인 합계가 AI로 가면 안 된다 (형변환 오류에 값이 찍히는 경로)."""
    res = tools.run_tool(con, "query_data",
                         {"sql": "SELECT CAST(CAST(SUM(amount) AS VARCHAR)||'x' AS INTEGER) FROM vw_lc_daily"})
    assert not res.ok and set(res.ai_view) == {"오류"}
    assert not any(ch.isdigit() for ch in res.ai_view["오류"])        # 숫자(합계)가 한 글자도 없어야 함


@pytest.mark.parametrize("args", [{"budget_eok": "abc"}, {"budget_eok": 0}, {"rate_pct": -5}, {"rate_pct": "칠"}])
def test_budget_tool_rejects_bad_ai_args(con, args):
    """화면에서는 막히는 값이 AI 도구 호출로 들어와도 엉뚱한 소진일을 내지 않는다."""
    r = tools.run_tool(con, "budget_calc", args)
    assert not r.ok and "오류" in r.ai_view


def test_tool_error_becomes_failed_result(con, monkeypatch):
    """도구 안에서 예상 못 한 오류가 나도 화면이 멈추지 않고, 오류 원문은 AI에 가지 않는다."""
    def boom(*a, **k):
        raise RuntimeError("SUM=123456789 비밀 값")
    monkeypatch.setitem(tools.FUNCS, "data_summary", boom)
    r = tools.run_tool(con, "data_summary", {})
    assert not r.ok and "123456789" not in json.dumps(r.ai_view, ensure_ascii=False)


def test_screening_runs_once_per_question(con, monkeypatch):
    calls = []
    real = tools.screening.run
    monkeypatch.setattr(tools.screening, "run", lambda c, cfg=None: calls.append(1) or real(c, cfg))
    planner.ask(con, "확인이 필요한 구역 찾아줘", use_ai=False)
    assert len(calls) == 1


def test_report_tool_orders_reversed_period(con):
    r = tools.run_tool(con, "make_report", {"kind": "market", "start": "202412", "end": "202401"})
    assert r.args["start"] == "202401" and r.args["end"] == "202412"


# ---------------------------------------------------------------------------
# 서버 붐빔(503): 같은 모델로 한 번 더 → 다음 모델로. 키가 틀린 오류(403)는 다시 시도하지 않는다.
class _Busy(Exception):
    def __init__(self, code):
        super().__init__(f"{code} UNAVAILABLE. This model is currently experiencing high demand." if code == 503
                         else f"{code} DEADLINE_EXCEEDED" if code >= 500 else f"{code} PERMISSION_DENIED")
        self.code = code


def _gemini(script):
    """script: 모델 이름 → 그 모델이 차례로 낼 결과(예외면 raise)."""
    from google.genai import types
    tried = []

    class Models:
        def generate_content(self, model, contents, config):
            tried.append(model)
            r = script[model].pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    g = object.__new__(llm.Gemini)
    g.types, g.calls, g.log_path = types, 0, None
    g.client = type("C", (), {"models": Models()})()
    g.models = ["m1", "m2", "m3"]
    g.model = "m1"
    return g, tried


class _Resp:
    text, function_calls = "ok", None


def test_busy_server_retries_then_switches_model(monkeypatch):
    monkeypatch.setattr(llm, "BUSY_WAIT_S", 0)
    g, tried = _gemini({"m1": [_Busy(503), _Busy(503)], "m2": [_Busy(503)], "m3": [_Resp()]})
    assert g.generate(["q"], system="s").text == "ok"
    assert tried == ["m1", "m1", "m2", "m3"]
    assert g.model == "m3" and g.calls == 1          # 실패한 시도는 호출 수에 넣지 않음


def test_busy_everywhere_gives_clear_message(monkeypatch):
    monkeypatch.setattr(llm, "BUSY_WAIT_S", 0)
    g, tried = _gemini({"m1": [_Busy(503)] * 2, "m2": [_Busy(503)], "m3": [_Busy(503)]})
    with pytest.raises(llm.LLMUnavailable, match="붐빕니다"):
        g.generate(["q"], system="s")
    assert len(tried) == 4                            # 끝없이 다시 하지 않음


def test_bad_key_is_not_retried(monkeypatch):
    monkeypatch.setattr(llm, "BUSY_WAIT_S", 0)
    g, tried = _gemini({"m1": [_Busy(403)]})
    with pytest.raises(llm.LLMUnavailable, match="키"):
        g.generate(["q"], system="s")
    assert tried == ["m1"]


def test_later_call_on_last_model_can_go_back_to_first(monkeypatch):
    monkeypatch.setattr(llm, "BUSY_WAIT_S", 0)
    g, tried = _gemini({"m3": [_Busy(504), _Busy(503)], "m1": [_Resp()]})
    g.model = "m3"                                    # 앞 호출에서 m3로 넘어온 상태
    assert g.generate(["q"], system="s").text == "ok"
    assert tried == ["m3", "m3", "m1"]


def test_busy_retries_stop_after_time_budget(monkeypatch):
    monkeypatch.setattr(llm, "BUSY_WAIT_S", 0)
    monkeypatch.setattr(llm, "BUSY_BUDGET_S", 0)      # 시간을 다 썼으면 더 기다리지 않고 기본 모드로
    g, tried = _gemini({"m1": [_Busy(504)]})
    with pytest.raises(llm.LLMUnavailable, match="붐빕니다"):
        g.generate(["q"], system="s")
    assert tried == ["m1"]
