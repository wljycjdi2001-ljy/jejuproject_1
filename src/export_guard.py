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
4. 표시: 1차·2차로 가린 칸 모두 "비공개"(둘을 구분하면 값의 범위가 드러나므로).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

THRESHOLD = 10
# 1차(10 미만)·2차(역산 방지) 모두 같은 표시를 쓴다. '10 미만'과 '비공개'를 나눠 쓰면
# 가린 칸의 범위(1~9 / 10 이상)가 드러나 합계와 맞춰 값이 하나로 정해질 수 있다.
MASK = "비공개"
MASK_SECONDARY = "비공개"
MASKS = (MASK, MASK_SECONDARY, "10 미만")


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


def grid_mask(cells: pd.DataFrame, threshold: int = THRESHOLD) -> tuple[set, set]:
    """지역 보고서끼리 빼서 가린 칸을 역산하지 못하게, '월 × 구분 × 지역' 전체 격자로 가린다.

    cells: ym, 구분, emd, 건수 (지역별 칸). 제주 전체 칸(emd=None)은 여기서 합으로 만든다.
    두 방향의 합 관계를 모두 지킨다(어느 한 묶음에도 가린 칸이 1개뿐이거나 가린 합이 기준 미만이면 더 가림).
      - 한 지역 보고서(같은 월·지역의 구분들) / 제주 전체 보고서(같은 월의 구분 합들)
      - 같은 월·구분의 지역 칸들 + 그 제주 전체 칸 (제주 전체 = 지역 칸의 합)
    돌려주는 값: (가린 칸, 1차로 가린 칸) — 칸은 (ym, 구분, emd) 튜플, 제주 전체는 emd=None.
    """
    cnt: dict = {}
    # 입력 순서와 상관없이 늘 같은 결과가 나오도록 정렬한다(실행마다 가림이 다르면 두 결과를 겹쳐 역산할 수 있음)
    cells = cells.sort_values(["ym", "구분", "emd"], key=lambda s: s.astype(str))
    for r in cells.itertuples(index=False):
        cnt[(r.ym, r.구분, r.emd)] = cnt.get((r.ym, r.구분, r.emd), 0) + float(r.건수 or 0)
    for (ym, k, _), v in list(cnt.items()):
        cnt[(ym, k, None)] = cnt.get((ym, k, None), 0) + v
    primary = {c for c, v in cnt.items() if 0 < v < threshold}
    masked = set(primary)
    rows: dict = {}
    cols: dict = {}
    for c in cnt:
        rows.setdefault((c[0], c[2]), []).append(c)
        cols.setdefault((c[0], c[1]), []).append(c)
    groups = list(rows.values()) + list(cols.values())
    # 한 지역·한 달에 칸이 하나뿐이고 그 합계가 기준 이상이면 그 칸은 지역 합계 그 자체라 이미 공개된 값이다.
    # 이런 칸은 더 가려도 보호 효과가 없으므로 2차로 고르지 않는다(가리면 달 전체가 연쇄로 가려짐).
    fixed = {g[0] for g in rows.values() if len(g) == 1 and cnt[g[0]] >= threshold}

    def pick(cands):
        cands = [c for c in cands if c not in fixed]
        return min(cands, key=lambda c: (c[2] is None, cnt[c], str(c))) if cands else None   # 제주 전체 칸은 되도록 남긴다

    give_up: set = set()
    while True:
        changed = True
        while changed:                      # 1) 묶음마다: 가린 칸이 1개뿐이거나 가린 합이 기준 미만이면 더 가림
            changed = False
            for g in groups:
                if len(g) < 2:
                    continue
                while True:
                    m = [c for c in g if c in masked]
                    if not m or (len(m) >= 2 and sum(cnt[c] for c in m) >= threshold):
                        break
                    c = pick([c for c in g if c not in masked])
                    if c is None:
                        break
                    masked.add(c)
                    changed = True
        # 2) 여러 묶음의 합을 연립해서 풀리는 칸이 있는지 선형대수로 확인
        solvable = sorted((c for c in _solvable(masked, rows, cols, cnt, threshold)
                           if c not in fixed and c not in give_up), key=str)
        if not solvable:
            return masked, primary
        c = solvable[0]
        x = pick([x for x in rows[(c[0], c[2])] + cols[(c[0], c[1])] if x not in masked])
        if x is None:
            give_up.add(c)                  # 더 가릴 칸이 없음(지역 합계끼리의 차이로만 드러나는 경우 — 문서의 한계 참고)
            continue
        masked.add(x)


def _solvable(masked: set, rows: dict, cols: dict, cnt: dict | None = None, threshold: int = THRESHOLD) -> list:
    """가린 칸 중 '행 합·열 합(제주 전체 = 지역 합)'을 연립하면 값이 하나로 정해지는 칸.

    행 합(한 지역·한 달의 합계)은 비중·다른 보고서로 드러날 수 있으므로 알려졌다고 본다.
    단 그 합계 자체가 기준 미만이면 어느 보고서에서도 드러내지 않으므로(답 카드·문장도 빼고 계산) 모른다고 본다.
    """
    out = []
    for ym in sorted({c[0] for c in masked}, key=str):
        unk = sorted([c for c in masked if c[0] == ym], key=str)
        pos = {c: i for i, c in enumerate(unk)}
        eqs = []
        for key, g in list(rows.items()) + list(cols.items()):
            if key[0] != ym:
                continue
            if cnt is not None and key in rows and 0 < sum(cnt[c] for c in g) < threshold:
                continue                # 기준 미만인 지역·달 합계는 공개되지 않는다
            v = np.zeros(len(unk))
            for c in g:
                if c in pos:
                    v[pos[c]] = 1.0
            if key in cols:             # 열: 제주 전체 칸 − 지역 칸들 = 0
                tot = (ym, key[1], None)
                if tot in pos:
                    v[pos[tot]] = -1.0
                    for c in g:
                        if c in pos and c[2] is not None:
                            v[pos[c]] = 1.0
            if v.any():
                eqs.append(v)
        if not eqs:
            continue
        a = np.vstack(eqs)
        _, s, vt = np.linalg.svd(a)
        rank = int((s > 1e-9).sum())
        null = vt[rank:].T
        for c, i in pos.items():
            if null.shape[1] == 0 or np.linalg.norm(null[i]) < 1e-9:
                out.append(c)
    return out


def apply_mask(df: pd.DataFrame, count_cols: list[str], value_cols: list[str], masked: pd.Series,
               primary: pd.Series, threshold: int = THRESHOLD) -> tuple[pd.DataFrame, ExportReport]:
    """이미 정한 가림(1차·2차)을 표에 적용하고 보고서를 만든다."""
    report = ExportReport(ok=True, primary=int(primary.sum()), secondary=int((masked & ~primary).sum()))
    out = df.copy()
    for c in [c for c in count_cols + value_cols if c in out.columns]:
        out[c] = out[c].astype(object)
        out.loc[primary, c] = MASK
        out.loc[masked & ~primary, c] = MASK_SECONDARY
    if report.primary:
        report.notes.append(f"{threshold} 미만인 {report.primary}개 행을 가렸습니다.")
    if report.secondary:
        report.notes.append(f"합계로 역산할 수 없도록(다른 지역 보고서와 비교 포함) {report.secondary}개 행을 더 가렸습니다.")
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
