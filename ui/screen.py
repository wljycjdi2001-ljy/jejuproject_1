"""② 확인 필요 구역: 후보 카드(근거 칩 + 일별 그래프). 센터 안 화면 전용."""
from __future__ import annotations

import html

import pandas as pd
import plotly.express as px
import streamlit as st

from src import reports, screening
from src.style import GREY, RED

from . import state
from .common import PLOT_CFG, chips, date_axis, unit

HOW = ("**① 일반 카드와 비교** — 일반 카드는 그대로인데 탐나는전만 유독 늘어난 구역\n\n"
       "**② 일별 이상** — 일반 카드에 없는 업종(귀금속점 등)에서 평소와 다른 날이 3일 이상인 곳\n\n"
       "관광객 소비가 함께 늘어난 곳은 '관광 수요'로 따로 둡니다. 기준값은 `config/detector.yaml`에서 바꿀 수 있습니다.")


def result() -> screening.ScreeningResult:
    """제주 전체를 한 번만 계산해 두고, 화면에서는 지역·기간으로 골라 보여 준다."""
    if st.session_state.get("screen") is None:
        with st.spinner("일반 카드와 비교하고, 일별로 확인하는 중입니다..."):
            st.session_state.screen = screening.run(state.con())
    return st.session_state.screen


def pick(df: pd.DataFrame, region: str, start: str, end: str) -> pd.DataFrame:
    """지역(읍면동)과 기간(YYYYMM~YYYYMM)에 걸치는 후보만.

    일별 이상은 '첫날~마지막날' 사이가 아니라 실제 이상일을 기간 안에서 다시 세어, 기준 일수 이상일 때만 남긴다.
    """
    if df.empty:
        return df
    lo = pd.Timestamp(f"{start[:4]}-{start[4:]}-01")
    hi = pd.Timestamp(f"{end[:4]}-{end[4:]}-01") + pd.offsets.MonthEnd(0)

    def inside(r):
        days = r["q_days"]
        if isinstance(days, list):
            return sum(lo <= pd.Timestamp(d) <= hi for d in days) >= screening.MIN_DAYS
        return pd.Timestamp(r["q_start"]) <= hi and pd.Timestamp(r["q_end"]) >= lo
    ok = df.apply(inside, axis=1)
    if region != reports.ALL:
        ok &= df.apply(lambda r: r["읍면동"] == region or region in (r["q_emds"] or []), axis=1)
    return df[ok]


def counts(res, shown: pd.DataFrame, region: str) -> dict:
    """종합 보고서·답 카드용 요약(개수만 — 세부는 센터 안 화면 전용)."""
    if res.skipped and shown.empty:
        return {"n": None, "lines": ["판단 불가: " + m for m in res.skipped]}
    by = shown["구분"].value_counts().to_dict()
    lines = [f"{region}, 확인이 필요한 구역 {len(shown)}곳"
             + (" (" + ", ".join(f"{k} {v}곳" for k, v in by.items()) + ")" if by else "")]
    lines += ["판단 불가: " + m for m in res.skipped]
    return {"n": len(shown), "lines": lines}


def _daily_chart(c, i):
    ds = screening.daily_series(state.con(), c.q_emds, c.q_bizs, c.q_start, c.q_end, c.q_zip)
    if ds.empty:
        return
    ds["만원"] = ds["amount"] / 1e4
    ds["구간"] = ds["in_period"].map({True: "해당 기간", False: "평소"})
    unit("일 결제액 (만 원)")
    fig = px.bar(ds, x="d", y="만원", color="구간", color_discrete_map={"해당 기간": RED, "평소": GREY})
    fig.update_layout(height=200, margin=dict(l=0, r=0, t=4, b=0), bargap=0.1, plot_bgcolor="white",
                      legend=dict(orientation="h", y=1.15, x=1, xanchor="right", title_text="", font_size=14),
                      hoverlabel=dict(font_size=14))
    fig.update_xaxes(tickfont_size=14)
    fig.update_yaxes(gridcolor="#EEF1F4", title_text="", tickfont_size=14)
    st.plotly_chart(date_axis(fig, 5), use_container_width=True, key=f"daily_{i}", config=PLOT_CFG)


def section(res, shown: pd.DataFrame, region: str) -> None:
    for msg in res.skipped:
        st.warning("판단 불가: " + msg)
    total = len(res.candidates)
    if len(shown):
        st.caption("문장이 고른 이유, 칩은 그 근거 숫자, 빨간 막대가 해당 기간입니다."
                   + (f" (제주 전체 {total}곳 중 이 조건 {len(shown)}곳)" if len(shown) != total else ""))
    elif not res.skipped:
        st.success(f"이 조건({region})에서는 확인이 필요한 구역이 없습니다."
                   + (f" 제주 전체로 넓히면 {total}곳이 있습니다." if total else ""))
    cols = st.columns(2)
    for i, c in enumerate(shown.itertuples(), 1):
        with cols[(i - 1) % 2].container(border=True):
            st.markdown(f"**{i}. {c.읍면동} · {c.업종}**  \n"
                        f"<span style='color:#6B7280;font-size:0.95rem'>{c.기간} · {c.구분}</span>",
                        unsafe_allow_html=True)
            st.markdown(f"<div class='tw-why'>{html.escape(c.요약)}</div>", unsafe_allow_html=True)
            st.markdown(chips(c.근거), unsafe_allow_html=True)
            _daily_chart(c, i)
    with st.expander("어떻게 골랐나요?"):
        st.markdown(HOW)
        for line in res.steps:
            st.write("• " + line)
    if not res.explained.empty:
        with st.expander(f"늘었지만 관광 수요로 설명되는 구역 {len(res.explained)}곳 (제주 전체)"):
            st.dataframe(res.explained, hide_index=True, use_container_width=True)
    if st.session_state.get("demo"):
        st.caption("ℹ️ 시험용 데이터에는 정답(일부러 심은 이상 패턴 4곳, 관광 성수기 정상 증가 2곳)이 있습니다. "
                   "실제 성능은 센터 실데이터로만 확인할 수 있습니다.")
