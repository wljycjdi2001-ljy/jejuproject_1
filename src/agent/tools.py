"""에이전트 도구 6종.

모든 도구는 ToolResult를 돌려준다.
  local  : 화면에 그릴 결과 객체(센터 안에서만 쓰임)
  ai_view: 외부 AI(Gemini)로 보내도 되는 요약 — 비율·증감률·순위·날짜·개수와 이름만.
           합계·평균 같은 단순집계와 원본 행은 넣지 않는다(반출 정책 + 대회 공식 안내).
  summary: 실행 과정 보기에 남길 한 줄
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from .. import budget, public_data, reports, screening
from ..export_guard import THRESHOLD, is_masked, suppress
from .sql_guard import QueryRejected, QueryTimeout, SqlGuard


@dataclass
class ToolResult:
    name: str
    args: dict
    ok: bool
    summary: str
    ai_view: dict = field(default_factory=dict)
    local: Any = None


# 도구 설명 (AI 모드의 함수 선언과 화면 표시에 같이 쓴다)
SPECS = {
    "data_summary": {
        "title": "① 데이터 요약",
        "description": "올린 데이터의 기간, 개월 수, 결제액 상위 읍면동 순위, 일반 카드와 비교 가능한 업종 비중을 알려 준다.",
        "params": {},
    },
    "query_data": {
        "title": "② 데이터 조회",
        "description": ("다른 도구로 답할 수 없을 때만, 허용된 표를 읽기 전용 SQL(SELECT 한 문장)로 조회한다. "
                        "결과는 이용자 화면에만 표시되고 AI에는 결과 유무와 컬럼 이름만 돌아온다. "
                        "표: vw_lc_daily(d, ym, zip_code, card_nm, biz_nm, emd, mrkt_nm, amount, cnt), "
                        "vw_bc_monthly_area(ym, city, bjd, biz_cd, biz_nm, amount, cnt, tourist_share)."),
        "params": {"sql": ("string", "SELECT 문 한 개")},
    },
    "make_report": {
        "title": "③ 현황 집계",
        "description": ("현황 보고서를 만든다. 탐나는전: area(업종별), market(전통시장), "
                        "urban_rural(동·읍·면), delivery(공공배달앱 먹깨비). 탐나는전 보고서는 area에 읍면동을 주면 그 지역만, 없으면 제주 전체. "
                        "제주데이터허브 공개 실데이터(일반 카드, 2018.01~2025.06): hub_users(이용자 구성: 제주도민·도외 내국인·외국인·법인, "
                        "area에 업종명을 주면 그 업종만), hub_biz(업종별 소비, area에 이용자 구분을 주면 그 이용자만). 기간은 YYYYMM."),
        "params": {"kind": ("string", "area|market|urban_rural|delivery|hub_users|hub_biz"),
                   "area": ("string", "탐나는전: 읍면동 이름(없으면 제주 전체) / hub_users: 업종명 / hub_biz: 제주도민·도외 내국인·외국인·법인"),
                   "start": ("string", "시작 월 YYYYMM (없으면 최근 12개월)"),
                   "end": ("string", "끝 월 YYYYMM")},
    },
    "compare_with_card": {
        "title": "④ 일반 카드와 비교",
        "description": "탐나는전만 유독 늘어난 구역(월·읍면동·업종)을 찾는다. 관광객 소비로 설명되는 곳은 따로 분류한다.",
        "params": {},
    },
    "check_daily": {
        "title": "⑤ 일별 이상 확인",
        "description": "일반 카드에 없는 업종(귀금속점 등)에서 하루 결제액·건당 단가가 평소와 다른 날이 3일 이상인 곳을 찾는다.",
        "params": {},
    },
    "budget_calc": {
        "title": "⑥ 예산 소진 계산",
        "description": ("적립 예산 소진 예상일(빠름·보통·느림)과 적립률별 비교를 계산한다. "
                        "budget_eok: 총 예산(억 원), rate_pct: 적립률(%), as_of: 기준일 YYYY-MM-DD."),
        "params": {"budget_eok": ("number", "총 적립 예산(억 원), 기본 154"),
                   "rate_pct": ("number", "적립률(%), 기본 10"),
                   "as_of": ("string", "기준일 YYYY-MM-DD (없으면 자동)")},
    },
}


# ---------------------------------------------------------------------------
def safe_areas(con) -> list[str]:
    """외부 AI에 이름을 보내도 되는 읍면동: 건수 10 이상, 결제액 순서가 드러나지 않게 가나다순."""
    return [r[0] for r in con.execute(
        f"SELECT emd FROM vw_lc_daily GROUP BY emd HAVING SUM(cnt) >= {THRESHOLD} ORDER BY emd").fetchall()]


def data_summary(con, **_) -> ToolResult:
    dq = dict(con.execute("SELECT metric, value FROM vw_data_quality").fetchall())
    # 건수 10 미만인 읍면동은 순위·비중을 내보내지 않는다(외부 AI로 가는 결과도 반출 기준을 따른다)
    top = con.execute(f"""SELECT emd, SUM(amount) a, SUM(cnt) c FROM vw_lc_daily GROUP BY emd
                          HAVING SUM(cnt) >= {THRESHOLD} ORDER BY a DESC LIMIT 5""").df()
    tot = con.execute("SELECT SUM(amount) FROM vw_lc_daily").fetchone()[0] or 1
    top["share"] = (top["a"] / tot * 100).round(1)
    bc_months = con.execute("SELECT count(DISTINCT ym) FROM vw_bc_monthly_area").fetchone()[0]
    view = {
        "탐나는전 기간": f"{dq.get('lc_date_min')} ~ {dq.get('lc_date_max')}",
        "탐나는전 개월 수": int(float(dq.get("lc_months") or 0)),
        "카드 데이터 개월 수": int(bc_months),
        "결제액 상위 읍면동(순위·비중%)": [{"순위": i + 1, "읍면동": r.emd, "비중%": float(r.share)}
                                  for i, r in enumerate(top.itertuples())],
        "일반 카드와 비교 가능한 업종 비중%": round((1 - float(dq.get("biz_noncomparable_share") or 0)) * 100, 1),
    }
    return ToolResult("data_summary", {}, True,
                      f"탐나는전 {view['탐나는전 개월 수']}개월, 카드 {bc_months}개월, 1위 {top['emd'].iloc[0] if len(top) else '-'}",
                      view, view)


def query_data(con, sql: str = "", **_) -> ToolResult:
    guard = SqlGuard(con=con)
    try:
        qr = guard.run(sql)
    except (QueryRejected, QueryTimeout) as e:
        return ToolResult("query_data", {"sql": sql}, False, f"조회 거부: {e}", {"오류": "허용되지 않는 조회"})
    except Exception as e:  # noqa: BLE001
        # 오류 원문에는 데이터 값(예: 합계)이 섞일 수 있으므로 AI에는 오류 종류만 보낸다. 원문은 화면 기록에만.
        kind = {"ParserException": "SQL 문법 오류", "BinderException": "없는 표·컬럼",
                "ConversionException": "형변환 오류", "CatalogException": "없는 표·컬럼"}.get(type(e).__name__, "실행 오류")
        return ToolResult("query_data", {"sql": sql}, False, f"조회 오류({kind}): {str(e)[:120]}", {"오류": kind})
    df = qr.df
    cnt_cols = [c for c in df.columns if c.lower() in ("cnt", "use_cnt", "건수")]
    shown = suppress(df, cnt_cols)[0] if cnt_cols else df
    return ToolResult("query_data", {"sql": sql}, True, f"{len(df)}행 조회 (화면에만 표시)",
                      {"결과": "있음" if len(df) else "없음", "컬럼": list(df.columns)}, shown)


def make_report(con, kind: str | None = None, area: str | None = None, start: str | None = None,
                end: str | None = None, **_) -> ToolResult:
    area = area.strip() if isinstance(area, str) else None
    if kind not in reports.REPORTS or (kind in reports.HUB_KINDS and not public_data.available()):
        msg = f"보고서 종류 '{kind}'을(를) 만들 수 없습니다."
        return ToolResult("make_report", {"kind": kind}, False, msg, {"오류": "알 수 없는 보고서 종류"})
    ms = reports.months(con, kind)
    if kind in reports.HUB_KINDS and area and area not in reports.areas(con, kind):
        label = reports.TARGET_LABEL[kind]          # 모르는 이름을 '전체'로 몰래 바꾸지 않는다
        return ToolResult("make_report", {"kind": kind, "area": area}, False,
                          f"{label} '{area}'을(를) 공개 데이터에서 찾지 못했습니다.",
                          {"오류": f"{label} 이름을 찾지 못함", "가능한 예": sorted(reports.areas(con, kind))[:15]})
    if kind not in reports.HUB_KINDS and area and area != reports.ALL and area not in reports.areas(con):
        return ToolResult("make_report", {"kind": kind, "area": area}, False,
                          f"읍면동 '{area}'을(를) 데이터에서 찾지 못했습니다.",
                          {"오류": "읍면동 이름을 찾지 못함", "가능한 예": safe_areas(con)[:10]})
    asked = [p for p in (start, end) if p]
    if any(p not in ms for p in asked):          # 요청한 기간에 자료가 없으면 다른 기간으로 바꾸지 않는다
        msg = f"요청한 기간({'~'.join(asked)})의 자료가 없습니다. 가능한 기간: {ms[0]}~{ms[-1]}"
        return ToolResult("make_report", {"kind": kind, "area": area, "start": start, "end": end}, False, msg,
                          {"오류": "요청한 기간의 자료 없음", "가능한 기간": f"{ms[0]}~{ms[-1]}"})
    end = end or (ms[-1] if not start else ms[min(len(ms) - 1, ms.index(start) + 11)])
    start = start or ms[max(0, ms.index(end) - 11)]
    start, end = min(start, end), max(start, end)
    r = reports.build_report(con, kind, start, end, area)
    masked_share = float(is_masked(r.simple["건수"]).mean()) if len(r.simple) else 0.0
    view = {"보고서": r.title, "기간": f"{start}~{end}", "요약": r.bullets,
            "기간 전체 비중%": (r.period_share[~is_masked(r.period_share["비중(%)"])]
                           .head(8).to_dict("records") if r.period_share is not None else []),
            "가린 칸 비율": round(masked_share, 2)}
    return ToolResult("make_report", {"kind": kind, "area": area, "start": start, "end": end}, not r.all_masked,
                      f"{r.title} {start}~{end}, 가린 칸 {masked_share:.0%}", view, r)


def _screen(con, cfg=None, cache: dict | None = None) -> screening.ScreeningResult:
    """급증 구역 계산은 ④·⑤를 한 번에 한다. 한 질문 안에서 두 도구가 불려도 같은 기준이면 한 번만 계산."""
    if cache is None:
        return screening.run(con, cfg)
    key = ("screen", repr(cfg))
    if key not in cache:
        cache[key] = screening.run(con, cfg)
    return cache[key]


def _screen_view(res: screening.ScreeningResult, kind: str) -> dict:
    """AI에는 후보 수와 읍면동·업종·달만. 고른 이유(우편번호 단위 배수·결제 채널)는 센터 안 화면 전용."""
    c = res.candidates[res.candidates["구분"] == kind]
    cfg = screening.load_config()
    rule = (f"일반 카드에 없는 업종에서 평소와 다른 날이 {screening.MIN_DAYS}일 이상" if kind == "일별 이상" else
            f"탐나는전이 평소의 {cfg['compare_with_card'].get('min_lc_ratio', 1.5)}배 이상이고 일반 카드보다 유독 늘어남")
    return {"고른 기준": rule, "후보 수": len(c),
            "후보": [{"읍면동": r.읍면동, "업종": r.업종, "달": r.기간[:7]} for r in c.head(10).itertuples()],
            "판단 불가": res.skipped,
            "관광 수요로 설명된 구역 수": len(res.explained)}


def compare_with_card(con, cfg=None, cache=None, **_) -> ToolResult:
    res = _screen(con, cfg, cache)
    view = _screen_view(res, "일반 카드와 비교")
    return ToolResult("compare_with_card", {}, True, f"후보 {view['후보 수']}곳", view, res)


def check_daily(con, cfg=None, cache=None, **_) -> ToolResult:
    res = _screen(con, cfg, cache)
    view = _screen_view(res, "일별 이상")
    return ToolResult("check_daily", {}, True, f"후보 {view['후보 수']}곳", view, res)


def budget_calc(con, budget_eok: float = budget.DEFAULT_BUDGET_EOK, rate_pct: float = budget.DEFAULT_RATE_PCT,
                as_of: str | None = None, **_) -> ToolResult:
    days = budget.daily_totals(con)
    d_min, d_max = days.index[0].date(), days.index[-1].date()
    try:
        a = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        a = None
    if as_of and (a is None or not (d_min <= a <= d_max)):   # 요청한 기준일을 몰래 바꾸지 않는다
        msg = f"기준일 {as_of}은(는) 데이터 기간 밖입니다. 가능한 기간: {d_min}~{d_max}"
        return ToolResult("budget_calc", {"as_of": as_of}, False, msg,
                          {"오류": "기준일이 데이터 기간 밖", "가능한 기간": f"{d_min}~{d_max}"})
    a = a or budget.default_as_of(d_min, d_max)
    try:
        budget_eok, rate_pct = float(budget_eok), float(rate_pct)
        rate = rate_pct / 100
        rb = budget.calculate(con, budget_eok * 1e8, rate, a, date(a.year, 1, 1), series=days)
    except (TypeError, ValueError) as e:
        msg = str(e) if isinstance(e, ValueError) and "float" not in str(e) else "예산·적립률은 숫자여야 합니다."
        return ToolResult("budget_calc", {"budget_eok": budget_eok, "rate_pct": rate_pct, "as_of": str(a)},
                          False, msg, {"오류": msg})
    cmp_df = budget.compare_rates(con, budget_eok * 1e8, sorted({rate, *budget.DEFAULT_RATES}), a, date(a.year, 1, 1))
    view = {"기준일": str(a), "적립률%": rate_pct,
            "소진 예상일": {k: (v.isoformat() if v else None) for k, v in rb.dates.items()},
            "작년 대비 결제 증감 배수": round(rb.growth["보통"], 3),
            "실제 소진일(데이터)": rb.actual_date.isoformat() if rb.actual_date else None,
            "기준일 전에 이미 소진된 날": rb.already.isoformat() if rb.already else None,
            "적립률별 소진 예상일": cmp_df[["적립률", "소진 예상일", "남은 일수"]].to_dict("records")}
    return ToolResult("budget_calc", {"budget_eok": budget_eok, "rate_pct": rate_pct, "as_of": str(a)}, True,
                      f"{a} 기준 소진 예상 {budget.fmt_date(rb.dates.get('보통'))}", view, (rb, cmp_df))


FUNCS = {"data_summary": data_summary, "query_data": query_data, "make_report": make_report,
         "compare_with_card": compare_with_card, "check_daily": check_daily, "budget_calc": budget_calc}


def run_tool(con, name: str, args: dict | None = None, **ctx) -> ToolResult:
    """도구 실행. 어떤 오류가 나도 화면이 멈추지 않도록 '실패한 결과'로 돌려준다."""
    if name not in FUNCS:
        return ToolResult(name, args or {}, False, "이 화면에서는 쓸 수 없는 기능입니다.", {"오류": "쓸 수 없는 도구"})
    clean = {k: v for k, v in (args or {}).items() if k in SPECS[name]["params"] and v not in (None, "")}
    try:
        return FUNCS[name](con, **clean, **ctx)
    except Exception as e:  # noqa: BLE001 — 오류 원문(데이터 값이 섞일 수 있음)은 AI에 보내지 않는다
        return ToolResult(name, clean, False, f"이 조건으로는 계산하지 못했습니다 ({type(e).__name__})",
                          {"오류": "계산하지 못함"})


def relaxed(cfg: dict) -> dict:
    """확인 대상이 0건일 때 한 단계 낮춘 기준."""
    c = copy.deepcopy(cfg)
    c["compare_with_card"]["robust_z_threshold"] = float(c["compare_with_card"]["robust_z_threshold"]) - 0.5
    c["compare_with_card"]["min_lc_ratio"] = max(1.2, float(c["compare_with_card"].get("min_lc_ratio", 1.5)) - 0.2)
    c["check_daily"]["spike_ratio"] = float(c["check_daily"]["spike_ratio"]) - 1.0
    c["check_daily"]["unit_price_ratio"] = float(c["check_daily"].get("unit_price_ratio", 2.5)) - 0.5
    return c


# 외부 AI로 절대 보내지 않는 항목: 금액·건수(단순집계), 우편번호, 고른 이유(세부 단위 배수·결제 채널)
AI_BLOCKED_KEYS = {"결제액", "건수", "amount", "cnt", "use_amt", "use_cnt", "zip_code", "q_zip", "이유", "근거",
                   "남은 예산", "사용액", "remaining", "used", "budget"}


def ai_safe(view: Any) -> Any:
    """AI로 보내기 전 마지막 관문(모든 도구 공통): 표는 유무만, 막힌 항목은 빼고, 목록은 100개까지."""
    if isinstance(view, pd.DataFrame):
        return {"표": "있음" if len(view) else "없음"}
    if isinstance(view, dict):
        return {k: ai_safe(v) for k, v in view.items() if k not in AI_BLOCKED_KEYS}
    if isinstance(view, list):
        return [ai_safe(v) for v in view[:100]]
    return view
