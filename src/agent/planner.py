"""에이전트 실행: 질문 → 실행 계획 → 도구 실행 → 결과 점검(필요하면 조건을 바꿔 다시) → 답변 → 숫자 대조.

AI 모드 : Gemini가 도구를 고르고(함수 호출), 결과를 보고 다음 도구를 고른다. 한 요청당 AI 호출 최대 3회.
기본 모드: 키가 없거나 연결이 막히면 자동 전환. 질문의 낱말로 기능을 고르고 정해진 실행 계획을 따른다.
두 모드 모두 숫자는 로컬 계산에서만 나오고, 결과 점검 규칙(checker)은 똑같이 적용된다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import budget, reports
from ..screening import load_config
from . import llm, tools, verifier

PROMPT = (Path(__file__).parent / "prompts" / "system.md").read_text(encoding="utf-8")
MAX_TOOL_RUNS = 8


@dataclass
class Step:
    thought: str                 # 왜 이 행동을 했는지
    tool: str | None = None      # 실행한 도구
    args: dict = field(default_factory=dict)
    result: str = ""             # 결과 한 줄


@dataclass
class AgentRun:
    question: str
    mode: str                                   # "AI 모드" | "기본 모드"
    steps: list[Step] = field(default_factory=list)
    answer: list[str] = field(default_factory=list)
    results: dict = field(default_factory=dict)  # 도구 이름 → 마지막 ToolResult
    page: str = "home"                          # 결과를 보여 줄 화면: home|report|screen|budget
    note: str = ""                              # 모드 전환 이유 등
    ai_calls: int = 0


PAGE_OF = {"make_report": "report", "compare_with_card": "screen", "check_daily": "screen",
           "budget_calc": "budget", "data_summary": "home", "query_data": "home"}


# ---------------------------------------------------------------------------
# 결과 점검 (두 모드 공통)
def _execute(con, run: AgentRun, name: str, args: dict, thought: str, ctx: dict) -> tools.ToolResult:
    res = tools.run_tool(con, name, args, **ctx)
    run.steps.append(Step(thought, name, res.args, res.summary))
    run.results[name] = res
    run.page = PAGE_OF.get(name, run.page)
    return _check(con, run, res, ctx)


def _check(con, run: AgentRun, res: tools.ToolResult, ctx: dict) -> tools.ToolResult:
    if res.name == "make_report" and res.local is not None:
        masked = res.ai_view.get("가린 칸 비율", 0)
        if (not res.ok or masked > 0.3) and res.args.get("start"):
            ms = reports.months(con, res.args.get("kind"))
            wider = dict(res.args, start=ms[0])
            if wider["start"] != res.args["start"]:
                again = tools.run_tool(con, "make_report", wider, **ctx)
                run.steps.append(Step(f"가린 칸이 {masked:.0%}라 기간을 처음 달까지 넓혀 다시 집계합니다.",
                                      "make_report", again.args, again.summary))
                run.results["make_report"] = again
                return again
    if res.name in ("compare_with_card", "check_daily") and res.local is not None:
        sres = res.local
        if res.ai_view.get("후보 수", 0) == 0 and not sres.skipped:
            cfg = tools.relaxed(load_config())
            again = tools.run_tool(con, res.name, {}, **{**ctx, "cfg": cfg})
            run.steps.append(Step("확인 대상이 0건이라 기준을 한 단계 낮춰 다시 찾습니다.", res.name, {}, again.summary))
            run.results[res.name] = again
            if again.ai_view.get("후보 수", 0) == 0:
                run.steps.append(Step("낮춘 기준으로도 없어 '해당 없음'으로 보고합니다."))
            return again
    return res


# ---------------------------------------------------------------------------
# 기본 모드: 낱말로 실행 계획 고르기
def _find_area(q: str, areas: list[str]) -> str | None:
    for a in sorted(areas, key=len, reverse=True):
        if a in q or (len(a) >= 3 and a[:-1] in q):
            return a
    return None


def plan_basic(con, q: str) -> list[tuple[str, dict, str]]:
    areas = reports.areas(con)
    ms = reports.months(con)
    area = _find_area(q, areas)
    yr = re.search(r"(20\d\d)\s*년", q)
    period = {}
    if yr and f"{yr.group(1)}01" <= ms[-1]:
        y = yr.group(1)
        inside = [m for m in ms if m.startswith(y)]
        if inside:
            period = {"start": inside[0], "end": inside[-1]}

    if any(k in q for k in ("예산", "소진", "적립률", "바닥")):
        args = {}
        if m := re.search(r"(\d+(?:\.\d+)?)\s*%", q):
            args["rate_pct"] = float(m.group(1))
        if m := re.search(r"(\d+(?:\.\d+)?)\s*억", q):
            args["budget_eok"] = float(m.group(1))
        if m := re.search(r"(20\d\d)[.\-/년\s]+(\d{1,2})[.\-/월\s]+(\d{1,2})", q):
            args["as_of"] = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        return [("budget_calc", args, "질문에 '예산·소진·적립률'이 있어 예산 소진 계산을 실행합니다.")]
    if any(k in q for k in ("급증", "이상", "부정", "확인이 필요", "의심", "튀")):
        return [("compare_with_card", {}, "급증 구역 질문이라 먼저 일반 카드와 비교합니다."),
                ("check_daily", {}, "일반 카드에 없는 업종은 일별로 따로 확인합니다.")]
    if any(k in q for k in ("도민", "외국인", "도외", "법인", "이용자 구성", "공개 데이터", "카드 소비")):
        from .. import public_data
        if public_data.available():
            biz = next((b for b in public_data.biz_list() if b in q or b.split()[0] in q), None)
            if "업종" in q and not biz:
                grp = next((g for g in public_data.GROUPS if g in q or g.replace("도외 ", "") in q), None)
                return [("make_report", {"kind": "hub_biz", "area": grp},
                         "이용자별 업종 소비 질문이라 공개 실데이터(허브 카드)로 업종별 보고서를 만듭니다.")]
            return [("make_report", {"kind": "hub_users", "area": biz},
                     "도민·도외 내국인·외국인 질문이라 공개 실데이터(허브 카드)로 이용자 구성 보고서를 만듭니다.")]
    where = {"area": area} if area else {}
    at = f"'{area}' " if area else "제주 전체 "
    if any(k in q for k in ("시장",)):
        return [("make_report", {"kind": "market", **where, **period}, f"전통시장 질문이라 {at}전통시장 현황을 만듭니다.")]
    if any(k in q for k in ("배달", "먹깨비")):
        return [("make_report", {"kind": "delivery", **where, **period}, f"배달앱 질문이라 {at}공공배달앱 현황을 만듭니다.")]
    if any(k in q for k in ("동지역", "읍면", "도농", "읍·면")):
        return [("make_report", {"kind": "urban_rural", **period}, "제주 전체 동·읍·면 비교 현황을 만듭니다.")]
    if area or any(k in q for k in ("업종", "현황", "보고서")):
        why = f"'{area}'이(가) 질문에 있어" if area else "동네 이름이 없어 제주 전체로"
        return [("make_report", {"kind": "area", **where, **period}, f"{why} 업종별 현황을 만듭니다.")]
    return [("data_summary", {}, "어떤 기능인지 분명하지 않아 데이터 요약부터 보여 드립니다.")]


def _template_answer(run: AgentRun) -> list[str]:
    out: list[str] = []
    r = run.results
    if "make_report" in r and r["make_report"].local is not None:
        out += r["make_report"].local.bullets
    for name in ("compare_with_card", "check_daily"):
        if name in r and r[name].local is not None:
            v = r[name].ai_view
            label = "일반 카드와 비교" if name == "compare_with_card" else "일별 이상 확인"
            if v["판단 불가"]:
                out += [f"{label}: 판단 불가 — {m}" for m in v["판단 불가"]]
            elif v["후보 수"] == 0:
                out.append(f"{label}: 확인이 필요한 구역이 없습니다.")
            else:
                names = ", ".join(f"{c['읍면동']} {c['업종']}({c['기간']})" for c in v["후보"][:4])
                out.append(f"{label}: 확인이 필요한 구역 {v['후보 수']}곳 — {names}")
    if "budget_calc" in r and r["budget_calc"].local is not None:
        out += budget.summary_lines(r["budget_calc"].local[0])
    if "data_summary" in r:
        v = r["data_summary"].ai_view
        tops = ", ".join(f"{t['순위']}위 {t['읍면동']}({t['비중%']}%)" for t in v["결제액 상위 읍면동(순위·비중%)"][:3])
        out += [f"탐나는전 {v['탐나는전 개월 수']}개월({v['탐나는전 기간']}), 카드 데이터 {v['카드 데이터 개월 수']}개월이 있습니다.",
                f"결제액 상위: {tops}",
                "예: '노형동 업종별 현황', '확인이 필요한 구역 찾아줘', '적립률 7%면 예산 언제 바닥나?'"]
    if "query_data" in r:
        out.append(r["query_data"].summary)
    return out or ["결과가 없습니다."]


def run_basic(con, q: str, ctx: dict, note: str = "") -> AgentRun:
    run = AgentRun(q, "기본 모드", note=note)
    for name, args, thought in plan_basic(con, q):
        _execute(con, run, name, args, thought, ctx)
    run.answer = _template_answer(run)
    return run


# ---------------------------------------------------------------------------
# AI 모드
def _context(con) -> str:
    ms = reports.months(con)
    areas = reports.areas(con)[:20]
    return (f"[데이터] 탐나는전 월: {ms[0]}~{ms[-1]} / 읍면동(결제액 순): {', '.join(areas)}\n"
            "[메모] 숫자는 도구 결과에서만 인용하세요.")


def run_ai(con, q: str, ctx: dict, log_path: Path | None = None) -> AgentRun:
    g = llm.Gemini(log_path)
    t = g.types
    run = AgentRun(q, "AI 모드")
    decls = g.declarations(tools.SPECS)
    contents = [t.Content(role="user", parts=[t.Part.from_text(text=f"{_context(con)}\n\n[질문] {q}")])]
    views: list = []
    runs = 0
    text = ""
    while True:
        last_call = g.calls >= llm.MAX_CALLS - 1 or runs >= MAX_TOOL_RUNS
        resp = g.generate(contents, PROMPT, tools=decls, force_text=last_call)
        run.ai_calls = g.calls
        calls = resp.function_calls or []
        if not calls or last_call:
            text = resp.text or ""
            break
        contents.append(resp.candidates[0].content)
        parts = []
        for fc in calls[: MAX_TOOL_RUNS - runs]:
            args = dict(fc.args or {})
            res = _execute(con, run, fc.name, args,
                           f"AI가 '{tools.SPECS.get(fc.name, {}).get('title', fc.name)}'을(를) 골랐습니다.", ctx)
            runs += 1
            safe = tools.ai_safe(res.ai_view)
            views.append(safe)
            parts.append(t.Part.from_function_response(name=fc.name, response={"ok": res.ok, "result": safe}))
        contents.append(t.Content(role="user", parts=parts))

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    bad = verifier.check(text, views) if views else verifier.numbers(text)
    if not lines:
        run.answer = _template_answer(run)
        run.steps.append(Step("AI 답변이 비어 있어 양식 문장으로 답합니다."))
    elif bad:
        run.answer = _template_answer(run)
        run.steps.append(Step(f"AI 답변의 숫자 {bad[:5]}가 도구 결과에 없어, 양식 문장으로 바꿨습니다(숫자 대조)."))
    else:
        run.answer = lines
        run.steps.append(Step("답변 속 숫자를 도구 결과와 대조했습니다: 모두 일치."))
    return run


def ask(con, q: str, *, db_path=None, log_path: Path | None = None, use_ai: bool = True) -> AgentRun:
    """질문 하나를 처리한다. AI 모드가 안 되면 기본 모드로 자동 전환."""
    q = (q or "").strip()
    ctx = {"db_path": db_path, "cache": {}}    # cache: 한 질문 안에서 같은 계산을 다시 하지 않게
    if use_ai and llm.available():
        try:
            return run_ai(con, q, ctx, log_path)
        except llm.LLMUnavailable as e:
            return run_basic(con, q, ctx, note=f"{e} → 기본 모드로 전환했습니다.")
    reason = "AI 키가 없어 기본 모드로 실행했습니다." if use_ai else ""
    return run_basic(con, q, ctx, note=reason)
