"""③ 예산 소진 전망 (제주 전체): 조건은 접어 두고 기본값으로 바로 계산한다."""
from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src import budget, charts
from src.style import MAIN, RED, SCENARIO

from . import state
from .common import PLOT_CFG, base, card, date_axis, md

CAVEAT = ("⚠️ 넣지 않은 것: 1인 월 한도, 적립 대상 가맹점 조건, 적립률 변경에 따른 결제 감소. "
          "실제 적립액은 이 계산보다 적을 수 있어 실제 소진은 더 늦어질 수 있습니다. "
          "데이터 수록 기간 밖의 해(예: 2026년)는 새 데이터가 들어와야 계산할 수 있습니다.")


def _defaults(d_min: date, d_max: date) -> None:
    ss = st.session_state
    ss.setdefault("b_total", budget.DEFAULT_BUDGET_EOK)
    ss.setdefault("b_rate", budget.DEFAULT_RATE_PCT)
    if "b_asof" not in ss or not (d_min <= ss.b_asof <= d_max):
        ss.b_asof = budget.default_as_of(d_min, d_max)
    if "b_start" not in ss or ss.b_start > ss.b_asof:      # 시작일은 기준일을 따라간다
        ss.b_start = date(ss.b_asof.year, 1, 1)


def compute():
    """(결과, 적립률 비교표, 오류 문장). 조건은 세션 값(입력 칸과 같은 키)을 쓴다."""
    days = budget.daily_totals(state.con())
    d_min, d_max = days.index[0].date(), days.index[-1].date()
    _defaults(d_min, d_max)
    ss = st.session_state
    if ss.get("b_manual") and float(ss.get("b_remain", 0)) > float(ss.b_total):
        ss.b_remain = float(ss.b_total)          # 남은 예산은 총 예산을 넘을 수 없다
    rem = float(ss.get("b_remain", 10.0)) * 1e8 if ss.get("b_manual") else None
    try:
        rb = budget.calculate(state.con(), ss.b_total * 1e8, ss.b_rate / 100, ss.b_asof, ss.b_start, rem, series=days)
        cmp_df = budget.compare_rates(state.con(), ss.b_total * 1e8, sorted({ss.b_rate / 100, *budget.DEFAULT_RATES}),
                                      ss.b_asof, ss.b_start, rem)
    except ValueError as err:
        return None, None, str(err)
    ss.budget = (rb, cmp_df)
    return rb, cmp_df, None


def _inputs() -> None:
    ss = st.session_state
    # 칸 제목은 고정한다. 제목에 지금 값을 넣으면 값이 바뀔 때마다 Streamlit이 다른 칸으로 보고
    # 닫힌 채 새로 그려서, 조건을 하나 바꿀 때마다 칸을 다시 열어야 했다(2차 블라인드 테스트).
    st.caption(f"지금 조건: 예산 {ss.b_total:g}억 원 · 적립률 {ss.b_rate:g}% · 기준일 {ss.b_asof:%Y.%m.%d}")
    # key를 주면 위쪽 화면이 바뀌어도(예: 오류로 보고서 버튼이 빠짐) 같은 칸으로 알아보고 열린 상태를 지킨다
    with st.expander("계산 조건 바꾸기", key="b_panel"):
        c1, c2, c3, c4 = st.columns(4)
        c1.number_input("총 적립 예산 (억 원)", min_value=0.0, step=1.0, key="b_total", help="2024년 보도 기준 연간 154억 원")
        c2.number_input("적립률 (%)", min_value=0.0, step=1.0, key="b_rate",
                        help="0%보다 크고 100% 이하. 범위를 벗어나면 아래에 이유를 알려 줍니다")
        days = budget.daily_totals(state.con())
        c3.date_input("기준일", min_value=days.index[0].date(), max_value=days.index[-1].date(), key="b_asof",
                      help="이 날까지의 데이터만 써서 계산합니다")
        c4.date_input("적립 시작일", key="b_start", max_value=ss.b_asof,
                      help="이 날부터 기준일까지 쓴 예산을 데이터에서 계산합니다")
        m1, m2, _ = st.columns([1, 1, 2])
        manual = m1.checkbox("남은 예산을 직접 입력", key="b_manual")
        if manual:
            ss.setdefault("b_remain", 10.0)
            ss.b_remain = min(float(ss.b_remain), float(ss.b_total))
            m2.number_input("기준일의 남은 예산 (억 원)", min_value=0.0, max_value=float(ss.b_total), step=1.0,
                            key="b_remain")


def _chart(rb, events):
    fig = go.Figure()
    band = charts.budget_band(rb)
    if band is not None:
        fig.add_trace(go.Scatter(x=band.index, y=band["느림"], mode="lines", line=dict(width=0),
                                 showlegend=False, hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=band.index, y=band["빠름"], mode="lines", line=dict(width=0), fill="tonexty",
                                 fillcolor="rgba(31,111,139,0.15)", name="예상 범위(빠름~느림)", hoverinfo="skip"))
    for name, dash, label in (("보통", "solid", "예상(보통)"), ("실제(데이터)", "dot", "실제(데이터)")):
        g = rb.curve[rb.curve["구분"] == name]
        if len(g):
            fig.add_trace(go.Scatter(x=g["d"], y=g["남은 예산(억 원)"], mode="lines", name=label,
                                     line=dict(color=SCENARIO[name], width=2.5, dash=dash)))
    # 글자는 선 아래 빈 곳(왼쪽 아래)에 두고 가는 선으로 점과 잇는다(내려받는 그림과 같은 배치)
    marks = [(rb.dates.get("보통"), "소진 예상", MAIN, -200, 60, 16, 18),
             (rb.actual_date, "실제 소진", SCENARIO["실제(데이터)"], -200, 22, 11, 14)]
    for d, label, color, ax, ay, size, fsize in marks:
        if d and not rb.already:
            fig.add_trace(go.Scatter(x=[pd.Timestamp(d)], y=[0], mode="markers", showlegend=False,
                                     marker=dict(color=color, size=size), hoverinfo="skip"))
            fig.add_annotation(x=pd.Timestamp(d), y=0, text=f"<b>{label} {d:%Y.%m.%d}</b>", showarrow=True,
                               arrowcolor=color, arrowwidth=1.5, arrowhead=0, xanchor="right", ax=ax, ay=-ay,
                               font=dict(color=color, size=fsize), bgcolor="rgba(255,255,255,0.9)")
    lo, hi = rb.curve["d"].min(), rb.curve["d"].max()
    for ev in events.itertuples():
        if lo <= ev.date <= hi and "중단" in ev.event:
            fig.add_vline(x=ev.date, line=dict(color=RED, dash="dashdot", width=1))
            fig.add_annotation(x=ev.date, y=1, yref="paper", showarrow=False, xanchor="left",
                               text=f" 보도된 적립 중단 {ev.date:%m.%d}", font=dict(color=RED, size=14))
    fig.add_hline(y=0, line_color="#9CA3AF", line_width=1)
    fig.update_layout(title="적립 예산 남은 금액 (억 원)")
    fig = date_axis(base(fig, 380))
    fig.update_layout(legend=dict(orientation="h", y=-0.12, yanchor="top", x=0, xanchor="left"))   # 제목과 겹치지 않게 아래로
    st.plotly_chart(fig, use_container_width=True, config=PLOT_CFG)


def section(rb, cmp_df, err, events) -> None:
    _inputs()
    if err:
        st.error(err)
        return
    k1, k2, k3 = st.columns(3)
    over = f" (예산보다 {(rb.used - rb.budget) / 1e8:,.1f}억 원 더 씀)" if rb.used > rb.budget else ""
    card(k1, f"{rb.as_of:%Y.%m.%d} 기준 남은 예산", f"{max(rb.remaining, 0) / 1e8:,.1f}억 원",
         f"총 {budget.fmt_eok(rb.budget)}억 원 중 {rb.used / 1e8:,.1f}억 원 사용{over}")
    card(k2, "이미 소진된 날" if rb.already else "소진 예상일" + (" (참고용)" if rb.caution else ""),
         budget.fmt_date(rb.dates.get("보통")), budget.range_text(rb))
    if rb.actual_date:
        diff = (rb.dates["보통"] - rb.actual_date).days if rb.dates.get("보통") else None
        tag = "시연 — 시험용 데이터" if st.session_state.get("demo") else "검증"
        card(k3, "데이터로 본 실제 소진일", budget.fmt_date(rb.actual_date),
             f"예측과 {diff:+d}일 차이 ({tag})" if diff is not None else "")
    else:
        card(k3, "데이터로 본 실제 소진일", "-",
             "기준일 전에 이미 소진" if rb.already else
             "기준일 뒤 데이터 끝까지 소진되지 않음" if rb.actual_reached_end else "기준일 뒤 데이터 없음")
    if rb.caution:
        st.warning(f"⚠️ 참고용: {rb.caution}. 날짜보다 '데이터가 더 필요하다'는 뜻으로 보세요.")
    basis = [ln for ln in budget.summary_lines(rb) if "작년" in ln or "다 썼습니다" in ln or "확인해" in ln]
    for line in basis + rb.notes:
        st.caption("ℹ️ " + md(line))
    g1, g2 = st.columns([3, 2])
    with g1:
        _chart(rb, events)
    with g2:
        st.markdown("**적립률을 바꾸면?**")
        st.dataframe(cmp_df, hide_index=True, use_container_width=True)
        st.caption("적립률만 바꾸고 나머지는 같다고 본 계산입니다(시작일부터 그 적립률이었다고 가정).")
        png = state.cached("budget_png", (rb.as_of, rb.start, rb.budget, rb.rate, rb.remaining),
                           lambda: charts.budget_png(rb, events))
        st.download_button("🖼️ 남은 예산 그래프 (PNG)", png, file_name=f"예산소진_{rb.as_of:%Y%m%d}_{rb.rate * 100:g}pct.png",
                           mime="image/png", use_container_width=True)
    st.caption(CAVEAT)
    if st.session_state.get("demo"):
        st.caption("ℹ️ 시험용 데이터는 2024년 결제액을 보도된 예산(154억 원)에 맞춰 만들었으므로, "
                   "여기서의 '예측과 실제의 차이'는 검증이 아니라 시연입니다. 검증은 센터 실데이터로만 합니다.")
