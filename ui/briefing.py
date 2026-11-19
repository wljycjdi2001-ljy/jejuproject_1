"""한 장 브리핑: 조건 한 줄 → 답 카드 3개 → ① 이용 현황 → ② 확인 필요 구역 → ③ 예산 소진 전망.

조건(지역·기간)은 맨 위에서 한 번만 고르고, ①·②가 함께 바뀐다. ③ 예산은 제주 전체 기준이다.
"""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from src import budget as B, charts, documents, reports

from . import budget, report, screen, state
from .common import md, mlabel

SEC = {"report": "sec-status", "screen": "sec-screen", "budget": "sec-budget"}


def _anchor(name: str) -> None:
    st.markdown(f"<div id='{SEC[name]}' style='position:relative;top:-70px'></div>", unsafe_allow_html=True)


def scroll_to(name: str) -> None:
    """질문 결과가 있는 구역으로 화면을 내린다."""
    # 화면이 다 그려진 뒤에 내려야 하므로 잠시 기다렸다가 이동
    components.html(f"<script>setTimeout(function(){{const e=window.parent.document.getElementById('{SEC[name]}');"
                    "if(e){e.scrollIntoView({behavior:'smooth', block:'start'});}}, 600);</script>", height=0)


def _filters(con):
    ms = reports.months(con)
    regions = [reports.ALL] + reports.areas(con)
    if st.session_state.get("f_region") not in regions:
        st.session_state.f_region = reports.ALL
    pv = st.session_state.get("period_value")
    if not pv or pv[0] not in ms or pv[1] not in ms:
        pv = (ms[max(0, len(ms) - 12)], ms[-1])
    c1, c2 = st.columns([1, 3], vertical_alignment="bottom")
    region = c1.selectbox("지역", regions, key="f_region", help="읍면동은 결제액이 많은 순서입니다.")
    start, end = c2.select_slider("기간", options=ms, value=tuple(pv), format_func=mlabel)
    st.session_state.period_value = (start, end)
    return region, start, end


def _span(start: str, end: str) -> list[str]:
    return [p.strftime("%Y%m") for p in pd.period_range(pd.Period(start, "M"), pd.Period(end, "M"), freq="M")]


def _won(v: float) -> str:
    return f"{v / 1e8:,.1f}억 원" if v >= 1e7 else f"{v / 1e4:,.0f}만 원"


def _total(con, area, start, end):
    """(결제액, 건수, 뺀 달 수). 건수 10 미만인 달은 뺀다 — 다른 달과 빼서 그 달 합계가 드러나지 않게."""
    return con.execute(
        "SELECT SUM(a) FILTER (WHERE c >= 10), SUM(c) FILTER (WHERE c >= 10), count(*) FILTER (WHERE c < 10) "
        "FROM (SELECT ym, SUM(amount) a, SUM(cnt) c FROM vw_lc_daily "
        "WHERE ym BETWEEN ? AND ? AND (? IS NULL OR emd = ?) GROUP BY ym)", [start, end, area, area]).fetchone()


def _money(con, region, start, end):
    """답 카드 ①: 기간 결제액과 작년 같은 기간 대비. 두 기간 중 빠진 달이 있으면 증감률을 내지 않는다."""
    area = None if region == reports.ALL else region
    a, c, small = _total(con, area, start, end)
    if not a or (c or 0) < 10:
        return "10 미만", "건수가 적어 표시하지 않습니다", None
    have = set(reports.months(con))
    cur = _span(start, end)
    prev = _span(f"{int(start[:4]) - 1}{start[4:]}", f"{int(end[:4]) - 1}{end[4:]}")
    miss_cur = [m for m in cur if m not in have]
    miss_prev = [m for m in prev if m not in have]
    if miss_cur:
        more = "…" if len(miss_cur) > 3 else ""
        return _won(a), f"⚠️ 이 기간에 빠진 달 {len(miss_cur)}개 ({', '.join(mlabel(m) for m in miss_cur[:3])}{more})", None
    if not miss_prev:
        p, _, p_small = _total(con, area, prev[0], prev[-1])
        if p and not small and not p_small:
            return _won(a), "작년 같은 기간 대비", (a / p - 1) * 100
    n_days = con.execute("SELECT count(DISTINCT d) FROM vw_lc_daily WHERE ym BETWEEN ? AND ?", [start, end]).fetchone()[0]
    full = sum(pd.Period(m, "M").days_in_month for m in cur)
    sub = f"월평균 {_won(a / max(1, len(cur) - small))}" if n_days >= full * 0.9 else f"자료가 있는 날 {n_days}일분 합계"
    if 0 < len(miss_prev) < len(prev):
        sub += f" · 작년 자료 {len(miss_prev)}개월이 없어 작년 대비는 계산하지 않음"
    if small:
        sub += f" · 건수 10 미만인 달 {small}개는 합계에서 뺌"
    return _won(a), sub, None


def _answer(col, label, value, sub, sec, lock=False, delta=None):
    """답 카드: 무엇의 값인지(라벨) → 큰 값 → 증감(▲파랑/▼빨강) 또는 보조 설명."""
    with col.container(border=True):
        st.markdown(f"<div class='tw-label'>{html.escape(label)}{' · 🔒 센터 안 화면 전용' if lock else ''}</div>",
                    unsafe_allow_html=True)
        st.markdown(f"<div class='tw-big'>{html.escape(str(value))}</div>", unsafe_allow_html=True)
        if delta is not None:
            flat = round(delta, 1) == 0
            color, arrow = ("#6B7280", "") if flat else ("#1F6F8B", "▲ ") if delta > 0 else ("#B91C1C", "▼ ")
            st.markdown(f"<div class='tw-delta' style='color:{color}'>"
                        f"{arrow}{abs(delta):.1f}% <span>{html.escape(sub)}</span></div>",
                        unsafe_allow_html=True)
        else:
            st.caption(sub or " ")
        st.markdown(f"<a href='#{SEC[sec]}' style='font-size:.95rem;text-decoration:none'>자세히 보기 ↓</a>",
                    unsafe_allow_html=True)


def _quality(dq, bc_months):
    def f(key):
        try:
            return float(dq.get(key) or 0)
        except ValueError:
            return 0.0
    checks = []
    if f("lc_excluded_rows"):
        checks.append(f"금액·건수가 0이거나 빈 행 {int(f('lc_excluded_rows')):,}개는 계산에서 뺐습니다.")
    if bc_months and f("region_unmatched_share") > 0.01:
        checks.append(f"지역 연결표에 없는 읍면동 결제액이 {f('region_unmatched_share'):.1%}입니다.")
    if f("biz_unlisted_share") > 0.01:
        checks.append(f"업종 연결표에 없는 업종 결제액이 {f('biz_unlisted_share'):.1%}입니다. 연결표 보완이 필요합니다.")
    if checks:
        with st.expander(f"⚠️ 데이터 점검: 확인할 것 {len(checks)}건"):
            for c in checks:
                st.write("• " + c)


def _view(region):
    kinds = [k for k in reports.LC_KINDS if not (k == "urban_rural" and region != reports.ALL)]
    if st.session_state.get("r_kind") not in kinds:
        st.session_state.r_kind = "area"
    return st.segmented_control("보는 기준", kinds, format_func=reports.VIEW_LABEL.get, key="r_kind",
                                label_visibility="collapsed") or "area"


def _report_section(r, focus, opts):
    if r.all_masked:
        st.error("10 미만 칸이 많아 보여 줄 수 있는 결과가 없습니다. 기간을 늘리거나 지역을 넓혀 주세요.")
        return
    cats = set(r.simple["구분"])
    if cats <= reports.RESIDUAL:          # 예: 전통시장이 없는 동네 → '시장 외 100%'만 남는 경우
        st.info(f"이 조건에는 {reports.VIEW_LABEL.get(r.kind, '')} 구분이 없습니다(모두 '{next(iter(cats))}'). "
                "다른 기준이나 지역을 골라 보세요.")
        return
    with st.container(border=True):
        st.markdown("**핵심 요약**")
        st.markdown(md("\n".join(f"- {line}" for line in r.bullets)))
        for n in r.notes:
            st.caption("🔒 " + n)
    g1, g2 = st.columns([3, 2])
    with g1:
        if len(opts) > 1:
            st.columns([1, 1.6])[0].selectbox(f"자세히 볼 {reports.NOUN.get(r.kind, '구분')}", opts, key="r_focus")
        report.monthly_chart(r, focus)
    with g2:
        report.share_chart(r, focus)
    p0, p1 = r.period
    files = state.cached("report_parts", (r.kind, r.title, r.period, focus), lambda: {
        "monthly": charts.monthly_png(r, focus), "share": charts.share_png(r, focus), "xlsx": documents.applied_xlsx(r)})
    st.caption("그림·표만 따로 받기 (반출 신청 가능한 형태)")
    d1, d2, d3, _ = st.columns([1, 1, 1, 1])
    if files["monthly"]:
        d1.download_button("🖼️ 월별 그래프 (PNG)", files["monthly"], file_name=f"월별결제액_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.png",
                           mime="image/png", use_container_width=True)
    if files["share"]:
        d2.download_button("🖼️ 비중 그래프 (PNG)", files["share"], file_name=f"구분별비중_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.png",
                           mime="image/png", use_container_width=True)
    d3.download_button("📊 비중·증감률 표 (엑셀)", files["xlsx"], file_name=f"비중증감률_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.xlsx",
                       use_container_width=True)
    with st.expander(f"비중·증감률 표 보기 ({reports.NOUN.get(r.kind, '구분')} × 달)", expanded=False):
        report.ratio_table(r, "brief")


def render(dq: dict, bc_months: int) -> None:
    con = state.con()
    region, start, end = _filters(con)
    _quality(dq, bc_months)

    # 계산 (모두 1초 안): 현황 · 급증 구역(제주 전체 1회 계산 후 골라 보기) · 예산(제주 전체)
    kind = st.session_state.get("r_kind") if st.session_state.get("r_kind") in reports.LC_KINDS else "area"
    if kind == "urban_rural" and region != reports.ALL:
        kind = "area"
    r = reports.build_report(con, kind, start, end, None if region == reports.ALL else region)
    st.session_state.report = r
    opts = report.focus_options(r) if not r.all_masked else []
    if st.session_state.get("r_focus") not in opts:
        d = charts.focus_of(r)
        st.session_state.r_focus = d if d in opts else (opts[0] if opts else None)
    focus = st.session_state.r_focus
    sres = screen.result()
    shown = screen.pick(sres.candidates, region, start, end)
    sc = screen.counts(sres, shown, region)
    rb, cmp_df, berr = budget.compute()
    events = B.policy_events()

    # 답 카드 3개 + 종합 보고서
    a1, a2, a3 = st.columns(3)
    val, sub, delta = _money(con, region, start, end)
    _answer(a1, f"① 결제액 · {region} · {mlabel(start)}~{mlabel(end)}", val, sub, "report", delta=delta)
    if sc["n"] is None:
        _answer(a2, "② 확인 필요 구역", "판단 불가", "비교할 데이터가 부족합니다", "screen", lock=True)
    else:
        names = ", ".join(f"{c.읍면동} {c.업종}" for c in shown.head(2).itertuples())
        _answer(a2, "② 확인 필요 구역", f"{sc['n']}곳",
                (names + (" 외" if sc["n"] > 2 else "")) if sc["n"] else "이 조건에서는 없음", "screen", lock=True)
    if berr:
        _answer(a3, "③ 예산 소진 예상일 · 제주 전체", "-", berr, "budget")
    else:
        _answer(a3, f"③ 예산 소진 예상일 · {rb.as_of:%Y.%m.%d} 기준",
                ("이미 소진" if rb.already else B.fmt_date(rb.dates.get("보통"))),
                (f"⚠️ 참고용 — {rb.caution}" if rb.caution else
                 f"남은 예산 {max(rb.remaining, 0) / 1e8:,.1f}억 원 · 적립률 {rb.rate * 100:g}% · 제주 전체"), "budget")
    if not berr:
        delta_txt = f" (작년 같은 기간 대비 {delta:+.1f}%)" if delta is not None else (f" ({sub})" if sub else "")
        headline = [f"① 결제액 ({region}, {mlabel(start)}~{mlabel(end)}): {val}{delta_txt}",
                    "② 확인 필요 구역: " + ("판단 불가(비교할 데이터 부족)" if sc["n"] is None else
                                       f"{sc['n']}곳 — 구역 이름은 센터 안 화면에서만 확인"),
                    f"③ 예산 소진 예상일 ({rb.as_of:%Y.%m.%d} 기준, 적립률 {rb.rate * 100:g}%): "
                    + ("이미 소진" if rb.already else B.fmt_date(rb.dates.get("보통")))
                    + (f" — ⚠️ 참고용({rb.caution})" if rb.caution else "")]
        doc = state.cached("briefing", (r.kind, r.title, r.period, focus, tuple(sc["lines"]), rb.as_of, rb.start,
                                        rb.budget, rb.rate, rb.remaining, tuple(headline)),
                           lambda: documents.briefing_docx(r, focus, sc, rb, cmp_df, events, headline))
        b1, b2 = st.columns([1.3, 3], vertical_alignment="center")
        b1.download_button("📄 종합 보고서 받기 (Word)", doc, type="primary", use_container_width=True,
                           file_name=f"탐나는전_브리핑_{region}_{start}_{end}.docx")
        b2.caption("①이용 현황 + ②확인 필요 구역 **개수** + ③예산 소진 전망을 한 문서로 묶습니다. "
                   "반출 신청 가능한 형태만 넣습니다(구역 이름·세부 흐름은 센터 안 화면 전용).")

    st.divider()
    _anchor("report")
    st.markdown(f"### ① 이용 현황 — {region} · {mlabel(start)} ~ {mlabel(end)}")
    st.caption("결제가 얼마나, 어디서 쓰였나. 아래에서 보는 기준(업종·전통시장·동네·배달앱)을 바꿀 수 있습니다.")
    _view(region)
    _report_section(r, focus, opts)

    st.divider()
    _anchor("screen")
    st.markdown(f"### ② 확인 필요 구역 — {region} · {mlabel(start)} ~ {mlabel(end)}")
    st.caption("평소보다 결제가 크게 늘어난 곳입니다. **부정 여부를 판단한 것이 아니라** 현장 확인 후보입니다.  \n⛔ 세부 구역·결제 채널이 들어 있어 센터 안 화면에서만 볼 수 있습니다. 종합 보고서에는 개수만 들어갑니다.")
    screen.section(sres, shown, region)

    st.divider()
    _anchor("budget")
    st.markdown("### ③ 예산 소진 전망 — 제주 전체")
    st.caption("이대로 가면 적립 예산이 언제 바닥나는지 계산합니다. 적립 예산은 제주 전체 하나이므로 위의 지역·기간과 상관없이 계산합니다.")
    budget.section(rb, cmp_df, berr, events)
