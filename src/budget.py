"""적립 예산 소진 계산 (도구 ⑥).

이용자가 넣는 값: 연간(총) 예산, 적립 시작일, 기준일, 적립률.
1. 이미 쓴 예산 = 적립 시작일 ~ 기준일 실제 결제액 × 적립률 (데이터에서 계산)
   남은 예산 = 총 예산 − 이미 쓴 예산
2. 앞으로의 결제액 = 기준일까지의 데이터에서 '1년 전 같은 요일'(364일 전)의 결제액 × 작년 대비 증감
   - 요일·명절 흐름이 그대로 반영된다.
   - 작년 대비 증감: 기준일 직전 8주 합계 ÷ 1년 전 같은 8주 합계 → '보통'
     최근 12주 주별 증감의 하위 20%·상위 80% → '느림'·'빠름'
   - 1년치가 안 되면 증감을 알 수 없으므로 '보통'(작년 흐름 그대로)만 내고 범위는 내지 않는다.
3. 남은 예산이 0 이하가 되는 첫날 = 소진 예상일.
4. 기준일 뒤의 실제 데이터가 있으면 실제 소진일도 계산해 예측과 비교한다(검증).

넣지 않은 것(근거 데이터 없음): 1인 월 한도, 적립 대상 가맹점 조건, 적립률 변경으로 결제가 줄어드는 효과.
→ 실제 적립액은 이 계산보다 적을 수 있고, 그러면 실제 소진은 더 늦어진다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

POLICY = Path(__file__).resolve().parents[1] / "config" / "policy_history.csv"
HORIZON_DAYS = 730
SCENARIOS = ("빠름", "보통", "느림")
# 기본값 (화면·에이전트 공통) — 2024년 보도 기준 연간 예산 154억 원, 적립률 10%
DEFAULT_BUDGET_EOK = 154.0
DEFAULT_RATE_PCT = 10.0
DEFAULT_AS_OF = date(2024, 6, 30)   # 상반기 말 → 하반기 소진일을 실제(2024.12.12 적립 중단)와 비교
DEFAULT_RATES = (0.05, 0.07, 0.10)  # 적립률별 비교에 늘 넣는 값


def default_as_of(d_min: date, d_max: date) -> date:
    return DEFAULT_AS_OF if d_min <= DEFAULT_AS_OF <= d_max else d_max


@dataclass
class BudgetResult:
    start: date
    as_of: date
    budget: float              # 원
    used: float                # 원 (적립 시작일 ~ 기준일)
    remaining: float           # 원 (기준일 기준)
    rate: float                # 0.10 = 10%
    growth: dict[str, float]   # 시나리오별 작년 대비 배수
    dates: dict[str, date | None]   # 시나리오별 소진 예상일 (기간 안에 소진되지 않으면 None)
    curve: pd.DataFrame        # d, 구분, 남은 예산(억 원)
    actual_date: date | None = None      # 데이터로 본 실제 소진일 (기준일 뒤 데이터가 있을 때)
    actual_reached_end: bool = False     # 데이터 끝까지 소진되지 않았는지
    notes: list[str] = field(default_factory=list)
    already: date | None = None          # 기준일 전에 이미 예산을 다 쓴 날(데이터 기준)

    @property
    def has_range(self) -> bool:
        return "빠름" in self.dates

    @property
    def caution(self) -> str | None:
        """데이터가 모자라 소진일을 믿기 어려운 이유. 요약 카드·보고서 첫 줄에 '참고용'으로 붙인다.
        (아래쪽 안내문에만 적으면, 요약 카드만 보는 사람은 날짜를 그대로 믿는다 — 2차 블라인드 테스트)"""
        if self.already:
            return None
        if any("사용액은 0으로" in n for n in self.notes):
            return "적립 시작일부터 데이터가 없는 기간의 사용액을 0으로 계산해 실제보다 늦게 나옵니다"
        if _short(self):
            return "데이터가 1년이 안 되어 최근 4주 흐름만으로 계산했습니다"
        return None


def daily_totals(con) -> pd.Series:
    df = con.execute("SELECT d, SUM(amount) AS a FROM vw_lc_daily GROUP BY d ORDER BY d").df()
    s = pd.Series(df["a"].astype(float).values, index=pd.to_datetime(df["d"]))
    return s.asfreq("D", fill_value=0.0)


def policy_events(path: Path = POLICY) -> pd.DataFrame:
    try:
        return pd.read_csv(path, parse_dates=["date"])
    except (FileNotFoundError, ValueError):
        return pd.DataFrame(columns=["date", "event", "accrual_rate", "source"])


def _growth(hist: pd.Series) -> dict[str, float]:
    """작년 대비 증감 배수. 1년+8주 데이터가 없으면 '보통'=1.0만."""
    end = hist.index[-1]
    if (end - hist.index[0]).days < 364 + 56:
        return {"보통": 1.0}
    cur = hist[end - pd.Timedelta(days=55):end]
    prev = hist[end - pd.Timedelta(days=55 + 364):end - pd.Timedelta(days=364)]
    normal = float(cur.sum() / prev.sum()) if prev.sum() > 0 else 1.0
    weekly = []
    for w in range(12):
        e = end - pd.Timedelta(days=7 * w)
        c = hist[e - pd.Timedelta(days=6):e].sum()
        p = hist[e - pd.Timedelta(days=6 + 364):e - pd.Timedelta(days=364)].sum()
        if p > 0:
            weekly.append(c / p)
    if len(weekly) < 8:
        return {"보통": normal}
    lo, hi = np.percentile(weekly, [20, 80])
    return {"빠름": float(max(hi, normal)), "보통": normal, "느림": float(min(lo, normal))}


def _forecast(hist: pd.Series, days: int) -> tuple[pd.DatetimeIndex, np.ndarray, np.ndarray]:
    """앞으로 days일의 '1년 전 같은 요일' 결제액과, 몇 년 전 값을 썼는지(k)."""
    first, end = hist.index[0], hist.index[-1]
    idx = pd.date_range(end + pd.Timedelta(days=1), periods=days, freq="D")
    base, k = np.full(days, np.nan), np.zeros(days)
    for i, t in enumerate(idx):
        j = 1
        b = t - pd.Timedelta(days=364)
        while b > end:
            j += 1
            b = t - pd.Timedelta(days=364 * j)
        if b < first:            # 1년치가 안 되면 가장 가까운 같은 요일 (1주씩 뒤로)
            while b < first:
                b += pd.Timedelta(days=7)
            if b > end:
                continue
        base[i], k[i] = hist[b], j
    return idx, base, k


def _longest_zero_run(s: pd.Series) -> int:
    best = cur = 0
    for v in (s.values == 0):
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def _depletion(idx, daily_use: np.ndarray, remaining: float) -> tuple[date | None, np.ndarray]:
    left = remaining - np.nancumsum(daily_use)
    hit = np.where(left <= 0)[0]
    return (idx[hit[0]].date() if len(hit) else None), left


def validate(budget: float, rate: float, remaining: float | None = None) -> None:
    """화면·에이전트 어느 쪽에서 들어와도 같은 기준으로 막는다. 문제가 있으면 ValueError."""
    if not budget > 0:
        raise ValueError("총 적립 예산은 0보다 커야 합니다.")
    if not 0 < rate <= 1:
        raise ValueError("적립률은 0%보다 크고 100% 이하여야 합니다.")
    if remaining is not None and remaining < 0:
        raise ValueError("남은 예산은 0 이상이어야 합니다.")
    if remaining is not None and remaining > budget:
        raise ValueError("남은 예산이 총 적립 예산보다 많습니다.")


def calculate(con, budget: float, rate: float, as_of: date, start: date | None = None,
              remaining: float | None = None, horizon: int = HORIZON_DAYS,
              series: pd.Series | None = None) -> BudgetResult:
    """budget·remaining은 원 단위, rate는 0.10처럼 비율. series: 미리 구한 daily_totals(여러 번 계산할 때)."""
    validate(budget, rate, remaining)
    s = daily_totals(con) if series is None else series
    as_of_ts = pd.Timestamp(as_of)
    if as_of_ts < s.index[0] or as_of_ts > s.index[-1]:
        raise ValueError(f"기준일은 데이터 기간({s.index[0]:%Y-%m-%d}~{s.index[-1]:%Y-%m-%d}) 안이어야 합니다.")
    start = start or date(as_of.year, 1, 1)
    if start > as_of:
        raise ValueError("적립 시작일이 기준일보다 늦습니다. 시작일을 기준일 이전으로 넣어 주세요.")
    notes = []
    if pd.Timestamp(start) < s.index[0]:
        notes.append(f"적립 시작일이 데이터 시작({s.index[0]:%Y-%m-%d})보다 앞서, 그 사이 사용액은 0으로 계산했습니다.")
    spent = s[pd.Timestamp(start):as_of_ts] * rate
    used = float(spent.sum())
    manual = remaining is not None
    if remaining is None:
        remaining = budget - used
    hist = s[:as_of_ts]
    if len(hist) < 28:
        raise ValueError(f"기준일 전 데이터가 {len(hist)}일뿐입니다. 소진일을 계산하려면 4주(28일) 이상이 필요합니다.")
    gap = _longest_zero_run(hist)
    if gap >= 7:
        notes.append(f"데이터에 결제가 0인 날이 {gap}일 연속된 구간이 있습니다(빠진 달일 수 있음). "
                     "그 구간은 결제 0으로 계산되어 소진일이 실제보다 늦게 나올 수 있습니다.")

    if remaining <= 0:      # 기준일 전에 이미 다 씀
        if manual:
            already = as_of
        else:
            cum = spent.cumsum()
            hit = cum[cum >= budget]
            already = hit.index[0].date() if len(hit) else as_of
        curve = pd.DataFrame({"d": spent.index, "구분": "실제(데이터)",
                              "남은 예산(억 원)": (budget - spent.cumsum()).values / 1e8})
        curve = curve[curve["남은 예산(억 원)"].shift(1, fill_value=1) > 0]
        notes.append("기준일 전에 이미 예산을 다 써서 앞으로의 소진일은 계산하지 않았습니다.")
        return BudgetResult(start, as_of, budget, used, remaining, rate, {"보통": 1.0}, {"보통": already},
                            curve, None, False, notes, already)

    growth = _growth(hist)
    short = (hist.index[-1] - hist.index[0]).days < 364
    if short:
        notes.append("기준일까지 데이터가 1년이 안 되어, 최근 4주의 같은 요일 평균이 앞으로도 이어진다고 보고 "
                     "'보통'만 계산했습니다(계절·명절 변화는 반영되지 않음).")
    elif len(growth) == 1:
        notes.append("작년 대비 증감을 계산할 만큼 데이터가 길지 않아, 작년 같은 시기 흐름이 그대로 이어진다고 보고 "
                     "'보통'만 계산했습니다.")

    if short:
        idx = pd.date_range(hist.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
        recent = hist[-28:]
        by_dow = recent.groupby(recent.index.day_of_week).mean()
        base, k = np.array([by_dow.get(t.day_of_week, recent.mean()) for t in idx]), np.zeros(horizon)
    else:
        idx, base, k = _forecast(hist, horizon)
    rows, dates = [], {}
    for name in [n for n in SCENARIOS if n in growth]:
        use = base * np.power(growth[name], k) * rate
        dates[name], left = _depletion(idx, use, remaining)
        rows.append(pd.DataFrame({"d": idx, "구분": name, "남은 예산(억 원)": left / 1e8}))

    actual_date, reached_end = None, False
    future = s[as_of_ts + pd.Timedelta(days=1):]
    if len(future):
        a_date, a_left = _depletion(future.index, future.values * rate, remaining)
        actual_date, reached_end = a_date, a_date is None
        rows.append(pd.DataFrame({"d": future.index, "구분": "실제(데이터)", "남은 예산(억 원)": a_left / 1e8}))

    head = pd.DataFrame({"d": [as_of_ts], "남은 예산(억 원)": [remaining / 1e8]})
    curve = pd.concat([head.assign(구분=r["구분"].iloc[0]) for r in rows] + rows, ignore_index=True)
    # 소진 뒤 구간은 그리지 않는다
    curve = curve[curve.groupby("구분")["남은 예산(억 원)"].transform(
        lambda v: (v.shift(1, fill_value=1) > 0)).astype(bool)]
    return BudgetResult(start, as_of, budget, used, remaining, rate, growth, dates, curve,
                        actual_date, reached_end, notes)


def compare_rates(con, budget: float, rates: list[float], as_of: date, start: date | None = None,
                  remaining: float | None = None) -> pd.DataFrame:
    """적립률만 바꿔 소진 예상일 비교. 이미 쓴 예산도 그 적립률로 다시 계산한다(remaining을 주면 고정)."""
    out = []
    s = daily_totals(con)
    for r in sorted(set(rates)):
        res = calculate(con, budget, r, as_of, start, remaining, series=s)
        d = res.dates.get("보통")
        if res.already:
            out.append({"적립률": f"{r * 100:g}%", "소진 예상일": f"이미 소진({res.already:%Y.%m.%d})",
                        "기준일부터 남은 날": 0, "범위": "-"})
            continue
        rng = "-"
        if res.has_range and res.dates.get("빠름") and res.dates.get("느림"):
            a, b = res.dates["빠름"], res.dates["느림"]
            rng = f"{a:%m.%d}" if a == b else f"{a:%m.%d}~{b:%m.%d}" if a.year == b.year else f"{a:%y.%m.%d}~{b:%y.%m.%d}"
        out.append({"적립률": f"{r * 100:g}%",
                    "소진 예상일": d.strftime("%Y.%m.%d") if d else "2년 안 소진 안 됨",
                    "기준일부터 남은 날": (d - as_of).days if d else None,
                    "범위": rng})
    return pd.DataFrame(out)


def fmt_eok(won: float) -> str:
    """원 → 억 원 숫자. 154억은 '154', 0.1억은 '0.1'(정수로 반올림해 '0억'이 되지 않게)."""
    v = won / 1e8
    return f"{v:,.0f}" if abs(v - round(v)) < 0.05 else f"{v:,.1f}"


def fmt_date(d: date | None) -> str:
    return d.strftime("%Y.%m.%d") if d else "2년 안에 소진되지 않음"


def _short(r: BudgetResult) -> bool:
    return any("최근 4주" in n for n in r.notes)


def summary_lines(r: BudgetResult) -> list[str]:
    if r.already and r.used < r.budget:      # 이용자가 '남은 예산 0'을 직접 넣은 경우
        return [f"입력한 {r.as_of:%Y.%m.%d} 기준 남은 예산이 0이라 소진일은 계산하지 않았습니다 "
                f"(데이터로 계산한 사용액은 총 {r.budget / 1e8:,.1f}억 원 중 {r.used / 1e8:,.1f}억 원).",
                "남은 예산을 직접 넣지 않으면 데이터로 계산합니다."]
    if r.already:
        return [f"{r.as_of:%Y.%m.%d} 기준으로 이미 예산을 다 썼습니다: 총 {r.budget / 1e8:,.1f}억 원을 "
                f"데이터상 {fmt_date(r.already)}에 넘었습니다(적립률 {r.rate * 100:g}%, 사용 {r.used / 1e8:,.1f}억 원).",
                "예산이나 적립 시작일이 맞는지 확인해 주세요."]
    out = [f"⚠️ 참고용: {r.caution}."] if r.caution else []
    out += [f"{r.as_of:%Y.%m.%d} 기준 남은 예산은 약 {r.remaining / 1e8:,.1f}억 원입니다 "
           f"(총 {fmt_eok(r.budget)}억 원 중 {r.used / 1e8:,.1f}억 원 사용, 적립률 {r.rate * 100:g}%)."]
    if r.dates.get("보통") is None:
        out.append("이 조건이면 앞으로 2년 안에는 소진되지 않는 것으로 계산됩니다.")
    elif r.has_range and r.dates.get("빠름") != r.dates.get("느림"):
        out.append(f"소진 예상일은 {fmt_date(r.dates['보통'])}(보통)이며, "
                   f"결제 흐름에 따라 {fmt_date(r.dates['빠름'])} ~ {fmt_date(r.dates['느림'])} 사이입니다.")
    elif r.has_range:
        out.append(f"소진 예상일은 {fmt_date(r.dates['보통'])}입니다(남은 기간이 짧아 결제 흐름이 달라도 같은 날).")
    else:
        how = "최근 4주 흐름 그대로 가정" if _short(r) else "작년 흐름 그대로 가정"
        out.append(f"소진 예상일은 {fmt_date(r.dates['보통'])}입니다({how}).")
    g = r.growth["보통"]
    out.append(f"최근 결제액은 작년 같은 시기의 {g:.2f}배로 계산했습니다." if len(r.growth) > 1 else
               "작년 대비 증감은 반영하지 못했습니다.")
    if r.actual_date:
        diff = (r.dates["보통"] - r.actual_date).days if r.dates.get("보통") else None
        txt = f"데이터로 본 실제 소진일은 {fmt_date(r.actual_date)}입니다"
        out.append(txt + (f"(예측과 {diff:+d}일 차이)." if diff is not None else "."))
    elif r.actual_reached_end:
        out.append("기준일 뒤 데이터 끝까지는 실제로 소진되지 않았습니다.")
    return out


def range_text(r: BudgetResult) -> str:
    if r.already:
        return "기준일 전에 이미 소진"
    if r.dates.get("보통") is None:
        return "앞으로 2년 안에는 소진되지 않음"
    if not r.has_range:
        return ("최근 4주" if _short(r) else "작년") + " 흐름 그대로 가정 (범위 계산 불가)"
    a, b = r.dates.get("빠름"), r.dates.get("느림")
    if a == b:
        return "결제 흐름이 달라도 같은 날"
    return f"범위 {fmt_date(a)} ~ {fmt_date(b)}"
