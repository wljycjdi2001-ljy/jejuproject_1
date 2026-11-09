"""보고서·반출용 그래프 그림(PNG). 화면 그래프(plotly)와 같은 내용을 matplotlib로 그린다.

반출 정책상 결과물은 그림·보고서 형태가 권장되므로, 이용자가 그림 파일을 바로 받아
보고서에 붙일 수 있게 한다. 가린 칸은 그리지 않는다.
"""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

from .export_guard import is_masked  # noqa: E402
from .reports import RESIDUAL, ReportResult  # noqa: E402

PALETTE = ["#1F6F8B", "#E07A5F", "#3D9970", "#F2B134", "#8E6C8A", "#4F86C6", "#B5654B", "#6B8F71"]
GREY = "#C9CED6"
SOURCE = "출처: 제주빅데이터센터 「탐나는전 이용 현황」"


def _korean_font() -> None:
    names = {f.name for f in font_manager.fontManager.ttflist}
    for n in ("Malgun Gothic", "AppleGothic", "Apple SD Gothic Neo", "NanumGothic", "Noto Sans CJK KR"):
        if n in names:
            plt.rcParams["font.family"] = n
            break
    plt.rcParams["axes.unicode_minus"] = False


_korean_font()


def colors(cats) -> dict:
    out, i = {}, 0
    for c in cats:
        if c in RESIDUAL:
            out[c] = GREY
        else:
            out[c] = PALETTE[i % len(PALETTE)]
            i += 1
    return out


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _frame(ax, title: str, period: str, source: str = SOURCE) -> None:
    ax.set_title(title, loc="left", fontsize=12, pad=20)
    ax.text(0, 1.02, f"{source}, {period}", transform=ax.transAxes, fontsize=7, color="#6B7280")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _period(r: ReportResult) -> str:
    a, b = r.period
    return f"{a[:4]}.{a[4:]}~{b[:4]}.{b[4:]}"


def share_png(r: ReportResult) -> bytes | None:
    """기간 전체 구분별 비중(가로 막대, 큰 순서)."""
    ps = r.period_share
    if ps is None:
        return None
    ps = ps[~is_masked(ps["비중(%)"])]
    if ps.empty:
        return None
    ps = ps.iloc[::-1]
    cmap = colors(r.simple["구분"].unique())
    fig, ax = plt.subplots(figsize=(6.4, 0.42 * len(ps) + 1.2))
    vals = ps["비중(%)"].astype(float)
    ax.barh(ps["구분"], vals, color=[cmap.get(c, GREY) for c in ps["구분"]])
    for y, v in enumerate(vals):
        ax.text(v + max(vals) * 0.01, y, f"{v:.1f}%", va="center", fontsize=9)
    ax.set_xlim(0, max(vals) * 1.15)
    ax.xaxis.set_visible(False)
    _frame(ax, f"{r.title} — 구분별 결제 비중", _period(r), r.source)
    return _png(fig)


def monthly_png(r: ReportResult) -> bytes | None:
    """월별 결제액(억 원) 누적 막대. 가장 크게 변한 달을 표시한다."""
    s = r.simple[~is_masked(r.simple["건수"])].copy()
    if s.empty:
        return None
    s["결제액"] = s["결제액"].astype(float) / 1e8
    piv = s.pivot_table(index="ym", columns="구분", values="결제액", aggfunc="sum").fillna(0)
    order = [c for c in r.simple["구분"].unique() if c in piv.columns]
    order = [c for c in order if c in RESIDUAL] + [c for c in order if c not in RESIDUAL]
    cmap = colors(r.simple["구분"].unique())
    fig, ax = plt.subplots(figsize=(8, 3.8))
    labels = [f"{m[2:4]}.{m[4:]}" for m in piv.index]
    bottom = None
    for c in order:
        ax.bar(labels, piv[c], bottom=bottom, color=cmap[c], label=c, width=0.7)
        bottom = piv[c] if bottom is None else bottom + piv[c]
    if r.highlight and r.highlight[0] in piv.index:
        i = list(piv.index).index(r.highlight[0])
        ax.annotate(f"{r.highlight[1]} 전월 대비 {r.highlight[2]:+.0f}%", xy=(i, bottom.iloc[i]),
                    xytext=(0, 14), textcoords="offset points", ha="center", fontsize=9,
                    color="#B91C1C", arrowprops=dict(arrowstyle="-", color="#B91C1C"))
    step = max(1, -(-len(labels) // 12))     # 12칸 넘으면 일정 간격으로만 표시(글자를 눕히지 않음)
    ax.set_xticks(range(0, len(labels), step))
    ax.set_xticklabels(labels[::step], rotation=0)
    ax.set_ylim(0, float(bottom.max()) * 1.18)
    ax.set_ylabel("억 원", rotation=0, labelpad=18)
    ax.tick_params(axis="x", labelsize=8)
    ax.grid(axis="y", color="#EEF1F4")
    ax.set_axisbelow(True)
    ax.legend(ncol=min(4, len(order)), fontsize=8, frameon=False, loc="upper center",
              bbox_to_anchor=(0.5, -0.12))
    _frame(ax, f"{r.title} — 월별 결제액", _period(r), r.source)
    return _png(fig)


def budget_png(r, events=None) -> bytes:
    """남은 예산 추이(시나리오별) + 소진 예상일 + 보도된 적립 중단일."""
    import matplotlib.dates as mdates
    import pandas as pd

    style = {"빠름": ("#E07A5F", "--"), "보통": ("#1F6F8B", "-"), "느림": ("#3D9970", "--"),
             "실제(데이터)": ("#1F2933", ":")}
    fig, ax = plt.subplots(figsize=(8, 3.8))
    for name, g in r.curve.groupby("구분", sort=False):
        c, ls = style.get(name, (GREY, "-"))
        ax.plot(g["d"], g["남은 예산(억 원)"], color=c, linestyle=ls, linewidth=2, label=name)
    d = r.dates.get("보통")
    if d:
        ax.axvline(pd.Timestamp(d), color="#1F6F8B", linewidth=1, alpha=0.5)
        ax.annotate(f"소진 예상 {d:%m.%d}", xy=(pd.Timestamp(d), 0), xytext=(-6, 20), textcoords="offset points", ha="right",
                    fontsize=9, color="#1F6F8B")
    if events is not None:
        lo, hi = r.curve["d"].min(), r.curve["d"].max()
        for e in events.itertuples():
            if lo <= e.date <= hi and "중단" in e.event:
                ax.axvline(e.date, color="#B91C1C", linewidth=1, linestyle="-.")
                ax.annotate(f"보도된 적립 중단 {e.date:%m.%d}", xy=(e.date, ax.get_ylim()[1]), xytext=(4, -14),
                            textcoords="offset points", fontsize=8, color="#B91C1C")
    ax.axhline(0, color="#9CA3AF", linewidth=0.8)
    ax.set_ylabel("억 원", rotation=0, labelpad=18)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%y.%m.%d"))
    ax.tick_params(axis="x", labelsize=8)
    ax.grid(axis="y", color="#EEF1F4")
    ax.legend(ncol=4, fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    ax.set_title(f"적립 예산 남은 금액 (적립률 {r.rate * 100:g}%, {r.as_of:%Y.%m.%d} 기준)",
                 loc="left", fontsize=12, pad=20)
    ax.text(0, 1.02, f"{SOURCE} 기반 계산", transform=ax.transAxes, fontsize=7, color="#6B7280")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    return _png(fig)
