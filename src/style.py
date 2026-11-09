"""화면 그래프(plotly)와 내려받는 그림(matplotlib)이 함께 쓰는 색."""
from __future__ import annotations

PALETTE = ["#1F6F8B", "#E07A5F", "#3D9970", "#F2B134", "#8E6C8A", "#4F86C6", "#B5654B", "#6B8F71"]
MAIN = PALETTE[0]
GREY = "#C9CED6"
OTHER = "#A9B8C2"     # 강조하지 않은 구분
RED = "#B91C1C"
INK = "#1F2933"
MUTED = "#6B7280"
# 예산 시나리오
SCENARIO = {"빠름": "#E07A5F", "보통": MAIN, "느림": "#3D9970", "실제(데이터)": INK}


def colors(cats, residual=()) -> dict:
    """'기타'류(residual)는 회색, 나머지는 차분한 색 순서대로."""
    out, i = {}, 0
    for c in cats:
        if c in residual:
            out[c] = GREY
        else:
            out[c] = PALETTE[i % len(PALETTE)]
            i += 1
    return out
