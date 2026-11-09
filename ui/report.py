"""📝 현황 보고서: 왼쪽 조건을 바꾸면 바로 다시 계산한다(버튼 없음 — 이전 결과가 남아 헷갈리지 않게)."""
from __future__ import annotations

import plotly.express as px
import streamlit as st

from src import charts, documents, public_data, reports
from src.export_guard import is_masked
from src.style import GREY, MAIN, OTHER, RED

from . import state
from .common import PLOT_CFG, base, md, mlabel, month_axis

def _conditions(hub_only: bool):
    kinds = [k for k in reports.REPORTS if hub_only <= (k in reports.HUB_KINDS)]   # 공개 데이터만이면 허브 보고서만
    if not public_data.available():
        kinds = [k for k in kinds if k not in reports.HUB_KINDS]
    if st.session_state.get("r_kind") not in kinds:
        st.session_state.r_kind = kinds[0]
    with st.container(border=True):
        st.markdown("**조건**")
        kind = st.selectbox("보고서 종류", kinds, format_func=reports.REPORTS.get, key="r_kind")
        con = None if kind in reports.HUB_KINDS else state.con()
        ms = reports.months(con, kind)
        area = None
        if kind in reports.TARGET_LABEL:
            area = st.selectbox(reports.TARGET_LABEL[kind], reports.areas(con, kind), key=f"r_area_{kind}",
                                help="결제액이 많은 순서입니다.")
        pv = st.session_state.get("period_value")
        if not pv or pv[0] not in ms or pv[1] not in ms:
            pv = (ms[max(0, len(ms) - 12)], ms[-1])
        start, end = st.select_slider("기간", options=ms, value=tuple(pv), format_func=mlabel)
        st.session_state.period_value = (start, end)
        if kind in reports.HUB_KINDS:
            st.caption(f"📂 제주데이터허브 공개 실데이터 · [출처]({public_data.URL})")
        st.caption("조건을 바꾸면 오른쪽 결과가 바로 바뀝니다.")
    return con, kind, start, end, area


def focus_options(r) -> list[str]:
    ps = r.period_share
    return [c for c in ps["구분"] if c not in reports.RESIDUAL and not is_masked(ps.loc[ps["구분"] == c, "비중(%)"]).any()]


def monthly_chart(r, focus):
    m = charts.monthly_split(r, focus)
    m["월"] = m["ym"].map(mlabel)
    fig = px.bar(m, x="월", y="결제액", color="구분", color_discrete_map={focus: MAIN, "그 외": GREY},
                 category_orders={"구분": [focus, "그 외"]}, title="월별 결제액 (억 원)")
    fig = month_axis(base(fig, 360), list(m["월"]))
    if r.highlight and r.highlight[1] == focus:
        cats = list(dict.fromkeys(m["월"]))
        hm = mlabel(r.highlight[0])
        y = m[(m["월"] == hm) & (m["구분"] == focus)]["결제액"]
        if hm in cats and len(y):
            # '24.05' 같은 글자는 숫자로 읽혀 축이 망가지므로 몇 번째 막대인지로 지정
            fig.add_annotation(x=cats.index(hm), y=float(y.iloc[0]), showarrow=False, yshift=12,
                               text=f"<b>전월 대비 {r.highlight[2]:+.0f}%</b>", font=dict(color=RED, size=12))
    st.plotly_chart(fig, use_container_width=True, config=PLOT_CFG)


def share_chart(r, focus):
    ps = r.period_share[~is_masked(r.period_share["비중(%)"])].copy()
    ps["비중(%)"] = ps["비중(%)"].astype(float)
    cmap = {c: (MAIN if c == focus else GREY if c in reports.RESIDUAL else OTHER) for c in ps["구분"]}
    fig = px.bar(ps, x="비중(%)", y="구분", orientation="h", text="비중(%)", color="구분",
                 color_discrete_map=cmap, title="구분별 결제 비중 (기간 전체)")
    fig.update_traces(texttemplate="%{text:.1f}%", textposition="outside", cliponaxis=False)
    fig = base(fig, 360, legend=False)
    fig.update_xaxes(visible=False, range=[0, float(ps["비중(%)"].max()) * 1.25])   # 값 글자가 잘리지 않게 여유
    # 큰 순서로 위에서부터, '기타'류는 맨 아래
    fig.update_yaxes(type="category", categoryorder="array", categoryarray=list(ps["구분"])[::-1], title_text="")
    st.plotly_chart(fig, use_container_width=True, config=PLOT_CFG)


def _downloads(r, focus):
    p0, p1 = r.period
    hub = r.kind in reports.HUB_KINDS
    files = state.cached("report_files", (r.kind, r.title, r.period, focus), lambda: {
        "docx": documents.report_docx(r, focus), "monthly": charts.monthly_png(r, focus),
        "share": charts.share_png(r, focus), "xlsx": documents.applied_xlsx(r)})
    with st.container(border=True):
        st.markdown("**③ 결과 받기** — " + ("공개 데이터라 자유롭게 쓸 수 있습니다(출처 표기)" if hub
                                           else "모두 반출 신청 가능한 형태입니다"))
        d1, d2, d3, d4 = st.columns(4)
        d1.download_button("📄 보고서 초안 (Word)", files["docx"], type="primary",
                           file_name=f"현황보고서_{r.kind}_{p0}_{p1}.docx", use_container_width=True)
        if files["monthly"]:
            d2.download_button("🖼️ 월별 그래프 (PNG)", files["monthly"], file_name=f"월별결제액_{r.kind}_{p0}_{p1}.png",
                               mime="image/png", use_container_width=True)
        if files["share"]:
            d3.download_button("🖼️ 비중 그래프 (PNG)", files["share"], file_name=f"구분별비중_{r.kind}_{p0}_{p1}.png",
                               mime="image/png", use_container_width=True)
        d4.download_button("📊 비중·증감률 표 (엑셀)", files["xlsx"],
                           file_name=f"비중증감률_{r.kind}_{p0}_{p1}.xlsx", use_container_width=True)


def render(hub_only: bool = True) -> None:
    """공개 실데이터 화면(업로드 없이). 탐나는전 데이터는 한 장 브리핑(briefing.py)에서 본다."""
    side, main = st.columns([1, 3.2], gap="large")
    with side:
        con, kind, start, end, area = _conditions(hub_only)
    r = reports.build_report(con, kind, start, end, area)
    st.session_state.report = r
    with main:
        st.markdown(md(f"#### {r.title} · {mlabel(r.period[0])} ~ {mlabel(r.period[1])}"))
        if r.all_masked:
            st.error("10 미만 칸이 많아 보여 줄 수 있는 결과가 없습니다. 기간을 늘리거나 더 넓은 지역으로 다시 골라 주세요.")
            return
        with st.container(border=True):
            st.markdown("**핵심 요약**")
            st.markdown(md("\n".join(f"- {line}" for line in r.bullets)))
            for n in r.notes:
                st.caption("🔒 " + n)
        opts = focus_options(r)
        default = charts.focus_of(r)
        if st.session_state.get("r_focus") not in opts:
            st.session_state.r_focus = default if default in opts else (opts[0] if opts else None)
        focus = st.session_state.r_focus
        g1, g2 = st.columns([3, 2])
        with g1:
            if len(opts) > 1:
                st.columns([1, 1.6])[0].selectbox("색으로 강조할 구분", opts, key="r_focus")
                focus = st.session_state.r_focus
            monthly_chart(r, focus)
        with g2:
            share_chart(r, focus)
        _downloads(r, focus)
        with st.expander("비중·증감률 표 보기"):
            st.dataframe(r.applied.rename(columns={"ym": "월"}), hide_index=True, use_container_width=True)
