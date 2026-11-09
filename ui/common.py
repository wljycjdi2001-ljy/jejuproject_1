"""공통 모양: CSS, 카드, 그래프 축, 칩."""
from __future__ import annotations

import html

import streamlit as st

from src.style import GREY, MAIN, MUTED

CSS = """
<style>
.block-container {padding-top: 1.2rem; max-width: 1440px;}
/* 표 위 도구막대(CSV 내려받기 포함) 숨김: 합계는 CSV로 반출할 수 없다 */
[data-testid="stElementToolbar"] {display: none !important;}
/* 메뉴를 크게 */
[data-testid="stButtonGroup"] button {padding: .55rem 1.15rem; font-size: 1.02rem;}
/* 파일 올리기 칸의 영어 안내를 한국어로 */
[data-testid="stFileUploaderDropzoneInstructions"] > div > span {display: none;}
[data-testid="stFileUploaderDropzoneInstructions"] > div::after {content: "CSV 파일을 여기로 끌어다 놓으세요"; font-size: .9rem;}
[data-testid="stFileUploaderDropzoneInstructions"] small {display: none;}
[data-testid="stFileUploaderDropzone"] button [data-testid="stMarkdownContainer"] p {display: none;}
[data-testid="stFileUploaderDropzone"] button [data-testid="stMarkdownContainer"]::after {content: "파일 고르기";}
.tw-title {font-size: 1.6rem !important; font-weight: 700; line-height: 1.25;}
.tw-sub {color: %(muted)s; font-size: .92rem; margin: .1rem 0 .5rem 0;}
.tw-big {font-size: 1.85rem; font-weight: 700; line-height: 1.2;}
.tw-feature-title {font-size: 1.15rem; font-weight: 700; margin-bottom: .2rem;}
.tw-chip {display: inline-block; padding: .18rem .6rem; margin: 0 .3rem .3rem 0; border-radius: 999px;
          background: #EEF2F5; color: #374151; font-size: .86rem;}
.tw-chip.key {background: #FDECEC; color: #991B1B; font-weight: 600;}
.tw-steps {display: flex; gap: .5rem; align-items: center; flex-wrap: wrap; color: %(muted)s; font-size: .92rem;}
.tw-unit {color: %(muted)s; font-size: .8rem; margin: .2rem 0 -.4rem 0;}
</style>
""" % {"muted": MUTED}


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def mlabel(ym: str) -> str:
    """'202406' → '24.06'"""
    return f"{ym[2:4]}.{ym[4:6]}"


def md(text: str) -> str:
    """마크다운에서 '~' 두 개가 취소선이 되지 않도록."""
    return text.replace("~", "\\~")


def base(fig, height=330, legend=True):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=44, b=10), legend_title_text="",
                      plot_bgcolor="white", showlegend=legend,
                      legend=dict(orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right"),
                      title_font_size=15)
    fig.update_yaxes(gridcolor="#EEF1F4", title_text="")
    return fig


def month_axis(fig, labels: list[str], max_ticks: int = 12):
    """월 축: 글자를 눕히지 않고, 칸이 많으면 일정 간격으로만 표시."""
    labels = list(dict.fromkeys(labels))
    step = max(1, -(-len(labels) // max_ticks))
    fig.update_xaxes(type="category", tickangle=0, title_text="",
                     tickvals=labels[::step], ticktext=labels[::step])
    return fig


def date_axis(fig, n_ticks: int = 7):
    """날짜 축: '24.06.12'처럼 짧게, 눕히지 않음."""
    fig.update_xaxes(tickformat="%y.%m.%d", tickangle=0, nticks=n_ticks, title_text="")
    return fig


def card(col, label, value, sub=""):
    with col.container(border=True):
        st.caption(label)
        st.markdown(f"<div class='tw-big'>{html.escape(str(value))}</div>", unsafe_allow_html=True)
        st.caption(sub or " ")


def chips(items: list[str], first_key: bool = True) -> str:
    return "".join(f"<span class='tw-chip{' key' if first_key and i == 0 else ''}'>{html.escape(t)}</span>"
                   for i, t in enumerate(items))


def unit(text: str) -> None:
    """그래프 위 단위 표시 (세로축 제목을 눕히지 않으려고 글자로 따로 둔다)."""
    st.markdown(f"<div class='tw-unit'>{html.escape(text)}</div>", unsafe_allow_html=True)


PLOT_CFG = {"displayModeBar": False}
FOCUS_COLORS = (MAIN, GREY)
