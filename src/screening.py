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


def load_config(path: Path = CONFIG) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@dataclass
class ScreeningResult:
    candidates: pd.DataFrame    # 확인이 필요한 구역 (이유 포함)
    explained: pd.DataFrame     # 늘었지만 관광 수요로 설명되는 구역
    steps: list[str]            # 실행 과정 (화면의 "어떻게 골랐나")


def compare_with_card(con, cfg: dict) -> pd.DataFrame:
    c = cfg["compare_with_card"]
    k = int(c["baseline_months"])
    return con.execute(f"""
        WITH lc AS (SELECT ym, city, bjd, biz_cd, SUM(amount) a FROM vw_lc_monthly_area GROUP BY ALL),
        bc AS (SELECT ym, bjd, biz_cd, any_value(biz_nm) biz_nm, SUM(amount) b, SUM(tourist_amount) tr
               FROM vw_bc_monthly_area GROUP BY ym, bjd, biz_cd),
        j AS (SELECT lc.*, bc.biz_nm, bc.b, bc.tr FROM lc JOIN bc USING (ym, bjd, biz_cd)),
        w AS (SELECT *, median(a) OVER win ma, median(b) OVER win mb, median(tr) OVER win mt, count(*) OVER win n
              FROM j WINDOW win AS (PARTITION BY bjd, biz_cd ORDER BY ym
                                    ROWS BETWEEN {k} PRECEDING AND 1 PRECEDING)),
        g AS (SELECT *, ln(a / ma) glc, ln(b / mb) gbc, ln(greatest(tr, 1) / greatest(mt, 1)) gtr
              FROM w WHERE n >= 3 AND ma > 0 AND mb > 0),
        z AS (SELECT *, (glc - gbc - median(glc - gbc) OVER (PARTITION BY ym))
                        / NULLIF(1.4826 * mad(glc - gbc) OVER (PARTITION BY ym), 0) rz FROM g)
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
        day AS (SELECT d, zip_code, any_value(emd) emd, biz_nm, SUM(amount) a, SUM(cnt) c
                FROM scope GROUP BY d, zip_code, biz_nm),
        cal AS (SELECT * FROM (SELECT DISTINCT d FROM vw_lc_daily)
                CROSS JOIN (SELECT DISTINCT zip_code, emd, biz_nm FROM day)),
        filled AS (SELECT cal.d, cal.zip_code, cal.emd, cal.biz_nm, COALESCE(a, 0) a, COALESCE(c, 0) c
                   FROM cal LEFT JOIN day USING (d, zip_code, biz_nm)),
        w AS (SELECT *, avg(a) OVER p ma, sum(a) OVER p sa, sum(c) OVER p sc, count(*) OVER p n FROM filled
              WINDOW p AS (PARTITION BY zip_code, biz_nm ORDER BY d ROWS BETWEEN {k} PRECEDING AND 1 PRECEDING)),
        f AS (SELECT *, a / NULLIF(ma, 0) r, (a / NULLIF(c, 0)) / NULLIF(sa / NULLIF(sc, 0), 0) ur
              FROM w WHERE n >= {k})
        SELECT zip_code, emd, biz_nm,
               count(*) FILTER (WHERE {flag}) AS n_days,
               min(d) FILTER (WHERE {flag}) AS start, max(d) FILTER (WHERE {flag}) AS "end",
               max(r) FILTER (WHERE {flag}) AS max_ratio, max(ur) FILTER (WHERE {flag}) AS max_unit
        FROM f GROUP BY ALL HAVING n_days >= 3 ORDER BY n_days DESC
    """).df()


def channel_shift(con, emd: str, biz_nm: str, start, end, days: int = 28, zip_code: str | None = None
                  ) -> tuple[str, float]:
    """기간 중 매입사 비중이 직전 기간보다 가장 많이 늘어난 매입사와 그 폭(%p)."""
    where = "emd = ? AND biz_nm = ?" + (" AND zip_code = ?" if zip_code else "")
    params = [emd, biz_nm] + ([zip_code] if zip_code else [])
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


def _month_range(ym: str) -> tuple[str, str]:
    s = pd.Timestamp(f"{ym[:4]}-{ym[4:]}-01")
    return s.strftime("%Y-%m-%d"), (s + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")


def run(con, cfg: dict | None = None) -> ScreeningResult:
    cfg = cfg or load_config()
    pp_cut = float(cfg["check_daily"]["channel_shift_pp"])
    steps, rows = [], []

    m = compare_with_card(con, cfg)
    flagged, explained = m[~m["tourism"]], m[m["tourism"]]
    steps.append(f"④ 일반 카드와 비교: 탐나는전만 유독 늘어난 구역 {len(m)}곳 → "
                 f"관광 수요로 설명되는 {len(explained)}곳을 빼고 {len(flagged)}곳 남김")
    biz_map = dict(con.execute(
        "SELECT bc_biz_cd, any_value(lc_biz_nm) FROM crosswalk_biz WHERE bc_biz_cd IS NOT NULL GROUP BY 1").fetchall())
    for r in flagged.itertuples():
        s, e = _month_range(r.ym)
        lc_biz = biz_map.get(r.biz_cd, r.biz_nm)
        card, pp = channel_shift(con, r.bjd, lc_biz, s, e)
        reason = (f"탐나는전 평소 대비 {r.lc_x:.1f}배, 일반 카드 {r.bc_x:.1f}배, "
                  f"관광객 소비 {r.tour_x:.1f}배")
        if pp >= pp_cut:
            reason += f", {card} 결제 비중 {pp:+.0f}%p"
        rows.append({"구분": "일반 카드와 비교", "읍면동": r.bjd, "업종": lc_biz,
                     "기간": f"{r.ym[:4]}.{r.ym[4:]}", "이유": reason, "점수": round(float(r.rz), 1)})

    d = check_daily(con, cfg)
    steps.append(f"⑤ 일별 이상 확인: 일반 카드에 없는 업종에서 평소와 다른 날이 3일 이상인 곳 {len(d)}곳")
    for r in d.itertuples():
        card, pp = channel_shift(con, r.emd, r.biz_nm, r.start, r.end, zip_code=r.zip_code)
        parts = []
        if r.max_ratio and r.max_ratio > float(cfg["check_daily"]["spike_ratio"]):
            parts.append(f"하루 결제액 평소 대비 최대 {r.max_ratio:.1f}배")
        if r.max_unit and r.max_unit > float(cfg["check_daily"].get("unit_price_ratio", 2.5)):
            parts.append(f"건당 단가 평소 대비 최대 {r.max_unit:.1f}배")
        if pp >= pp_cut:
            parts.append(f"{card} 결제 비중 {pp:+.0f}%p")
        parts.append(f"이상한 날 {r.n_days}일 · 일반 카드 비교 불가 업종")
        rows.append({"구분": "일별 이상", "읍면동": r.emd, "업종": r.biz_nm,
                     "기간": f"{pd.Timestamp(r.start):%Y.%m.%d}~{pd.Timestamp(r.end):%m.%d}",
                     "이유": ", ".join(parts), "점수": float(r.n_days)})

    cand = pd.DataFrame(rows, columns=["구분", "읍면동", "업종", "기간", "이유", "점수"])
    limit = int(cfg["checker"]["max_candidates"])
    if len(cand) > limit:
        steps.append(f"후보가 {len(cand)}곳이라 점수 상위 {limit}곳만 보여 줍니다.")
        cand = cand.sort_values("점수", ascending=False).head(limit)
    if cand.empty:
        steps.append("확인이 필요한 구역이 없습니다.")
    exp = pd.DataFrame({
        "읍면동": explained["bjd"], "업종": explained["biz_nm"],
        "기간": explained["ym"].str[:4] + "." + explained["ym"].str[4:],
        "이유": [f"탐나는전 {a:.1f}배, 관광객 소비 {t:.1f}배 — 관광 수요로 설명 가능"
               for a, t in zip(explained["lc_x"], explained["tour_x"])]})
    return ScreeningResult(cand.reset_index(drop=True), exp.reset_index(drop=True), steps)
