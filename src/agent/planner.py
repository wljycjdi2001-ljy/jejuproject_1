"""에이전트 실행: 질문 → 실행 계획 → 도구 실행 → 결과 점검(필요하면 조건을 바꿔 다시) → 답변 → 숫자 대조.

AI 모드 : Gemini가 도구를 고르고(함수 호출), 결과를 보고 다음 도구를 고른다. 한 요청당 AI 호출 최대 3회.
기본 모드: 키가 없거나 연결이 막히면 자동 전환. 질문의 낱말로 기능을 고르고 정해진 실행 계획을 따른다.
두 모드 모두 숫자는 로컬 계산에서만 나오고, 결과 점검 규칙(checker)은 똑같이 적용된다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import budget, public_data, reports
from .. import screening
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
    screen_area: str | None = None              # 확인 필요 구역 질문에 나온 동네(답변·화면을 이 동네로 좁힘)
    screen_period: tuple[str, str] | None = None  # 확인 필요 구역 질문에 나온 기간(YYYYMM, YYYYMM)


PAGE_OF = {"make_report": "report", "compare_with_card": "screen", "check_daily": "screen",
           "budget_calc": "budget", "data_summary": "home", "query_data": "home"}


# ---------------------------------------------------------------------------
# 결과 점검 (두 모드 공통)
def _execute(con, run: AgentRun, name: str, args: dict, thought: str, ctx: dict) -> tools.ToolResult:
    res = tools.run_tool(con, name, args, **ctx)
    if name in ("compare_with_card", "check_daily"):
        # 도구는 제주 전체·전체 기간을 계산하고, 질문 속 동네·기간은 답할 때 고른다(화면과 같은 pick 기준)
        run.screen_area = args.get("area") or run.screen_area
        if args.get("start"):
            run.screen_period = (args["start"], args.get("end") or args["start"])
    run.steps.append(Step(thought, name, res.args, res.summary))
    run.results[name] = res
    run.page = PAGE_OF.get(name, run.page)
    return _check(con, run, res, ctx, asked=bool(args.get("start") or args.get("end")))


def _check(con, run: AgentRun, res: tools.ToolResult, ctx: dict, asked: bool = False) -> tools.ToolResult:
    if res.name == "make_report" and res.local is not None:
        masked = res.ai_view.get("가린 칸 비율", 0)
        if asked and masked > 0.3:      # 이용자가 정한 기간은 바꾸지 않고 알리기만 한다
            run.steps.append(Step(f"가린 칸이 {masked:.0%}입니다. 요청한 기간을 유지합니다(기간을 넓히면 더 많이 보입니다)."))
        elif (not res.ok or masked > 0.3) and res.args.get("start"):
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
    """'노형동'·'노형' 모두 찾는다. 단 '서귀포시'의 '서귀'처럼 다른 낱말의 앞부분은 아니어야 한다."""
    for a in sorted(areas, key=len, reverse=True):
        if a in q:
            return a
    for a in sorted(areas, key=len, reverse=True):
        if len(a) >= 3 and re.search(re.escape(a[:-1]) + r"(?:(?![가-힣])|(?=에서|에|의|은|는|을|를|쪽|지역))", q):
            return a
    return None


def _period(q: str, ms: list[str]) -> dict:
    """질문 속 기간. 데이터에 없는 기간도 그대로 넘겨 도구가 '자료 없음'으로 분명히 답하게 한다.

    알아듣는 꼴: 2024년 / 2024년 3월 / 24년 3월 / 2024년 1월부터 6월까지 / 2024년 1~3월 /
                2024.01~2024.03 / 202401~202403
    """
    def y4(y):
        return y if len(y) == 4 else f"20{y}"
    yr = r"((?:20)?\d{2})\s*년(?!\s*(?:넘|간|째|동안|이상|이내|전|후|차|만))"
    if m := re.search(rf"{yr}\s*(상|하)반기", q):
        y = y4(m.group(1))
        return {"start": f"{y}01", "end": f"{y}06"} if m.group(2) == "상" else {"start": f"{y}07", "end": f"{y}12"}
    pats = [
        (rf"{yr}\s*(\d{{1,2}})\s*월?\s*(?:부터|~|-|에서|·|,|\s*대비|과|와)\s*(?:{yr}\s*)?(\d{{1,2}})\s*월", (1, 2, 3, 4)),
        (r"(20\d\d)[.\-/](\d{1,2})\s*~\s*(?:(20\d\d)[.\-/])?(\d{1,2})(?!\d)", (1, 2, 3, 4)),
        (r"(20\d\d)(\d\d)\s*~\s*(20\d\d)?(\d\d)(?!\d)", (1, 2, 3, 4)),
    ]
    for pat, (a, b, c, d) in pats:
        if m := re.search(pat, q):
            y1, m1 = y4(m.group(a)), int(m.group(b))
            y2, m2 = y4(m.group(c)) if m.group(c) else y1, int(m.group(d))
            if 1 <= m1 <= 12 and 1 <= m2 <= 12:
                return {"start": f"{y1}{m1:02d}", "end": f"{y2}{m2:02d}"}
    if m := re.search(rf"{yr}\s*(\d{{1,2}})\s*월", q):
        ym = f"{y4(m.group(1))}{int(m.group(2)):02d}"
        return {"start": ym, "end": ym}
    if m := re.search(r"(20\d\d)[.\-/](\d{1,2})(?![\d.\-/])", q):
        ym = f"{m.group(1)}{int(m.group(2)):02d}"
        return {"start": ym, "end": ym}
    if m := re.search(yr, q):
        y = y4(m.group(1))
        inside = [x for x in ms if x.startswith(y)]
        return {"start": inside[0], "end": inside[-1]} if inside else {"start": f"{y}01", "end": f"{y}12"}
    return {}


# 데이터에 없는 동네 이름(오타 등)을 알아보는 꼴. '면'은 '-하면/-이면' 같은 말끝과 겹치므로 뺀다
# (제주의 면 5곳은 데이터에서 바로 찾는다). '활동·변동·이동'처럼 '동'으로 끝나는 일반 낱말도 뺀다.
AREA_LIKE = re.compile(r"(?<![가-힣])[가-힣]{1,3}(?:동|읍)(?![가-힣])")
NOT_AREA = {"행정동", "법정동", "읍면동", "동읍면", "동지역"}
NOT_AREA_END = ("활동", "변동", "이동", "운동", "행동", "자동", "작동", "출동", "공동", "충동", "가동", "파동", "감동")
BUDGET_WORDS = ("예산", "소진", "적립률", "바닥")
SCREEN_WORDS = ("급증", "이상", "부정", "확인이 필요", "확인 필요", "확인필요", "확인해야", "의심", "수상",
                "점검", "튀", "튄", "튈", "급등")
REPORT_WORDS = ("업종", "현황", "보고서", "결제액", "결제 금액", "매출", "이용액")


def plan_basic(con, q: str) -> list[tuple[str, dict, str]]:
    areas = reports.areas(con)
    ms = reports.months(con)
    area = _find_area(q, areas)
    period = _period(q, ms)

    if any(k in q for k in BUDGET_WORDS):
        args = {}
        if m := re.search(r"([-−]?\d+(?:\.\d+)?)\s*%", q):
            args["rate_pct"] = float(m.group(1).replace("−", "-"))
        if m := re.search(r"(\d+(?:\.\d+)?)\s*억", q):
            args["budget_eok"] = float(m.group(1))
        if m := re.search(r"(20\d\d)\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})(?:\s*일|(?![\d억%원만]))", q):
            args["as_of"] = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        return [("budget_calc", args, "질문에 '예산·소진·적립률'이 있어 예산 소진 계산을 실행합니다.")]
    if any(k in q for k in SCREEN_WORDS):
        # 계산은 늘 제주 전체로 한 번 하고(화면과 같은 결과), 질문에 동네가 있으면 답할 때 그 동네만 고른다
        where = ({"area": area} if area else {}) | period
        at = f"'{area}'의 " if area else ""
        return [("compare_with_card", where, f"급증 구역 질문이라 먼저 {at}일반 카드와 비교합니다."),
                ("check_daily", where, f"일반 카드에 없는 업종은 {at}일별로 따로 확인합니다.")]
    hub_words = ("도민", "외국인", "도외", "법인", "이용자 구성", "공개 데이터", "카드 소비")
    if any(k in q for k in hub_words) and public_data.available():
        return plan_hub(q)
    if (not area and (m := AREA_LIKE.search(q)) and m.group(0) not in NOT_AREA
            and not m.group(0).endswith(NOT_AREA_END)):
        area = m.group(0)            # 데이터에 없는 동네 이름도 넘겨서 '찾지 못했습니다'로 분명히 답하게
    where = {"area": area} if area else {}
    at = f"'{area}' " if area else "제주 전체 "
    if any(k in q for k in ("시장",)):
        return [("make_report", {"kind": "market", **where, **period}, f"전통시장 질문이라 {at}전통시장 현황을 만듭니다.")]
    if any(k in q for k in ("배달", "먹깨비")):
        return [("make_report", {"kind": "delivery", **where, **period}, f"배달앱 질문이라 {at}공공배달앱 현황을 만듭니다.")]
    if any(k in q for k in ("동지역", "읍면", "도농", "읍·면")):
        return [("make_report", {"kind": "urban_rural", **period}, "제주 전체 동·읍·면 비교 현황을 만듭니다.")]
    if area or period or any(k in q for k in REPORT_WORDS):
        why = f"'{area}'이(가) 질문에 있어" if area else "동네 이름이 없어 제주 전체로"
        return [("make_report", {"kind": "area", **where, **period}, f"{why} 업종별 현황을 만듭니다.")]
    return [("data_summary", {}, "어떤 기능인지 분명하지 않아 데이터 요약부터 보여 드립니다.")]


def _find_biz(q: str) -> str | None:
    """업종 이름 찾기: 전체 이름, 또는 2글자 이상 낱말('체인화 편의점'→'편의점', '호텔업'→'호텔')."""
    names = public_data.biz_list()
    if hit := next((b for b in names if b in q), None):
        return hit
    for b in names:
        for tok in re.split(r"[\s·,()]+", b):
            for t in {tok, tok.removesuffix("업")}:
                if len(t) >= 2 and t in q:
                    return b
    return None


def plan_hub(q: str) -> list[tuple[str, dict, str]]:
    """공개 실데이터(제주데이터허브 카드) 질문의 실행 계획."""
    biz = _find_biz(q)
    period = _period(q, public_data.months())
    if "업종" in q and not biz:
        grp = next((g for g in public_data.GROUPS
                    if g in q or g.replace("도외 ", "") in q or g.replace("제주", "") in q), None)
        return [("make_report", {"kind": "hub_biz", "area": grp, **period},
                 "이용자별 업종 소비 질문이라 공개 실데이터(허브 카드)로 업종별 보고서를 만듭니다.")]
    return [("make_report", {"kind": "hub_users", "area": biz, **period},
             "도민·도외 내국인·외국인 질문이라 공개 실데이터(허브 카드)로 이용자 구성 보고서를 만듭니다.")]


# 공개 실데이터만 있을 때 AI가 쓸 수 있는 도구 (탐나는전 도구는 쓸 수 없음)
HUB_SPECS = {"make_report": {
    "title": "③ 현황 집계 (공개 실데이터)",
    "description": ("제주데이터허브 공개 실데이터(업종별 성별 카드 이용 정보, 2018.01~2025.06)로 보고서를 만든다. "
                    "hub_users: 이용자 구성(제주도민·도외 내국인·외국인·법인), area에 업종명을 주면 그 업종만. "
                    "hub_biz: 업종별 소비, area에 이용자 구분을 주면 그 이용자만. 기간은 YYYYMM."),
    "params": {"kind": ("string", "hub_users|hub_biz"),
               "area": ("string", "hub_users: 업종명 / hub_biz: 제주도민·도외 내국인·외국인·법인"),
               "start": ("string", "시작 월 YYYYMM (없으면 최근 12개월)"),
               "end": ("string", "끝 월 YYYYMM")}}}


def _screen_lines(run: AgentRun) -> list[str]:
    """확인 필요 구역 문장. 구역 이름은 화면(로컬) 결과에서만 가져온다 — 외부 AI에는 보내지 않는다."""
    out = []
    for name, kind, label in (("compare_with_card", "일반 카드와 비교", "일반 카드와 비교"),
                              ("check_daily", "일별 이상", "일별 이상 확인")):
        res = run.results.get(name)
        if res is None or res.local is None:
            continue
        sres = res.local
        c = sres.candidates[sres.candidates["구분"] == kind]
        area, period = run.screen_area, run.screen_period
        if area or period:
            s, e = period or ("190001", "299912")
            c = screening.pick(c, area or screening.ALL_REGION, s, e)
            label = " · ".join([x for x in (area, period and f"{s}~{e}") if x] + [label])
        if sres.skipped:
            out += [f"{label}: 판단 불가 — {m}" for m in sres.skipped]
        elif c.empty:
            out.append(f"{label}: 확인이 필요한 구역이 없습니다.")
        else:
            names = ", ".join(f"{x.읍면동} {x.업종}({x.기간[:7]})" for x in c.head(4).itertuples())
            out.append(f"{label}: 확인이 필요한 구역 {len(c)}곳 — {names}")
    return out


def _template_answer(run: AgentRun) -> list[str]:
    out: list[str] = []
    r = run.results
    out += [res.summary for res in r.values() if not res.ok and res.summary]     # 실패 이유를 먼저
    if "make_report" in r and r["make_report"].local is not None:
        rep = r["make_report"].local
        tag = "[공개 실데이터] " if rep.kind in reports.HUB_KINDS else ""
        out += [tag + b for b in rep.bullets]
    out += _screen_lines(run)
    if "budget_calc" in r and r["budget_calc"].local is not None:
        out += budget.summary_lines(r["budget_calc"].local[0])
    if "data_summary" in r and r["data_summary"].ok:
        v = r["data_summary"].ai_view
        tops = ", ".join(f"{t['순위']}위 {t['읍면동']}({t['비중%']}%)" for t in v["결제액 상위 읍면동(순위·비중%)"][:3])
        out += [f"탐나는전 {v['탐나는전 개월 수']}개월({v['탐나는전 기간']}), 카드 데이터 {v['카드 데이터 개월 수']}개월이 있습니다.",
                f"결제액 상위: {tops}",
                "예: '노형동 업종별 현황', '확인이 필요한 구역 찾아줘', '적립률 7%면 예산 언제 바닥나?'"]
    if "query_data" in r:
        out.append(r["query_data"].summary)
    return out or ["결과가 없습니다."]


HUB_CANNOT = ("공개 실데이터 화면에서는 예산 소진·확인 필요 구역·읍면동별 현황을 볼 수 없습니다. "
              "탐나는전 파일을 올리거나 시험용 데이터로 시작해 주세요. "
              "이 화면에서는 이용자 구성(도민·도외 내국인·외국인·법인)과 업종별 카드 소비를 물어볼 수 있습니다.")


def hub_unsupported(q: str) -> bool:
    if any(k in q for k in BUDGET_WORDS + SCREEN_WORDS):
        return True
    biz = any(b in q for b in public_data.biz_list())
    return not biz and bool(re.search(r"[가-힣]{1,4}(?:동|읍|면)(?![가-힣])", q))


def run_basic(con, q: str, ctx: dict, note: str = "", hub: bool = False) -> AgentRun:
    run = AgentRun(q, "기본 모드", note=note)
    if hub and hub_unsupported(q):
        run.answer = [HUB_CANNOT]
        run.steps.append(Step("공개 실데이터로는 답할 수 없는 질문이라 도구를 실행하지 않았습니다."))
        return run
    for name, args, thought in (plan_hub(q) if hub else plan_basic(con, q)):
        _execute(con, run, name, args, thought, ctx)
    run.answer = _template_answer(run)
    return run


# ---------------------------------------------------------------------------
# AI 모드
def _context_hub() -> str:
    ms = public_data.months()
    return (f"[데이터] 제주데이터허브 공개 실데이터(카드) 월: {ms[0]}~{ms[-1]} / 이용자 구분: {', '.join(public_data.GROUPS)}"
            f" / 업종 예: {', '.join(sorted(public_data.biz_list())[:15])}\n"
            "[메모] 탐나는전 데이터는 올리지 않았습니다. 숫자는 도구 결과에서만 인용하세요.")


def _context(con) -> str:
    ms = reports.months(con)
    areas = tools.safe_areas(con)[:20]
    return (f"[데이터] 탐나는전 월: {ms[0]}~{ms[-1]} / 읍면동 예(가나다순): {', '.join(areas)}\n"
            "[메모] 숫자는 도구 결과에서만 인용하세요.")


def run_ai(con, q: str, ctx: dict, log_path: Path | None = None, hub: bool = False) -> AgentRun:
    g = llm.Gemini(log_path)
    t = g.types
    run = AgentRun(q, "AI 모드")
    specs = HUB_SPECS if hub else tools.SPECS
    decls = g.declarations(specs)
    context = _context_hub() if hub else _context(con)
    contents = [t.Content(role="user", parts=[t.Part.from_text(text=f"{context}\n\n[질문] {q}")])]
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
            if hub and args.get("kind") not in reports.HUB_KINDS:     # 공개 실데이터 화면에서는 허브 보고서만
                args["kind"] = "hub_biz" if args.get("area") in public_data.GROUPS else "hub_users"
            elif fc.name == "make_report" and not args.get("kind"):
                args["kind"] = "area"
            name = fc.name if fc.name in specs else "_not_allowed"
            res = _execute(con, run, name, args,
                           f"AI가 '{specs.get(fc.name, {}).get('title', fc.name)}'을(를) 골랐습니다.", ctx)
            runs += 1
            safe = tools.ai_safe(res.ai_view)
            views.append(safe)
            parts.append(t.Part.from_function_response(name=fc.name, response={"ok": res.ok, "result": safe}))
        contents.append(t.Content(role="user", parts=parts))

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # 성공한 도구의 조건(기간·기준일·예산·적립률)만 근거로 더한다. 질문 속 숫자·SQL·실패한 호출의 값은 근거가 아니다.
    keep = {"start", "end", "as_of", "budget_eok", "rate_pct"}
    given = [{"조건": {k: (f"{v}억" if k == "budget_eok" else v) for k, v in res.args.items() if k in keep}}
             for res in run.results.values() if res.ok]
    bad = verifier.check(text, views + given) if views else verifier.numbers(text)
    if not lines:
        run.answer = _template_answer(run)
        run.steps.append(Step("AI 답변이 비어 있어 양식 문장으로 답합니다."))
    elif bad:
        run.answer = _template_answer(run)
        run.steps.append(Step(f"AI 답변의 숫자 {bad[:5]}가 도구 결과에 없어, 양식 문장으로 바꿨습니다(숫자 대조)."))
    else:
        failed = [res.summary for res in run.results.values() if not res.ok and res.summary]
        mr = run.results.get("make_report")
        if not hub and mr is not None and mr.ok and mr.args.get("kind") in reports.HUB_KINDS:
            lines = [f"[공개 실데이터] {ln}" for ln in lines]       # 올린 탐나는전 자료와 헷갈리지 않게
        local = [f"🔒 {ln} (구역 이름은 외부 AI에 보내지 않고 이 화면에서만 보여 줍니다)" if i == 0 else f"🔒 {ln}"
                 for i, ln in enumerate(_screen_lines(run))]
        run.answer = [f"⚠️ {f}" for f in failed] + lines + local     # 도구가 실패했으면 그 이유를 먼저 보여 준다
        run.steps.append(Step("답변 속 숫자를 도구 결과와 대조했습니다: 모두 일치."))
    return run


def ask(con, q: str, *, db_path=None, log_path: Path | None = None, use_ai: bool = True,
        hub: bool = False) -> AgentRun:
    """질문 하나를 처리한다. AI 모드가 안 되면 기본 모드로 자동 전환.
    hub=True: 업로드 없이 공개 실데이터만 있을 때(con 없음) — 허브 보고서 도구만 쓴다."""
    q = (q or "").strip()
    ctx = {"db_path": db_path, "cache": {}}    # cache: 한 질문 안에서 같은 계산을 다시 하지 않게
    if hub and hub_unsupported(q):                 # 공개 데이터로 답할 수 없는 질문은 AI를 부르지 않는다
        return run_basic(con, q, ctx, hub=True)
    if use_ai and llm.available():
        try:
            return run_ai(con, q, ctx, log_path, hub=hub)
        except llm.LLMUnavailable as e:
            return run_basic(con, q, ctx, note=f"{e} → 기본 모드로 전환했습니다.", hub=hub)
    reason = "AI 키가 없어 기본 모드로 실행했습니다." if use_ai else ""
    return run_basic(con, q, ctx, note=reason, hub=hub)
