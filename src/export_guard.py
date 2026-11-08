"""반출 기준 점검: 결과표를 화면에 보여 주거나, 내려받거나, 외부 AI로 보내기 전에 반드시 거친다.

제주빅데이터센터 반출 기준 (대회 게시판 공식 답변)
- 10 미만인 칸이 있으면 반출할 수 없다. 상위 단위로 묶어 모든 칸을 10 이상으로 만들면 인정된다.
- 역산할 수 있으면 반출이 제한된다.

규칙
1. 1차 가림: '세는 값'(건수·이용자수·가맹점수)이 1~9인 행을 가린다. 0은 "없음"이므로 그대로 둔다.
2. 2차 가림: 같은 묶음(예: 같은 달) 안에서 가린 칸이 1개뿐이거나, 가린 칸들의 합이 10 미만이면
   합계에서 빼서 알아낼 수 있으므로, 가린 칸의 합이 10 이상이고 2칸 이상이 될 때까지
   가장 작은 칸부터 더 가린다.
3. 가린 행은 세는 값과 함께 지정한 금액·평균 열도 가린다.
4. 표시: 1차로 가린 칸은 "10 미만", 역산 방지로 더 가린 칸(실제로는 10 이상)은 "비공개".
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

THRESHOLD = 10
MASK = "10 미만"
MASK_SECONDARY = "비공개"
MASKS = (MASK, MASK_SECONDARY)


def is_masked(values: pd.Series) -> pd.Series:
    """가린 칸인지 (1차·2차 모두)."""
    return values.isin(MASKS)


@dataclass
class ExportReport:
    ok: bool                          # 가린 뒤 보여 줄 수 있는 정보가 남았는지
    primary: int = 0                  # 1차로 가린 행 수
    secondary: int = 0                # 역산 방지로 더 가린 행 수
    notes: list[str] = field(default_factory=list)


def _small(v: pd.Series, threshold: int) -> pd.Series:
    v = pd.to_numeric(v, errors="coerce")
    return (v > 0) & (v < threshold)


def _mask_column(values: pd.Series, threshold: int) -> tuple[pd.Series, int]:
    """한 묶음 안의 한 열. (가릴 행, 2차로 더 가린 수)"""
    v = pd.to_numeric(values, errors="coerce").fillna(0)
    masked = _small(values, threshold)
    if not masked.any() or len(v) == 1:
        return masked, 0
    added = 0
    while True:
        n, total = int(masked.sum()), float(v[masked].sum())
        if n >= 2 and total >= threshold:
            break
        rest = v[~masked]
        if rest.empty:
            break
        masked.loc[rest.idxmin()] = True
        added += 1
    return masked, added


def suppress(df: pd.DataFrame, count_cols: list[str], value_cols: list[str] | None = None,
             group_cols: list[str] | None = None, threshold: int = THRESHOLD
             ) -> tuple[pd.DataFrame, ExportReport]:
    """반출용으로 가린 표와 보고서를 돌려준다. 원본 df는 바꾸지 않는다.

    count_cols: 사람·사업장 수를 드러내는 열 (예: cnt, use_cnt, user_cnt)
    value_cols: 같은 행에서 함께 가릴 열 (예: amount, unit_price)
    group_cols: 합계가 따로 계산될 수 있는 묶음 (예: ["ym"]이면 달마다 따로 점검). 없으면 표 전체가 한 묶음
    """
    value_cols = value_cols or []
    report = ExportReport(ok=True)
    masked = pd.Series(False, index=df.index)
    primary = pd.Series(False, index=df.index)
    groups = ([g.index for _, g in df.groupby(group_cols, sort=False, dropna=False)]
              if group_cols else [df.index])
    for idx in groups:
        sub = df.loc[idx]
        for c in count_cols:
            m, added = _mask_column(sub[c], threshold)
            primary.loc[idx] |= _small(sub[c], threshold)
            masked.loc[idx] |= m
            report.secondary += added
    report.primary = int(primary.sum())
    report.secondary = int((masked & ~primary).sum())

    out = df.copy()
    for c in [c for c in count_cols + value_cols if c in out.columns]:
        out[c] = out[c].astype(object)
        out.loc[primary, c] = MASK
        out.loc[masked & ~primary, c] = MASK_SECONDARY

    if report.primary:
        report.notes.append(f"{threshold} 미만인 {report.primary}개 행을 가렸습니다.")
    if report.secondary:
        report.notes.append(f"합계로 역산할 수 없도록 {report.secondary}개 행을 더 가렸습니다.")
    if len(df) and masked.all():
        report.ok = False
        report.notes.append("모든 행이 가려졌습니다. 더 넓은 지역·기간·업종으로 묶어 다시 집계하세요.")
    elif len(df) and masked.mean() > 0.3:
        report.notes.append("30% 넘게 가려졌습니다. 더 넓게 묶으면 더 많은 정보를 볼 수 있습니다.")
    return out, report


def is_exportable(df: pd.DataFrame, count_cols: list[str], threshold: int = THRESHOLD) -> bool:
    """가리지 않은 그대로 10 미만 칸이 없는지."""
    return not any(_small(df[c], threshold).any() for c in count_cols)


# ---------------------------------------------------------------------------
# 반출 형식 규칙 — 「제주빅데이터센터 데이터 반출 정책」(2026.09.01 개정), 비씨카드·탐나는전 제공 데이터
#  - 단순집계(합계·평균·최소·최대·중앙값): 텍스트(csv·txt)·스프레드시트(엑셀) 반출 불가.
#    그림(차트·지도)·분석결과보고서로는 10 미만 수치가 없을 때 반출 가능.
#  - 응용집계(차이·증감률·비율·순위·범주·지수 등): 블록보다 큰 단위면 수치 포함 반출 가능.
#  - 우편번호 같은 블록 단위 결과는 센터 안 화면에서만 본다.
SIMPLE, APPLIED = "simple", "applied"
FORMATS = ("screen", "png", "report", "csv", "xlsx", "ai")
BLOCK_UNITS = {"zip_code"}


@dataclass(frozen=True)
class FormatDecision:
    allowed: bool
    reason: str


def export_decision(kind: str, fmt: str, unit: str, has_small_cells: bool = False) -> FormatDecision:
    """결과 하나를 어떤 형식으로 내보낼 수 있는지 판단한다.

    kind: "simple"(합계·평균 등) | "applied"(비율·증감률·순위 등)
    fmt: "screen"(센터 안 화면) | "png" | "report"(Word 보고서) | "csv" | "xlsx" | "ai"(외부 AI 전송)
    unit: 집계 단위(예: "zip_code", "emd", "city", "all")
    """
    if fmt not in FORMATS or kind not in (SIMPLE, APPLIED):
        raise ValueError(f"알 수 없는 형식·종류: {kind}, {fmt}")
    if fmt == "screen":
        return FormatDecision(True, "센터 안 화면에서만 보는 것은 가능합니다.")
    if has_small_cells:
        return FormatDecision(False, "10 미만 칸이 남아 있어 내보낼 수 없습니다. 먼저 가려 주세요.")
    if unit in BLOCK_UNITS:
        return FormatDecision(False, "우편번호 단위 결과는 센터 안 화면에서만 볼 수 있습니다.")
    if kind == APPLIED:
        return FormatDecision(True, "비율·증감률·순위 같은 응용집계는 수치를 포함해 반출할 수 있습니다.")
    if fmt in ("png", "report"):
        return FormatDecision(True, "합계·평균은 그림·보고서 형태로, 10 미만 수치가 없으면 반출할 수 있습니다.")
    return FormatDecision(False, "합계·평균 같은 단순집계는 CSV·엑셀·외부 AI로 내보낼 수 없습니다(그림·보고서는 가능).")
