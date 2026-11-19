"""📝 현황 보고서: 왼쪽 조건을 바꾸면 바로 다시 계산한다(버튼 없음 — 이전 결과가 남아 헷갈리지 않게)."""
from __future__ import annotations

import pandas as pd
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
    """위: 월별 전체 결제액(막대) / 아래: 고른 구분의 비중 추이(선). 작은 구분도 흐름이 보이게 나눠 그린다."""
    m = charts.monthly_split(r, focus)
    tot = m.groupby("ym", as_index=False, sort=False)["결제액"].sum()
    tot["월"] = tot["ym"].map(mlabel)
    fmt = charts.amount_fmt(float(tot["결제액"].max() or 0))
    step = max(1, -(-len(tot) // 12))
    marks = set(charts.value_marks(len(tot), step))     # 값은 달 이름이 있는 막대에만(겹치지 않게)
    tot["값"] = [format(v, fmt) if i in marks else "" for i, v in enumerate(tot["결제액"])]
    title = "월별 결제액 (억 원" + (", 가린 칸 제외" if charts.has_masked(r) else "") + ")"
    fig = px.bar(tot, x="월", y="결제액", title=title, text="값")
    fig.update_traces(marker_color=GREY, textposition="outside", cliponaxis=False, textfont_size=14,
                      hovertemplate="%{x}<br>%{y:,.1f}억 원<extra></extra>")
    fig = month_axis(base(fig, 300, legend=False), list(tot["월"]))
    fig.update_yaxes(range=[0, float(tot["결제액"].max() or 1) * 1.18])
    st.plotly_chart(fig, use_container_width=True, config=PLOT_CFG)
    if not focus:
        return
    sh = charts.focus_share(r, focus)
    if not sh["비중(%)"].notna().any():
        return
    sh["월"] = sh["ym"].map(mlabel)
    fig2 = px.line(sh, x="월", y="비중(%)", markers=True, title=f"{focus} 비중 추이 (%)")   # 가린 달은 선이 끊김
    fig2.update_traces(line_color=MAIN, line_width=3, marker_size=8, hovertemplate="%{x}<br>%{y:.1f}%<extra></extra>")
    fig2 = month_axis(base(fig2, 240, legend=False), list(sh["월"]))
    if r.highlight and r.highlight[1] == focus and mlabel(r.highlight[0]) in list(sh["월"]):
        row = sh[sh["월"] == mlabel(r.highlight[0])].iloc[0]
        if pd.notna(row["비중(%)"]):
            fig2.add_annotation(x=list(sh["월"]).index(row["월"]), y=float(row["비중(%)"]), yshift=18,
                                showarrow=False, text=f"<b>결제액 전월 대비 {r.highlight[2]:+.0f}%</b>",
                                font=dict(color=RED, size=14))
    lo, hi = float(sh["비중(%)"].min()), float(sh["비중(%)"].max())
    pad = max((hi - lo) * 0.4, 0.5)
    fig2.update_yaxes(range=[max(0, lo - pad), hi + pad])
    st.plotly_chart(fig2, use_container_width=True, config=PLOT_CFG)


def share_chart(r, focus):
    ps = r.period_share[~is_masked(r.period_share["비중(%)"])].copy()
    ps["비중(%)"] = ps["비중(%)"].astype(float)
    cmap = {c: (MAIN if c == focus else GREY if c in reports.RESIDUAL else OTHER) for c in ps["구분"]}
    fig = px.bar(ps, x="비중(%)", y="구분", orientation="h", text="비중(%)", color="구분",
                 color_discrete_map=cmap, title=f"{reports.NOUN.get(r.kind, '구분')}별 결제 비중 (기간 전체)")
    fig.update_traces(texttemplate="%{text:.1f}%", textposition="outside", cliponaxis=False)
    fig = base(fig, 360, legend=False)
    fig.update_xaxes(visible=False, range=[0, float(ps["비중(%)"].max()) * 1.25])   # 값 글자가 잘리지 않게 여유
    # 큰 순서로 위에서부터, '기타'류는 맨 아래
    fig.update_yaxes(type="category", categoryorder="array", categoryarray=list(ps["구분"])[::-1], title_text="")
    st.plotly_chart(fig, use_container_width=True, config=PLOT_CFG)


TABLE_VIEWS = ("월별 비중(%)", "전월 대비(%)", "연도별")


def _fmt(v, signed=False):
    if isinstance(v, float):
        return f"{v:+.1f}" if signed else f"{v:.1f}"
    return str(v)


def ratio_table(r, key: str) -> None:
    """업종(구분)을 줄로, 달(또는 해)을 칸으로. 순위는 맨 앞, '기타'는 맨 아래. 색으로 많고 적음을 바로 보이게."""
    view = st.segmented_control("표 보기", TABLE_VIEWS, default=TABLE_VIEWS[0], key=f"{key}_tbl",
                                label_visibility="collapsed") or TABLE_VIEWS[0]
    if view == TABLE_VIEWS[2]:
        num = reports.yearly_table(r)
    else:
        num = reports.wide_table(r, "비중(%)" if view == TABLE_VIEWS[0] else "전월 대비(%)")
    fixed = {"순위", reports.NOUN.get(r.kind, "구분"), "기간 전체"}
    signed_cols = [c for c in num.columns if "대비" in c] if view == TABLE_VIEWS[2] else \
        ([c for c in num.columns if c not in fixed] if view == TABLE_VIEWS[1] else [])
    shade_cols = [c for c in num.columns if c not in fixed and c not in signed_cols]
    shown = num.copy()
    for c in shown.columns:
        shown[c] = [_fmt(v, c in signed_cols) for v in num[c]]

    def paint(row):
        i = row.name
        vals = [num.at[i, c] for c in shade_cols if isinstance(num.at[i, c], float)]
        lo, hi = (min(vals), max(vals)) if vals else (0, 0)
        out = []
        for c in shown.columns:
            v = num.at[i, c]
            if not isinstance(v, float):
                out.append("color:#9CA3AF" if v in ("비공개", "-") and c not in fixed else "")
            elif c in signed_cols:
                a = min(abs(v) / 30, 1) * 0.45 + 0.05
                out.append(f"background-color: rgba({'31,111,139' if v > 0 else '185,28,28'},{a:.2f})")
            elif c in shade_cols and hi > lo:     # 차이가 2%p보다 작으면 옅게만(작은 차이를 크게 보이지 않게)
                out.append(f"background-color: rgba(31,111,139,{0.04 + 0.40 * (v - lo) / max(hi - lo, 2.0):.2f})")
            else:
                out.append("")
        return out
    noun = reports.NOUN.get(r.kind, "구분")
    st.dataframe(shown.style.apply(paint, axis=1), hide_index=True, use_container_width=len(shown.columns) > 6,
                 column_config={"순위": st.column_config.Column(width=60), noun: st.column_config.Column(width=150)},
                 height=min(36 * (len(shown) + 1) + 4, 420))
    tip = {TABLE_VIEWS[0]: "같은 줄에서 진할수록 그 달 비중이 큽니다",
           TABLE_VIEWS[1]: "파랑은 전월보다 늘어남, 빨강은 줄어듦(진할수록 크게)",
           TABLE_VIEWS[2]: ("해마다의 비중과 작년 대비 변화(%p) — 파랑 늘어남, 빨강 줄어듦" if signed_cols else
                            "기간이 한 해 안이라 작년 대비가 없습니다(기간을 두 해로 넓히면 비교)"
                            if len(shade_cols) < 2 else
                            "두 해에 든 달이 달라(계절 차이) 작년 대비는 계산하지 않았습니다")}[view]
    st.caption(f"줄 순서 = 기간 전체 비중 순위(가린 {(n := reports.NOUN.get(r.kind, '구분'))}{reports.josa(n, '과', '와')} '기타'는 순위 없이 아래) · {tip}"
               " · '비공개'는 가린 칸, '-'는 값 없음")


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
                           file_name=f"현황보고서_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.docx", use_container_width=True)
        if files["monthly"]:
            d2.download_button("🖼️ 월별 그래프 (PNG)", files["monthly"], file_name=f"월별결제액_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.png",
                               mime="image/png", use_container_width=True)
        if files["share"]:
            d3.download_button("🖼️ 비중 그래프 (PNG)", files["share"], file_name=f"구분별비중_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.png",
                               mime="image/png", use_container_width=True)
        d4.download_button("📊 비중·증감률 표 (엑셀)", files["xlsx"],
                           file_name=f"비중증감률_{reports.FILE_LABEL.get(r.kind, r.kind)}_{p0}_{p1}.xlsx", use_container_width=True)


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
                st.columns([1, 1.6])[0].selectbox(f"자세히 볼 {reports.NOUN.get(r.kind, '구분')}", opts, key="r_focus")
                focus = st.session_state.r_focus
            monthly_chart(r, focus)
        with g2:
            share_chart(r, focus)
        _downloads(r, focus)
        with st.expander("비중·증감률 표 보기", expanded=True):
            ratio_table(r, "hub")
