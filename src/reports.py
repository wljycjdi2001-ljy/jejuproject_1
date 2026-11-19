"""현황 보고서 집계 (도구 ③).

보고서 4종은 모두 같은 모양으로 만든다: "월 × 구분" 표.
  동네별 현황   — 한 읍면동 안의 업종(상위 7개 + 기타)
  전통시장      — 시장별 + 시장 외
  동지역·읍면   — 동 / 읍 / 면
  공공배달앱    — 먹깨비 / 그 외 결제

결과는 두 가지로 나눈다 (반출 정책 2026.09.01).
  simple  : 월별 결제액·건수(단순집계) → 그림·보고서로만 반출
  applied : 월별 비중(%)·전월 대비 증감률(%)·순위(응용집계) → 엑셀로도 반출
가린 칸(10 미만 + 역산 방지)은 비중·증감률도 함께 가린다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import public_data
from .export_guard import THRESHOLD, MASK, MASK_SECONDARY, apply_mask, grid_mask, is_masked, suppress

ALL = "제주 전체"
REPORTS = {
    "area": "업종별 현황",
    "market": "전통시장",
    "urban_rural": "동지역·읍면",
    "delivery": "공공배달앱(먹깨비)",
    # 제주데이터허브 공개 실데이터 (센터 방문·업로드 없이 사용)
    "hub_users": "[공개 실데이터] 카드 이용자 구성",
    "hub_biz": "[공개 실데이터] 업종별 카드 소비",
}
HUB_KINDS = {"hub_users", "hub_biz"}
LC_SOURCE = "출처: 제주빅데이터센터 「탐나는전 이용 현황」"
TOP_BIZ = 7
RESIDUAL = {"기타 업종", "시장 외", "그 외 결제"}   # "나머지" 구분은 1위 문장에서 뺀다


@dataclass
class ReportResult:
    kind: str
    title: str
    period: tuple[str, str]
    simple: pd.DataFrame            # ym, 구분, 결제액, 건수 (가림 적용)
    applied: pd.DataFrame           # ym, 구분, 비중(%), 전월 대비(%), 순위 (가림 적용)
    bullets: list[str]
    notes: list[str] = field(default_factory=list)
    all_masked: bool = False
    period_share: pd.DataFrame | None = None   # 구분, 비중(%) — 기간 전체 비중(응용집계, 가림 적용)
    highlight: tuple[str, str, float] | None = None   # 가장 크게 변한 (월, 구분, 전월 대비 %)
    source: str = LC_SOURCE
    year_share: pd.DataFrame | None = None     # year, 구분, 비중(%) — 해마다의 비중(가림 적용)


def months(con, kind: str | None = None) -> list[str]:
    if kind in HUB_KINDS:
        return public_data.months()
    return [r[0] for r in con.execute("SELECT DISTINCT ym FROM vw_lc_daily ORDER BY ym").fetchall()]


def areas(con, kind: str | None = None) -> list[str]:
    """보고서 종류별 '대상' 선택지: 동네별=읍면동, 이용자 구성=업종(전체 포함), 업종별=이용자 구분(전체 포함)."""
    if kind == "hub_users":
        return ["전체 업종"] + public_data.biz_list()
    if kind == "hub_biz":
        return ["전체 이용자"] + public_data.GROUPS
    return [r[0] for r in con.execute(
        "SELECT emd FROM vw_lc_daily GROUP BY emd ORDER BY SUM(amount) DESC").fetchall()]


TARGET_LABEL = {"area": "읍면동", "hub_users": "업종", "hub_biz": "이용자"}
LC_KINDS = ["area", "market", "urban_rural", "delivery"]
NOUN = {"area": "업종", "market": "시장", "urban_rural": "지역", "delivery": "결제 수단",
        "hub_users": "이용자", "hub_biz": "업종"}     # 문장·표에서 '구분' 대신 쓰는 말
VIEW_LABEL = {"area": "업종", "market": "전통시장", "urban_rural": "동·읍·면", "delivery": "배달앱"}
FILE_LABEL = {**VIEW_LABEL, "urban_rural": "동읍면", "hub_users": "이용자구성", "hub_biz": "업종별소비"}  # 파일 이름용


def josa(word: str, with_batchim: str, without: str) -> str:
    """받침에 맞는 조사: josa('이용자', '과', '와') → '와'."""
    ch = word[-1] if word else ""
    has = "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0
    return with_batchim if has else without


def _long_hub(kind: str, start: str, end: str, target: str | None) -> pd.DataFrame:
    con = public_data.connect()
    where, params = "ym BETWEEN ? AND ?", [start, end]
    if kind == "hub_users":
        if target and target != "전체 업종":
            where += " AND biz_nm = ?"
            params.append(target)
        cat, top = "grp", []
    else:
        if target and target != "전체 이용자":
            where += " AND grp = ?"
            params.append(target)
        # 상위 업종은 기간·대상과 상관없이 전체 데이터 기준으로 고정한다(보고서끼리 빼서 가린 칸을 역산하지 못하게)
        top = [r[0] for r in con.execute(
            f"SELECT biz_nm FROM vw_hub_card GROUP BY biz_nm ORDER BY SUM(amount) DESC LIMIT {TOP_BIZ}").fetchall()]
        cat = "CASE WHEN list_contains(?::VARCHAR[], biz_nm) THEN biz_nm ELSE '기타 업종' END"
    return con.execute(f"""
        SELECT ym, {cat} AS 구분, SUM(amount) AS 결제액, SUM(cnt) AS 건수
        FROM vw_hub_card WHERE {where} GROUP BY ALL ORDER BY ym, 결제액 DESC
    """, ([top] if top else []) + params).df()


def _grid(con, kind: str, start: str, end: str) -> pd.DataFrame:
    """탐나는전 보고서의 '월 × 구분 × 읍면동' 칸. 지역 보고서와 제주 전체 보고서를 모두 이 격자에서 만든다."""
    pre: list = []
    if kind == "area":
        # 상위 업종은 기간·지역과 상관없이 전체 기준으로 고정한다. 보고서마다 바뀌면 두 보고서의
        # '기타 업종' 차이로 가린 칸을 역산할 수 있다.
        top = [r[0] for r in con.execute(
            f"SELECT biz_nm FROM vw_lc_daily GROUP BY biz_nm ORDER BY SUM(amount) DESC LIMIT {TOP_BIZ}").fetchall()]
        cat, pre = "CASE WHEN list_contains(?::VARCHAR[], biz_nm) THEN biz_nm ELSE '기타 업종' END", [top]
    elif kind == "market":
        cat = "COALESCE(NULLIF(TRIM(mrkt_nm), ''), '시장 외')"
    elif kind == "urban_rural":
        cat = "CASE WHEN emd LIKE '%읍' THEN '읍' WHEN emd LIKE '%면' THEN '면' ELSE '동' END"
    elif kind == "delivery":
        cat = "CASE WHEN card_nm = '먹깨비' THEN '먹깨비' ELSE '그 외 결제' END"
    else:
        raise ValueError(f"알 수 없는 보고서: {kind}")
    return con.execute(f"""
        SELECT ym, {cat} AS 구분, COALESCE(emd, '(미상)') AS emd, SUM(amount) AS 결제액, SUM(cnt) AS 건수
        FROM vw_lc_daily WHERE ym BETWEEN ? AND ? GROUP BY ALL ORDER BY ALL
    """, pre + [start, end]).df()


def _lc_report_table(con, kind: str, start: str, end: str, area: str | None):
    """(표, 가린 칸, 1차로 가린 칸). 가림은 전체 격자 기준(grid_mask)."""
    g = _grid(con, kind, start, end)
    masked, primary = grid_mask(g)
    if area:
        df = g[g["emd"] == area].drop(columns="emd")
    else:
        df = g.groupby(["ym", "구분"], as_index=False)[["결제액", "건수"]].sum()
    df = df.sort_values(["ym", "결제액"], ascending=[True, False]).reset_index(drop=True)
    keys = [(r.ym, r.구분, area) for r in df.itertuples(index=False)]
    m = pd.Series([k in masked for k in keys], index=df.index)
    p = pd.Series([k in primary for k in keys], index=df.index)
    return df, m, p


def _applied(df: pd.DataFrame, masked: pd.Series, start: str, end: str) -> pd.DataFrame:
    """비중·전월 대비·순위. 가린 칸에서 나온 값은 가린다.

    - 전월 대비는 바로 앞 달과만 비교한다(앞 달에 결제가 없으면 비우고, 앞 달이 가려졌으면 가림).
    - 순위는 가리지 않은 칸끼리만 매긴다(가린 칸을 넣으면 빠진 순위로 위치가 드러남).
    """
    months = [p.strftime("%Y%m") for p in pd.period_range(pd.Period(start, "M"), pd.Period(end, "M"), freq="M")]
    amt = df.pivot_table(index="ym", columns="구분", values="결제액", aggfunc="sum").reindex(months)
    msk = (pd.Series(masked.values, index=pd.MultiIndex.from_frame(df[["ym", "구분"]]))
           .unstack().reindex(index=months, columns=amt.columns).astype("boolean").fillna(False).astype(bool))
    prev_amt, prev_msk = amt.shift(1), msk.shift(1, fill_value=False)

    out = df[["ym", "구분"]].copy()
    share = df["결제액"] / df.groupby("ym")["결제액"].transform("sum") * 100
    growth, prev_hidden = [], []
    for ym, cat, a in zip(df["ym"], df["구분"], df["결제액"], strict=True):
        p = prev_amt.at[ym, cat]
        growth.append((a / p - 1) * 100 if pd.notna(p) and p > 0 else None)
        prev_hidden.append(bool(prev_msk.at[ym, cat]))
    # 가린 칸과 '기타'류는 순위를 매기지 않는다(가로 표·Word 표와 같은 규칙)
    rank = df["결제액"].where(~masked & ~df["구분"].isin(RESIDUAL)).groupby(df["ym"]).rank(ascending=False, method="min")

    def r1(v):
        return round(float(v), 1) if v is not None and pd.notna(v) and np.isfinite(float(v)) else None

    out["비중(%)"] = pd.Series([r1(v) for v in share], index=df.index, dtype=object)
    out["전월 대비(%)"] = pd.Series([r1(v) for v in growth], index=df.index, dtype=object)
    out["순위"] = pd.Series([int(v) if pd.notna(v) else None for v in rank], index=df.index, dtype=object)
    out.loc[masked, ["비중(%)", "전월 대비(%)", "순위"]] = MASK_SECONDARY
    out.loc[pd.Series(prev_hidden, index=df.index) & ~masked, "전월 대비(%)"] = MASK_SECONDARY
    return out


def _bullets(applied: pd.DataFrame, masked: pd.Series, df: pd.DataFrame,
             hl: tuple[str, str, float] | None, kind: str = "") -> list[str]:
    """숫자는 모두 위 표에서 가져온다(가린 칸은 쓰지 않음). 짧게: '무엇: 값' 꼴."""
    noun = NOUN.get(kind, "구분")
    out: list[str] = []
    last = df["ym"].max()
    ok = ~masked
    cur = df[(df["ym"] == last) & ok & ~df["구분"].isin(RESIDUAL)].sort_values("결제액", ascending=False)
    if not cur.empty:
        top = cur.iloc[0]
        share = applied.loc[top.name, "비중(%)"]
        out.append(f"{_ym(last)} 결제액 1위 {noun}: {top['구분']} (비중 {share}%)")
    if hl:
        out.append(f"가장 크게 변한 달: {_ym(hl[0])} {hl[1]}, 결제액 전월 대비 {hl[2]:+.1f}%")
    first = df["ym"].min()
    if first != last:
        tot = df.groupby("ym")["결제액"].sum()      # 전체 합계: 가린 칸의 합이 10 이상이라 역산 불가
        n = df.groupby("ym")["건수"].sum()
        if tot.get(first, 0) > 0 and n.get(first, 0) >= THRESHOLD and n.get(last, 0) >= THRESHOLD:
            g = (tot[last] / tot[first] - 1) * 100
            out.append(f"전체 결제액: {_ym(first)} → {_ym(last)} {g:+.1f}%")
        share = df["결제액"] / df.groupby("ym")["결제액"].transform("sum") * 100
        both = df.assign(share=share)[ok & df["ym"].isin([first, last])]
        piv = both.pivot_table(index="구분", columns="ym", values="share")
        if first in piv and last in piv:
            diff = (piv[last] - piv[first]).dropna()
            if not diff.empty and round(diff.max(), 1) > 0:
                up = diff.idxmax()
                out.append(f"비중이 가장 늘어난 {noun}: {up} ({diff[up]:+.1f}%p, {_ym(first)} → {_ym(last)})")
    if masked.any():
        out.append(f"10 미만이거나 역산될 수 있는 {int(masked.sum())}개 칸은 '{MASK}'로 가렸습니다.")
    return out


def _highlight(df, applied, masked) -> tuple[str, str, float] | None:
    """가리지 않은 칸 중 전월 대비 변화가 가장 큰 곳 (±20% 이상일 때만)."""
    num = applied[~masked & ~df["구분"].isin(RESIDUAL)].copy()
    num = num[num["전월 대비(%)"].map(lambda v: isinstance(v, (int, float)))]
    if num.empty:
        return None
    big = num.loc[num["전월 대비(%)"].astype(float).abs().idxmax()]
    g = float(big["전월 대비(%)"])
    return (big["ym"], big["구분"], g) if abs(g) >= 20 else None


def _period_share(df: pd.DataFrame, masked: pd.Series | None = None, extra: set | None = None) -> pd.DataFrame:
    """기간 전체 비중. 표에서 한 달이라도 가린 구분은 기간 비중도 가린다(가린 칸이 비중으로 드러나지 않게).

    extra: 함께 가릴 구분(연도별 비중에서 '기간 전체'에서 가린 구분을 똑같이 가릴 때).
    """
    p = df.groupby("구분", as_index=False)[["결제액", "건수"]].sum()
    pm, _ = suppress(p, ["건수"], ["결제액"])
    hidden = is_masked(pm["건수"])
    if masked is not None and masked.any():
        hidden |= p["구분"].isin(set(df.loc[masked.values, "구분"]))
    if extra:
        hidden |= p["구분"].isin(extra)
    if hidden.sum() == 1 and (~hidden).any():              # 하나만 가리면 100%에서 빼서 드러나므로 하나 더
        hidden.loc[p.loc[~hidden, "결제액"].idxmin()] = True
    p["비중(%)"] = (p["결제액"] / p["결제액"].sum() * 100).round(1).astype(object)
    p.loc[hidden, "비중(%)"] = MASK_SECONDARY
    # 큰 순서, '기타'류는 맨 끝
    order = p.assign(_r=p["구분"].isin(RESIDUAL)).sort_values(["_r", "결제액"], ascending=[True, False])
    return order[["구분", "비중(%)"]]


def _year_share(df: pd.DataFrame, masked: pd.Series, period_hidden: set | None = None) -> pd.DataFrame:
    """해마다의 비중. 기간 비중과 같은 가림 규칙을 해마다 적용하고, '기간 전체'에서 가린 구분은 해마다도 가린다."""
    out = []
    for y, g in df.groupby(df["ym"].str[:4]):
        ps = _period_share(g, masked.loc[g.index], period_hidden)
        out.append(ps.assign(year=y))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["year", "구분", "비중(%)"])


def _ym(ym: str) -> str:
    return f"{ym[:4]}년 {int(ym[4:])}월"


def build_report(con, kind: str, start: str, end: str, area: str | None = None) -> ReportResult:
    if start > end:
        start, end = end, start
    lc_area = None if area in (None, "", ALL) else area
    if kind in HUB_KINDS:
        df = _long_hub(kind, start, end, area).reset_index(drop=True)
    else:
        df, m, p = _lc_report_table(con, kind, start, end, lc_area)
    title = REPORTS[kind]
    if kind in HUB_KINDS:
        if area and not area.startswith("전체"):
            title += f" — {area}"
    else:
        title += f" — {area if area and area != ALL else ALL}"
    if df.empty:
        return ReportResult(kind, title, (start, end), df, df, ["선택한 조건에 맞는 결제가 없습니다."],
                            all_masked=True, source=public_data.SOURCE if kind in HUB_KINDS else LC_SOURCE)
    if kind in HUB_KINDS:
        masked_df, rep = suppress(df, ["건수"], ["결제액"], group_cols=["ym"])
    else:
        masked_df, rep = apply_mask(df, ["건수"], ["결제액"], m, p)
    masked = is_masked(masked_df["건수"])
    applied = _applied(df, masked, start, end)
    hl = _highlight(df, applied, masked)
    ps = _period_share(df, masked)
    ps_hidden = set(ps.loc[is_masked(ps["비중(%)"]), "구분"])
    return ReportResult(kind, title, (start, end), masked_df, applied, _bullets(applied, masked, df, hl, kind), rep.notes,
                        all_masked=not rep.ok, period_share=ps, highlight=hl,
                        source=public_data.SOURCE if kind in HUB_KINDS else LC_SOURCE,
                        year_share=_year_share(df, masked, ps_hidden))


# ---------------------------------------------------------------------------
# 보기 좋은 표: 줄 = 구분(기간 비중이 큰 순서, '기타'류는 맨 아래), 칸 = 달 또는 해
def _ylabel(ym: str) -> str:
    return f"{ym[2:4]}.{ym[4:]}"


def _cell(v):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "-"
    return v


def _row_order(r: ReportResult) -> list[str]:
    """순위 있는 구분(큰 순서) → 가린 구분 → '기타'류. 가린 구분을 결제액 순서 사이에 두면 위치로 비중 범위가 드러난다."""
    ps = r.period_share
    if ps is None:
        cats = list(dict.fromkeys(r.applied["구분"]))
        return [c for c in cats if c not in RESIDUAL] + [c for c in cats if c in RESIDUAL]
    hid = set(ps.loc[is_masked(ps["비중(%)"]), "구분"])
    cats = list(ps["구분"])
    shown = [c for c in cats if c not in RESIDUAL and c not in hid]
    hidden = sorted(c for c in cats if c not in RESIDUAL and c in hid)      # 가나다 순(크기 순서를 드러내지 않음)
    return shown + hidden + [c for c in cats if c in RESIDUAL]


def _ranks(r: ReportResult, order: list[str]) -> dict:
    """기간 전체 비중 순위('기타'류와 가린 구분은 순위 없음)."""
    ps = r.period_share.set_index("구분")["비중(%)"] if r.period_share is not None else pd.Series(dtype=object)
    ok = [c for c in order if c not in RESIDUAL and not isinstance(ps.get(c), str) and ps.get(c) is not None]
    return {c: i for i, c in enumerate(ok, 1)}


def wide_table(r: ReportResult, value: str = "비중(%)") -> pd.DataFrame:
    """월별 가로 표. value: '비중(%)' 또는 '전월 대비(%)'. 가린 칸은 '비공개', 값 없음은 '-'."""
    order = _row_order(r)
    months = list(dict.fromkeys(r.applied["ym"]))
    a = r.applied.set_index(["구분", "ym"])[value]
    rank = _ranks(r, order)
    ps = r.period_share.set_index("구분")["비중(%)"] if r.period_share is not None else {}
    rows = []
    for c in order:
        row = {"순위": rank.get(c, "-"), NOUN.get(r.kind, "구분"): c}
        if value == "비중(%)":
            row["기간 전체"] = _cell(ps.get(c)) if len(ps) else "-"
        for m in months:
            row[_ylabel(m)] = _cell(a.get((c, m)))
        rows.append(row)
    return pd.DataFrame(rows)


def year_months(r: ReportResult) -> dict[str, list[int]]:
    """해마다 보고서 기간에 든 달(1~12)."""
    out: dict[str, list[int]] = {}
    for m in dict.fromkeys(r.applied["ym"]):
        out.setdefault(m[:4], []).append(int(m[4:]))
    return {y: sorted(v) for y, v in out.items()}


def _year_label(y: str, ms: list[int]) -> str:
    """'2024년'(1~12월 모두) 또는 '2023년(11~12월)'처럼 든 달을 함께 적는다."""
    if ms == list(range(1, 13)):
        return f"{y}년"
    return f"{y}년({ms[0]}월)" if len(ms) == 1 else f"{y}년({ms[0]}~{ms[-1]}월)"


def yearly_table(r: ReportResult) -> pd.DataFrame:
    """해마다의 비중(%)과 작년 대비(%p). 가림 규칙은 기간 비중과 같다(build_report에서 계산해 둔 r.year_share).

    작년 대비는 두 해에 '같은 달'이 들어 있을 때만 계산한다(예: 23년 11~12월과 24년 1~2월은 계절이 달라 비교하지 않음).
    """
    order = _row_order(r)
    ys = r.year_share if r.year_share is not None else pd.DataFrame(columns=["year", "구분", "비중(%)"])
    years = sorted(set(ys["year"]))
    ym = year_months(r)
    v = ys.set_index(["구분", "year"])["비중(%)"]
    rank = _ranks(r, order)
    rows = []
    for c in order:
        row = {"순위": rank.get(c, "-"), NOUN.get(r.kind, "구분"): c}
        for i, y in enumerate(years):
            cur = _cell(v.get((c, y)))
            row[_year_label(y, ym.get(y, []))] = cur
            if i and ym.get(y) == ym.get(years[i - 1]):
                prv = _cell(v.get((c, years[i - 1])))
                if isinstance(cur, str) or isinstance(prv, str):
                    row[f"{y} 작년 대비(%p)"] = MASK_SECONDARY if MASK_SECONDARY in (cur, prv) else "-"
                else:
                    row[f"{y} 작년 대비(%p)"] = round(float(cur) - float(prv), 1)
        rows.append(row)
    return pd.DataFrame(rows)
