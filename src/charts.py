"""보고서·반출용 그래프 그림(PNG). 화면 그래프(plotly)와 같은 내용을 matplotlib로 그린다.

반출 정책상 결과물은 그림·보고서 형태가 권장되므로, 이용자가 그림 파일을 바로 받아
보고서에 붙일 수 있게 한다. 가린 칸은 그리지 않는다.
"""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib import font_manager  # noqa: E402

from .export_guard import is_masked  # noqa: E402
from .reports import NOUN, RESIDUAL, ReportResult  # noqa: E402

from .style import GREY, MAIN, OTHER, RED, SCENARIO  # noqa: E402
from .style import colors as _colors  # noqa: E402

SOURCE = "출처: 제주빅데이터센터 「탐나는전 이용 현황」"
# 그림 너비 6.4인치 ≈ Word에 넣는 15.5cm와 거의 같아, 아래 글자 크기가 인쇄했을 때의 크기(pt)와 비슷하다.
WIDTH = 6.4
FS = {"title": 13, "sub": 8.5, "tick": 10, "value": 9.5, "note": 10.5, "legend": 9.5, "big": 13}


def _korean_font() -> None:
    names = {f.name for f in font_manager.fontManager.ttflist}
    for n in ("Malgun Gothic", "AppleGothic", "Apple SD Gothic Neo", "NanumGothic", "Noto Sans CJK KR"):
        if n in names:
            plt.rcParams["font.family"] = n
            break
    plt.rcParams["axes.unicode_minus"] = False


_korean_font()


def colors(cats) -> dict:
    return _colors(cats, RESIDUAL)


def focus_of(r: ReportResult) -> str | None:
    """월별 그래프에서 색으로 강조할 구분: 기타를 뺀 비중 1위(막대가 커서 잘 보임). 없으면 가장 크게 변한 곳."""
    ps = r.period_share
    if ps is not None:
        ok = ps[~is_masked(ps["비중(%)"]) & ~ps["구분"].isin(RESIDUAL)]
        if len(ok):
            return ok["구분"].iloc[0]
    return r.highlight[1] if r.highlight else None


def monthly_split(r: ReportResult, focus: str | None) -> pd.DataFrame:
    """월 × [강조 구분, 그 외] 결제액(억 원). 가린 칸은 빼고 더한다."""
    s = r.simple[~is_masked(r.simple["건수"])].copy()
    if s.empty:
        return pd.DataFrame(columns=["ym", "구분", "결제액"])
    s["결제액"] = s["결제액"].astype(float) / 1e8
    s["구분"] = s["구분"].where(s["구분"] == focus, "그 외")
    out = s.groupby(["ym", "구분"], as_index=False)["결제액"].sum()
    months = list(dict.fromkeys(r.simple["ym"]))
    full = pd.MultiIndex.from_product([months, [c for c in (focus, "그 외") if c]], names=["ym", "구분"])
    return out.set_index(["ym", "구분"]).reindex(full, fill_value=0.0).reset_index()


def focus_share(r: ReportResult, focus: str | None) -> pd.DataFrame:
    """고른 구분의 월별 비중(%). 달은 모두 남기고 가린 달·값 없는 달은 빈칸(NaN) — 선이 끊겨 보이고 위 막대와 달이 맞는다."""
    months = list(dict.fromkeys(r.simple["ym"]))
    a = r.applied[r.applied["구분"] == focus].set_index("ym")["비중(%)"]
    vals = [float(a[m]) if m in a.index and isinstance(a[m], (int, float)) else float("nan") for m in months]
    return pd.DataFrame({"ym": months, "비중(%)": vals})


def has_masked(r: ReportResult) -> bool:
    return bool(len(r.simple)) and bool(is_masked(r.simple["건수"]).any())


def value_marks(n: int, step: int) -> list[int]:
    """달 이름·값을 적을 막대 위치: 마지막 달에서 거꾸로 step 간격(마지막 달은 늘 보이게)."""
    return sorted(range(n - 1, -1, -step))


def amount_fmt(max_value: float) -> str:
    """막대 위 값 형식: 작으면 소수 한 자리(0.7억이 '1'로 보이지 않게)."""
    return ",.1f" if max_value < 10 else ",.0f"


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _frame(ax, title: str, period: str, source: str = SOURCE) -> None:
    ax.set_title(title, loc="left", fontsize=FS["title"], pad=22)
    ax.text(0, 1.02, f"{source}, {period}", transform=ax.transAxes, fontsize=FS["sub"], color="#6B7280")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _period(r: ReportResult) -> str:
    a, b = r.period
    return f"{a[:4]}.{a[4:]}~{b[:4]}.{b[4:]}"


def share_png(r: ReportResult, focus: str | None = None) -> bytes | None:
    """기간 전체 구분별 비중(가로 막대, 큰 순서, '기타'는 맨 아래). 강조 구분만 진한 색."""
    focus = focus or focus_of(r)
    ps = r.period_share
    if ps is None:
        return None
    ps = ps[~is_masked(ps["비중(%)"])]
    if ps.empty:
        return None
    ps = ps.iloc[::-1]
    fig, ax = plt.subplots(figsize=(WIDTH, 0.45 * len(ps) + 1.3))
    vals = ps["비중(%)"].astype(float)
    ax.barh(ps["구분"], vals, color=[MAIN if c == focus else GREY if c in RESIDUAL else OTHER for c in ps["구분"]])
    for y, v in enumerate(vals):
        ax.text(v + max(vals) * 0.01, y, f"{v:.1f}%", va="center", fontsize=FS["value"])
    ax.set_xlim(0, max(vals) * 1.18)
    ax.tick_params(axis="y", labelsize=FS["tick"])
    ax.xaxis.set_visible(False)
    _frame(ax, f"{r.title} — {NOUN.get(r.kind, '구분')}별 결제 비중", _period(r), r.source)
    return _png(fig)


def monthly_png(r: ReportResult, focus: str | None = None) -> bytes | None:
    """위: 월별 전체 결제액(억 원, 막대) / 아래: 고른 구분의 비중 추이(%, 선)."""
    focus = focus or focus_of(r)
    m = monthly_split(r, focus)
    if m.empty:
        return None
    tot = m.groupby("ym", sort=False)["결제액"].sum()
    labels = [f"{x[2:4]}.{x[4:]}" for x in tot.index]
    sh = focus_share(r, focus) if focus else pd.DataFrame()
    two = not sh.empty and bool(sh["비중(%)"].notna().any())
    fig, axes = plt.subplots(2 if two else 1, 1, figsize=(WIDTH, 5.2 if two else 3.2),
                             gridspec_kw={"height_ratios": [3, 2]} if two else None, squeeze=False,
                             sharex=True)     # 위아래 달 위치를 맞춘다
    ax = axes[0][0]
    ax.bar(labels, tot.values, color=GREY, width=0.7)
    fmt = amount_fmt(float(tot.max()))
    step = max(1, -(-len(labels) // 8))      # 8칸 넘으면 일정 간격으로만 표시(글자를 눕히지 않고 겹치지 않게)
    for i in value_marks(len(tot), step):    # 값도 달 이름이 있는 막대에만(글자가 겹치지 않게)
        ax.text(i, tot.values[i], format(tot.values[i], fmt), ha="center", va="bottom", fontsize=FS["value"],
                color="#374151")
    pos = value_marks(len(labels), step)
    ax.set_xticks(pos)
    ax.set_xticklabels([labels[i] for i in pos], rotation=0, fontsize=FS["tick"])
    ax.tick_params(axis="x", labelbottom=True)
    ax.set_ylim(0, float(tot.max()) * 1.18)
    ax.tick_params(axis="y", labelsize=FS["tick"])
    ax.grid(axis="y", color="#EEF1F4")
    ax.set_axisbelow(True)
    _frame(ax, f"{r.title} — 월별 결제액 (억 원{', 가린 칸 제외' if has_masked(r) else ''})", _period(r), r.source)
    if two:
        bx = axes[1][0]
        xl = [f"{x[2:4]}.{x[4:]}" for x in sh["ym"]]
        bx.plot(xl, sh["비중(%)"], color=MAIN, linewidth=2.5, marker="o", markersize=5)
        lo, hi = float(sh["비중(%)"].min(skipna=True)), float(sh["비중(%)"].max(skipna=True))
        pad = max((hi - lo) * 0.4, 0.5)
        bx.set_ylim(max(0, lo - pad), hi + pad)
        if r.highlight and r.highlight[1] == focus and r.highlight[0] in list(sh["ym"]):
            i = list(sh["ym"]).index(r.highlight[0])
            if pd.notna(sh["비중(%)"].iloc[i]):
                bx.annotate(f"결제액 전월 대비 {r.highlight[2]:+.0f}%", xy=(i, sh["비중(%)"].iloc[i]), xytext=(0, 10),
                            textcoords="offset points", ha="center", fontsize=FS["note"], color=RED)
        bx.set_xticks(pos)
        bx.set_xticklabels([xl[i] for i in pos], rotation=0, fontsize=FS["tick"])
        bx.tick_params(axis="y", labelsize=FS["tick"])
        bx.grid(axis="y", color="#EEF1F4")
        bx.set_title(f"{focus} 비중 추이 (%)", loc="left", fontsize=FS["title"] - 1)
        for side in ("top", "right"):
            bx.spines[side].set_visible(False)
        fig.tight_layout(h_pad=2.2)
    return _png(fig)


def budget_png(r, events=None) -> bytes:
    """남은 예산: 빠름~느림 범위는 띠, 보통은 선, 실제는 점선. 소진 예상일·실제·보도된 중단일 표시."""
    import matplotlib.dates as mdates

    fig, ax = plt.subplots(figsize=(WIDTH, 3.6))
    band = budget_band(r)
    if band is not None:
        ax.fill_between(band.index, band["빠름"], band["느림"], color=MAIN, alpha=0.15, linewidth=0,
                        label="예상 범위(빠름~느림)")
    for name, ls in (("보통", "-"), ("실제(데이터)", ":")):
        g = r.curve[r.curve["구분"] == name]
        if len(g):
            ax.plot(g["d"], g["남은 예산(억 원)"], color=SCENARIO[name], linestyle=ls, linewidth=2,
                    label="예상(보통)" if name == "보통" else "실제(데이터)")
    # 글자는 선 아래 빈 곳(왼쪽 아래)에 두고 가는 선으로 점과 잇는다
    for d, name, dy in ((r.dates.get("보통"), "예상", 40), (r.actual_date, "실제", 16)):
        if d and not r.already:
            c = SCENARIO["보통" if name == "예상" else "실제(데이터)"]
            ax.scatter([pd.Timestamp(d)], [0], color=c, zorder=5, s=90 if name == "예상" else 40)
            ax.annotate(f"{name} 소진 {d:%y.%m.%d}", xy=(pd.Timestamp(d), 0), xytext=(-120, dy),
                        textcoords="offset points", ha="right", va="center", fontsize=FS["big"] if name == "예상" else FS["note"],
                        fontweight="bold" if name == "예상" else "normal", color=c,
                        arrowprops=dict(arrowstyle="-", color=c, linewidth=0.8))
    if events is not None:
        lo, hi = r.curve["d"].min(), r.curve["d"].max()
        for e in events.itertuples():
            if lo <= e.date <= hi and "중단" in e.event:
                ax.axvline(e.date, color=RED, linewidth=1, linestyle="-.")
                ax.annotate(f"보도된 적립 중단 {e.date:%m.%d}", xy=(e.date, ax.get_ylim()[1]), xytext=(4, -14),
                            textcoords="offset points", fontsize=FS["sub"] + 0.5, color=RED)
    ax.axhline(0, color="#9CA3AF", linewidth=0.8)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=7))   # 날짜 글자가 겹치지 않게
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%y.%m"))
    ax.tick_params(axis="both", labelsize=FS["tick"])
    ax.grid(axis="y", color="#EEF1F4")
    ax.legend(ncol=3, fontsize=FS["legend"], frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    ax.set_title(f"적립 예산 남은 금액 (억 원) — 적립률 {r.rate * 100:g}%, {r.as_of:%Y.%m.%d} 기준",
                 loc="left", fontsize=FS["title"], pad=22)
    ax.text(0, 1.02, f"{SOURCE} 기반 계산", transform=ax.transAxes, fontsize=FS["sub"], color="#6B7280")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    return _png(fig)


def budget_band(r):
    """빠름·느림 남은 예산을 날짜별로 맞춘 표(소진 뒤는 0). 범위가 없으면 None."""
    if not r.has_range:
        return None
    c = r.curve[r.curve["구분"].isin(["빠름", "느림"])]
    piv = c.pivot_table(index="d", columns="구분", values="남은 예산(억 원)")
    if not {"빠름", "느림"} <= set(piv.columns):
        return None
    return piv[["빠름", "느림"]].clip(lower=0).ffill().fillna(0)
