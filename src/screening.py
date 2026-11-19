"""급증 구역 확인 (도구 ④ 일반 카드와 비교, ⑤ 일별 이상 확인).

"적발"이 아니라 "확인이 필요한 구역"을 고른다. 모든 구역에 이유를 붙인다.

④ 일반 카드와 비교 (월 × 법정동 × 업종)
   탐나는전 증가 g_LC = ln(이번 달 ÷ 직전 6개월 중앙값), 비씨카드 g_BC도 같은 방식.
   d = g_LC − g_BC 의 그달 전체 구역 기준 robust Z > 3 이고, 탐나는전 자체가 1.5배 이상 늘어난 구역.
   같은 구역 관광객 이용액 증가가 탐나는전 증가의 절반 이상이면 "관광 수요로 설명 가능"으로 따로 둔다.
⑤ 일별 이상 확인 (우편번호 × 업종 × 일) — 일반 카드에 없는 업종(귀금속점 등) 전체
   그날 결제액 ÷ 직전 28일 평균 > 5배, 또는 건당 단가 ÷ 직전 28일 단가 > 2.5배 (그날 30만 원 이상)
   이런 날이 3일 이상이면 후보. 후보마다 결제 채널(매입사) 비중이 직전 28일과 얼마나 달라졌는지 덧붙인다.
기준값은 config/detector.yaml.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

CONFIG = Path(__file__).resolve().parents[1] / "config" / "detector.yaml"


ALL_REGION = "제주 전체"   # reports.ALL과 같은 값(순환 import를 피해 따로 둔다)
MIN_DAYS = 3    # 일별 이상: 평소와 다른 날이 이만큼 있어야 후보


def load_config(path: Path = CONFIG) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@dataclass
class ScreeningResult:
    candidates: pd.DataFrame    # 확인이 필요한 구역 (이유 포함)
    explained: pd.DataFrame     # 늘었지만 관광 수요로 설명되는 구역
    steps: list[str]            # 실행 과정 (화면의 "어떻게 골랐나")
    skipped: list[str]          # 데이터가 부족해 하지 못한 단계 (있으면 "없음"이 아니라 "판단 불가")


def compare_with_card(con, cfg: dict) -> pd.DataFrame:
    c = cfg["compare_with_card"]
    k = int(c["baseline_months"])
    return con.execute(f"""
        WITH lc AS (SELECT ym, city, bjd, biz_cd, SUM(amount) a FROM vw_lc_monthly_area GROUP BY ALL),
        bc AS (SELECT ym, bjd, biz_cd, any_value(biz_nm) biz_nm, SUM(amount) b, SUM(tourist_amount) tr
               FROM vw_bc_monthly_area GROUP BY ym, bjd, biz_cd),
        j AS (SELECT lc.*, bc.biz_nm, bc.b, bc.tr,
                     CAST(substr(ym, 1, 4) AS INT) * 12 + CAST(substr(ym, 5, 2) AS INT) AS mi
              FROM lc JOIN bc USING (ym, bjd, biz_cd) WHERE lc.a > 0 AND bc.b > 0),
        -- 직전 {k}개월(달력 기준). 빠진 달이 있어도 기준 기간이 넓어지지 않는다.
        w AS (SELECT *, median(a) OVER win ma, median(b) OVER win mb, median(tr) OVER win mt, count(*) OVER win n
              FROM j WINDOW win AS (PARTITION BY bjd, biz_cd ORDER BY mi
                                    RANGE BETWEEN {k} PRECEDING AND 1 PRECEDING)),
        g AS (SELECT *, ln(a / ma) glc, ln(b / mb) gbc, ln(greatest(tr, 1) / greatest(mt, 1)) gtr
              FROM w WHERE n >= 3 AND ma > 0 AND mb > 0),
        z0 AS (SELECT *, glc - gbc dd, median(glc - gbc) OVER (PARTITION BY ym) med,
                      mad(glc - gbc) OVER (PARTITION BY ym) md FROM g),
        -- 비교군이 모두 같은 값이면 MAD가 0이 되어 점수를 못 낸다. 그때는 '중앙값보다 탐나는전이 1.5배 이상 더 늘었는가'로 본다
        z AS (SELECT *, CASE WHEN md IS NULL OR md = 0
                             THEN CASE WHEN dd - med >= ln({float(c.get('min_lc_ratio', 1.5))}) THEN 99.0 ELSE 0.0 END
                             ELSE (dd - med) / (1.4826 * md) END rz FROM z0)
        SELECT ym, city, bjd, biz_cd, biz_nm, exp(glc) lc_x, exp(gbc) bc_x, exp(gtr) tour_x, rz,
               gtr >= {float(c['tourism_explain_ratio'])} * glc AS tourism
        FROM z
        WHERE rz > {float(c['robust_z_threshold'])} AND exp(glc) >= {float(c.get('min_lc_ratio', 1.5))}
        ORDER BY rz DESC
    """).df()


def check_daily(con, cfg: dict) -> pd.DataFrame:
    c = cfg["check_daily"]
    k, mn = int(c["baseline_days"]), float(c["min_daily_amount"])
    spike, unit = float(c["spike_ratio"]), float(c.get("unit_price_ratio", 2.5))
    flag = f"a >= {mn} AND (r > {spike} OR ur > {unit})"
    return con.execute(f"""
        WITH scope AS (SELECT * FROM vw_lc_daily
                       WHERE biz_nm IN (SELECT lc_biz_nm FROM crosswalk_biz WHERE bc_biz_cd IS NULL)
                          OR biz_nm NOT IN (SELECT lc_biz_nm FROM crosswalk_biz)),
        -- 우편번호 하나가 여러 읍면동에 걸칠 수 있으므로 (우편번호, 업종) 단위로 보고, 읍면동은 마지막에 붙인다
        names AS (SELECT zip_code, biz_nm, mode(emd) emd FROM scope GROUP BY ALL),
        day AS (SELECT d, zip_code, biz_nm, SUM(amount) a, SUM(cnt) c FROM scope GROUP BY ALL),
        cal AS (SELECT * FROM (SELECT DISTINCT d FROM vw_lc_daily)
                CROSS JOIN (SELECT DISTINCT zip_code, biz_nm FROM day)),
        filled AS (SELECT cal.d, cal.zip_code, n.emd, cal.biz_nm, COALESCE(a, 0) a, COALESCE(c, 0) c
                   FROM cal LEFT JOIN day USING (d, zip_code, biz_nm) JOIN names n USING (zip_code, biz_nm)),
        w AS (SELECT *, avg(a) OVER p ma, sum(a) OVER p sa, sum(c) OVER p sc, count(*) OVER p n FROM filled
              WINDOW p AS (PARTITION BY zip_code, biz_nm ORDER BY d ROWS BETWEEN {k} PRECEDING AND 1 PRECEDING)),
        f AS (SELECT *, a / NULLIF(ma, 0) r, (a / NULLIF(c, 0)) / NULLIF(sa / NULLIF(sc, 0), 0) ur
              FROM w WHERE n >= {k})
        SELECT zip_code, emd, biz_nm,
               count(*) FILTER (WHERE {flag}) AS n_days,
               min(d) FILTER (WHERE {flag}) AS start, max(d) FILTER (WHERE {flag}) AS "end",
               list(d ORDER BY d) FILTER (WHERE {flag}) AS days,
               max(r) FILTER (WHERE {flag}) AS max_ratio, max(ur) FILTER (WHERE {flag}) AS max_unit
        FROM f GROUP BY ALL HAVING n_days >= {MIN_DAYS} ORDER BY n_days DESC
    """).df()


def channel_shift(con, emds: list[str], bizs: list[str], start, end, days: int = 28,
                  zip_code: str | None = None) -> tuple[str, float]:
    """기간 중 매입사 비중이 직전 기간보다 가장 많이 늘어난 매입사와 그 폭(%p)."""
    if not emds or not bizs:
        return "", 0.0
    where = (f"emd IN ({', '.join('?' * len(emds))}) AND biz_nm IN ({', '.join('?' * len(bizs))})"
             + (" AND zip_code = ?" if zip_code else ""))
    params = [*emds, *bizs] + ([zip_code] if zip_code else [])
    df = con.execute(f"""
        SELECT card_nm,
               SUM(amount) FILTER (WHERE d BETWEEN ?::DATE AND ?::DATE) cur,
               SUM(amount) FILTER (WHERE d BETWEEN ?::DATE - {days} AND ?::DATE - 1) prev
        FROM vw_lc_daily WHERE {where} GROUP BY card_nm
    """, [start, end, start, start, *params]).df().fillna(0)
    if df.empty or df["cur"].sum() == 0 or df["prev"].sum() == 0:
        return "", 0.0
    df["pp"] = (df["cur"] / df["cur"].sum() - df["prev"] / df["prev"].sum()) * 100
    top = df.loc[df["pp"].idxmax()]
    return str(top["card_nm"]), float(top["pp"])


def daily_series(con, emds: list[str], bizs: list[str], start, end, zip_code: str | None = None,
                 pad_days: int = 42) -> pd.DataFrame:
    """후보 구역의 일별 결제액(앞뒤 pad_days일 포함). 화면 확인용(센터 밖 반출 불가)."""
    zip_code = zip_code if isinstance(zip_code, str) and zip_code else None   # 표에서 None은 NaN이 됨
    where = (f"emd IN ({', '.join('?' * len(emds))}) AND biz_nm IN ({', '.join('?' * len(bizs))})"
             + (" AND zip_code = ?" if zip_code else ""))
    params = [*emds, *bizs] + ([zip_code] if zip_code else [])
    return con.execute(f"""
        SELECT d, SUM(amount) AS amount,
               d BETWEEN ?::DATE AND ?::DATE AS in_period
        FROM vw_lc_daily
        WHERE {where} AND d BETWEEN ?::DATE - {pad_days} AND ?::DATE + {pad_days // 2}
        GROUP BY d ORDER BY d
    """, [start, end, *params, start, end]).df()


def _month_range(ym: str) -> tuple[str, str]:
    s = pd.Timestamp(f"{ym[:4]}-{ym[4:]}-01")
    return s.strftime("%Y-%m-%d"), (s + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")


def run(con, cfg: dict | None = None) -> ScreeningResult:
    cfg = cfg or load_config()
    pp_cut = float(cfg["check_daily"]["channel_shift_pp"])
    steps, rows = [], []

    q1 = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    n_months = q1("SELECT count(DISTINCT ym) FROM vw_lc_daily")
    n_days = q1("SELECT count(DISTINCT d) FROM vw_lc_daily")
    n_bc_months = q1("SELECT count(DISTINCT ym) FROM vw_bc_monthly_area")
    # 두 데이터가 '같은 달'에 함께 있어야 비교할 수 있다(개월 수만 같아서는 안 됨)
    n_common = q1("SELECT count(*) FROM (SELECT DISTINCT ym FROM vw_lc_daily "
                  "INTERSECT SELECT DISTINCT ym FROM vw_bc_monthly_area)")
    k_m, k_d = int(cfg["compare_with_card"]["baseline_months"]), int(cfg["check_daily"]["baseline_days"])
    skipped: list[str] = []

    if n_bc_months == 0:
        skipped.append("카드 이용 현황(1-08) 파일이 없어 '일반 카드와 비교'를 하지 못했습니다.")
        m = pd.DataFrame(columns=["ym", "bjd", "biz_cd", "biz_nm", "lc_x", "bc_x", "tour_x", "rz", "tourism"])
    elif n_common < k_m + 1:
        skipped.append(f"'일반 카드와 비교'에는 두 데이터가 같은 달에 함께 있는 기간이 {k_m + 1}개월 이상 필요합니다 "
                       f"(지금 겹치는 달 {n_common}개 — 탐나는전 {n_months}개월, 카드 {n_bc_months}개월).")
        m = pd.DataFrame(columns=["ym", "bjd", "biz_cd", "biz_nm", "lc_x", "bc_x", "tour_x", "rz", "tourism"])
    else:
        m = compare_with_card(con, cfg)
    flagged, explained = m[~m["tourism"].astype(bool)], m[m["tourism"].astype(bool)]
    steps.append(f"④ 일반 카드와 비교: 탐나는전만 유독 늘어난 구역 {len(m)}곳 → "
                 f"관광 수요로 설명되는 {len(explained)}곳을 빼고 {len(flagged)}곳 남김")
    for r in flagged.itertuples():
        s, e = _month_range(r.ym)
        emds = [x[0] for x in con.execute("SELECT emd FROM crosswalk_region WHERE bjd = ?", [r.bjd]).fetchall()]
        bizs = [x[0] for x in con.execute("SELECT lc_biz_nm FROM crosswalk_biz WHERE bc_biz_cd = ?",
                                          [r.biz_cd]).fetchall()]
        card, pp = channel_shift(con, emds, bizs, s, e)
        reason = (f"탐나는전 평소 대비 {r.lc_x:.1f}배, 일반 카드 {r.bc_x:.1f}배, "
                  f"관광객 소비 {r.tour_x:.1f}배")
        chips = [f"탐나는전 {r.lc_x:.1f}배", f"일반 카드 {r.bc_x:.1f}배", f"관광객 소비 {r.tour_x:.1f}배"]
        if pp >= pp_cut:
            reason += f", {card} 결제 비중 {pp:+.0f}%p"
            chips.append(f"{card} 결제 비중 {pp:+.0f}%p")
        biz_label = ", ".join(bizs) if bizs else r.biz_nm   # 이용자에게 익숙한 탐나는전 업종명
        summary = (f"{int(r.ym[4:])}월 탐나는전 결제가 평소의 {r.lc_x:.1f}배로 늘었지만, 같은 동네·업종의 "
                   f"일반 카드는 {r.bc_x:.1f}배, 관광객 소비는 {r.tour_x:.1f}배에 그쳤습니다.")
        if pp >= pp_cut:
            summary += f" {card} 결제 비중도 {pp:+.0f}%p 바뀌었습니다."
        rows.append({"구분": "일반 카드와 비교", "읍면동": r.bjd, "업종": biz_label, "요약": summary,
                     "기간": f"{r.ym[:4]}.{r.ym[4:]}", "이유": reason, "근거": chips, "점수": round(float(r.rz), 1),
                     "q_emds": emds, "q_bizs": bizs, "q_zip": None, "q_start": s, "q_end": e, "q_days": None})

    if n_days < k_d + 3:
        skipped.append(f"'일별 이상 확인'에는 {k_d + 3}일 이상의 탐나는전 데이터가 필요합니다(지금 {n_days}일).")
        d = pd.DataFrame(columns=["zip_code", "emd", "biz_nm", "n_days", "start", "end", "days", "max_ratio",
                                  "max_unit"])
    else:
        d = check_daily(con, cfg)
    steps.append(f"⑤ 일별 이상 확인: 일반 카드에 없는 업종에서 평소와 다른 날이 3일 이상인 곳 {len(d)}곳")
    for r in d.itertuples():
        card, pp = channel_shift(con, [r.emd], [r.biz_nm], r.start, r.end, zip_code=r.zip_code)
        parts = []
        if r.max_ratio and r.max_ratio > float(cfg["check_daily"]["spike_ratio"]):
            parts.append(f"하루 결제액 평소 대비 최대 {r.max_ratio:.1f}배")
        if r.max_unit and r.max_unit > float(cfg["check_daily"].get("unit_price_ratio", 2.5)):
            parts.append(f"건당 단가 평소 대비 최대 {r.max_unit:.1f}배")
        if pp >= pp_cut:
            parts.append(f"{card} 결제 비중 {pp:+.0f}%p")
        parts.insert(0, f"평소와 다른 날 {r.n_days}일")
        chips = [p.replace("평소 대비 ", "") for p in parts]
        parts.append("일반 카드 비교 불가 업종")
        what = [p for p in parts[1:] if "결제 비중" not in p and "비교 불가" not in p]
        summary = (f"{pd.Timestamp(r.start):%m.%d}~{pd.Timestamp(r.end):%m.%d} 사이 평소와 다른 날이 {r.n_days}일 있었습니다"
                   + (f"({', '.join(what)})" if what else "") + ". 이 업종은 일반 카드 자료가 없어 날마다 따로 확인했습니다.")
        rows.append({"구분": "일별 이상", "읍면동": r.emd, "업종": r.biz_nm, "요약": summary,
                     "기간": f"{pd.Timestamp(r.start):%Y.%m.%d}~{pd.Timestamp(r.end):%m.%d}",
                     "이유": ", ".join(parts), "근거": chips, "점수": float(r.n_days),
                     "q_emds": [r.emd], "q_bizs": [r.biz_nm], "q_zip": r.zip_code,
                     "q_start": str(pd.Timestamp(r.start).date()), "q_end": str(pd.Timestamp(r.end).date()),
                     "q_days": [str(pd.Timestamp(x).date()) for x in r.days]})

    cand = pd.DataFrame(rows, columns=["구분", "읍면동", "업종", "요약", "기간", "이유", "근거", "점수",
                                       "q_emds", "q_bizs", "q_zip", "q_start", "q_end", "q_days"])
    limit = int(cfg["checker"]["max_candidates"])
    if len(cand) > limit:   # 점수 척도가 종류마다 달라 종류별로 상위 절반씩 남긴다
        steps.append(f"후보가 {len(cand)}곳이라 종류별 점수 상위 {limit}곳만 보여 줍니다.")
        cand = (cand.sort_values("점수", ascending=False).groupby("구분", sort=False)
                .head(max(1, limit // 2)).head(limit))
    steps.extend(skipped)
    exp = pd.DataFrame({
        "읍면동": explained["bjd"], "업종": explained["biz_nm"],
        "기간": explained["ym"].str[:4] + "." + explained["ym"].str[4:],
        "이유": [f"탐나는전 {a:.1f}배, 관광객 소비 {t:.1f}배 — 관광 수요로 설명 가능"
               for a, t in zip(explained["lc_x"], explained["tour_x"], strict=True)]})
    return ScreeningResult(cand.reset_index(drop=True), exp.reset_index(drop=True), steps, skipped)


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
            return sum(lo <= pd.Timestamp(d) <= hi for d in days) >= MIN_DAYS
        return pd.Timestamp(r["q_start"]) <= hi and pd.Timestamp(r["q_end"]) >= lo
    ok = df.apply(inside, axis=1)
    if region and region != ALL_REGION:
        ok &= df.apply(lambda r: r["읍면동"] == region or region in (r["q_emds"] or []), axis=1)
    return df[ok]
