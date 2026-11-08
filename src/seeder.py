"""시험용(합성) 데이터 생성기.

센터의 1-32·1-08 원본은 반출할 수 없으므로, 센터 밖에서는 명세서 v13과 같은 형식의
합성 데이터로 개발·검증한다. 결과는 실제 제주 상황이 아니며, 화면에 항상 "시험용"으로 표시한다.

- 랜덤 시드 고정 → 같은 시드면 같은 데이터
- 정답 위치를 아는 이상 패턴과, 관광 성수기 정상 급증(대조군)을 심고 labels.csv에 기록
- 금액 규모는 "2024.1.1~12.11 결제액 x 10% ≈ 154억 원"(보도된 2024년 적립 예산)에 맞춤

실행: python -m src.seeder
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .config import BC_COLUMNS, LC_COLUMNS, get_paths

SEED = 20261108
START = date(2023, 1, 4)        # 1-32 수록 시작일
END = date(2024, 12, 31)
BC_START = "2023-08"            # 1-08 수록 시작월
TARGET_2024_ACCRUAL_BASE = 154e8 / 0.10   # 2024.1.1~12.11 결제액 목표 (154억 / 10%)

# ---------------------------------------------------------------------------
# 지역: (city, bjd, area_type, dstrct_se, size, tourism, market)
AREAS = [
    ("제주시", "일도일동", "도심", "제주시 중부(동)", 1.0, 0.4, "동문재래시장"),
    ("제주시", "이도이동", "도심", "제주시 중부(동)", 1.3, 0.15, None),
    ("제주시", "삼도일동", "도심", "제주시 중부(동)", 0.7, 0.15, None),
    ("제주시", "건입동", "도심", "제주시 중부(동)", 0.6, 0.4, None),
    ("제주시", "아라일동", "도심", "제주시 중부(동)", 1.0, 0.15, None),
    ("제주시", "화북일동", "도심", "제주시 중부(동)", 0.8, 0.15, None),
    ("제주시", "연동", "도심", "제주시 중부(서)", 1.5, 0.5, None),
    ("제주시", "노형동", "도심", "제주시 중부(서)", 1.6, 0.3, None),
    ("제주시", "도두일동", "도심", "제주시 중부(서)", 0.5, 0.2, "제주시민속오일시장"),
    ("제주시", "외도일동", "도심", "제주시 중부(서)", 0.7, 0.15, None),
    ("제주시", "오라일동", "도심", "제주시 중부(서)", 0.6, 0.15, None),
    ("제주시", "조천읍", "읍면", "제주시 동부", 0.6, 0.5, None),
    ("제주시", "구좌읍", "읍면", "제주시 동부", 0.5, 0.7, None),
    ("제주시", "우도면", "읍면", "제주시 동부", 0.2, 1.0, None),
    ("제주시", "애월읍", "읍면", "제주시 서부", 0.9, 0.8, None),
    ("제주시", "한림읍", "읍면", "제주시 서부", 0.7, 0.6, None),
    ("제주시", "한경면", "읍면", "제주시 서부", 0.4, 0.3, None),
    ("서귀포시", "서귀동", "도심", "서귀포시 중부", 0.9, 0.6, "서귀포매일올레시장"),
    ("서귀포시", "동홍동", "도심", "서귀포시 중부", 0.9, 0.2, None),
    ("서귀포시", "서홍동", "도심", "서귀포시 중부", 0.5, 0.2, None),
    ("서귀포시", "중문동", "도심", "서귀포시 서부", 0.6, 1.0, None),
    ("서귀포시", "대정읍", "읍면", "서귀포시 서부", 0.6, 0.4, None),
    ("서귀포시", "안덕면", "읍면", "서귀포시 서부", 0.4, 0.6, None),
    ("서귀포시", "성산읍", "읍면", "서귀포시 동부", 0.6, 0.9, None),
    ("서귀포시", "남원읍", "읍면", "서귀포시 동부", 0.5, 0.4, None),
    ("서귀포시", "표선면", "읍면", "서귀포시 동부", 0.4, 0.5, None),
]


@dataclass(frozen=True)
class Biz:
    nm: str           # 1-32 업종명 (시험용 명칭)
    cd: str           # 1-32 업종코드 (시험용)
    induty: str       # 표준업종변환
    bc_cd: str | None  # 대응되는 1-08 업종코드 (없으면 None = 일반 카드 비교 불가)
    unit: float       # 평균 건당 단가 (원)
    per_day: float    # 가맹점 1곳의 하루 탐나는전 결제액 (원, 규모 보정 전)
    tour: float       # 관광 수요 민감도 0~1
    density: float    # 규모 1인 우편번호 구역의 평균 가맹점 수
    market: bool      # 전통시장 안에 있을 수 있는 업종
    grocery: bool = False


LC_BIZ = [
    Biz("일반한식", "LC101", "한식", "I56111", 25000, 120000, 0.6, 25, True),
    Biz("중국식", "LC102", "중식", "I56112", 20000, 100000, 0.3, 6, False),
    Biz("일식회집", "LC103", "일식", "I56113", 45000, 150000, 0.6, 5, True),
    Biz("서양음식", "LC104", "양식", "I56114", 30000, 110000, 0.5, 4, False),
    Biz("간이음식점", "LC105", "간이음식", "I56192", 12000, 70000, 0.3, 12, True),
    Biz("커피전문점", "LC106", "비알콜음료", "I56220", 7000, 60000, 0.5, 15, False),
    Biz("제과점", "LC107", "제과", "G47215", 9000, 70000, 0.3, 5, False),
    Biz("슈퍼마켓", "LC108", "슈퍼마켓", "G47121", 30000, 250000, 0.1, 6, False, True),
    Biz("편의점", "LC109", "편의점", "G47122", 8000, 150000, 0.3, 8, False),
    Biz("정육점", "LC110", "육류소매", "G47212", 40000, 150000, 0.1, 3, True, True),
    Biz("수산물", "LC111", "수산물소매", "G47213", 35000, 130000, 0.3, 3, True, True),
    Biz("농축수산품", "LC112", "과실채소소매", "G47214", 20000, 100000, 0.1, 4, True, True),
    Biz("주유소", "LC113", "주유소", "G47711", 60000, 400000, 0.3, 1.5, False),
    Biz("화장품", "LC114", "화장품", "G47813", 30000, 80000, 0.4, 3, False),
    Biz("기념품점", "LC115", "기념품", "G47842", 25000, 90000, 0.9, 2, False),
    Biz("숙박업", "LC116", "숙박", "I55112", 90000, 200000, 0.9, 2, False),
    Biz("관광여행", "LC117", "여행사", "N75211", 120000, 150000, 0.8, 1, False),
    Biz("귀금속점", "LC118", "귀금속", None, 300000, 300000, 0.1, 1, False),
    Biz("가발전문점", "LC119", "가발", None, 150000, 100000, 0.0, 0.5, False),
    Biz("학원", "LC120", "교육", None, 200000, 120000, 0.0, 4, False),
    Biz("일반의원", "LC121", "의원", None, 15000, 200000, 0.0, 3, False),
    Biz("약국", "LC122", "약국", None, 12000, 150000, 0.0, 3, False),
    Biz("미용실", "LC123", "미용", None, 25000, 80000, 0.0, 5, False),
]
BIZ_BY_NM = {b.nm: b for b in LC_BIZ}

# 1-08의 42개 업종 중 일부 (명세서 v13 [참고3])
BC_BIZ_NAMES = {
    "G47121": "슈퍼마켓", "G47122": "체인화 편의점", "G47212": "육류 소매업",
    "G47213": "수산물 소매업", "G47214": "과실 및 채소 소매업", "G47215": "빵 및 과자류 소매업",
    "G47711": "차량용 주유소 운영업", "G47813": "화장품 및 방향제 소매업",
    "G47842": "관광 민예품 및 선물용품 소매업", "I55112": "여관업", "I56111": "한식 음식점업",
    "I56112": "중식 음식점업", "I56113": "일식 음식점업", "I56114": "서양식 음식점업",
    "I56192": "피자, 햄버거, 샌드위치 및 유사 음식점업", "I56220": "비알콜 음료점업",
    "N75211": "여행사업",
    # 1-32에는 대응 업종이 없고 1-08에만 있는 업종 (사실감용)
    "R91121": "골프장 운영업", "L69110": "자동차 임대업", "I55111": "호텔업",
}
BC_ONLY = ["R91121", "L69110", "I55111"]

CARDS = ["BC카드", "국민카드", "먹깨비", "삼성카드", "직승인", "코나카드"]
CARD_CD = {"BC카드": "BC", "국민카드": "KB", "먹깨비": "MK", "삼성카드": "SS", "직승인": "DR", "코나카드": "KN"}
CARD_SHARE = np.array([0.22, 0.14, 0.04, 0.10, 0.10, 0.40])

TOURIST_MONTH = {1: .70, 2: .80, 3: .90, 4: 1.05, 5: 1.10, 6: 1.00,
                 7: 1.25, 8: 1.35, 9: 1.00, 10: 1.10, 11: .90, 12: .85}
HOLIDAYS = [  # (명절 시작, 끝)
    ("2023-01-21", "2023-01-24"), ("2023-09-28", "2023-10-01"),
    ("2024-02-09", "2024-02-12"), ("2024-09-16", "2024-09-18"),
]
SUSPENSION = ("2024-12-12", "2024-12-22")   # 실제 보도된 2024년 적립 중단 기간

# 심을 패턴: 이상(anomaly) 4건 + 관광 성수기 정상 급증(normal) 2건
INJECTIONS = [
    dict(label_id="A1", kind="anomaly", pattern="일반 카드 괴리 + 결제 채널 급변 + 단가 급등",
         bjd="노형동", biz="일반한식", start="2024-05-06", end="2024-05-24",
         extra=5.0, card="직승인", unit_mult=2.0),
    dict(label_id="A2", kind="anomaly", pattern="일반 카드 괴리 + 결제 채널 급변",
         bjd="애월읍", biz="기념품점", start="2024-03-11", end="2024-03-22",
         extra=4.0, card="국민카드", unit_mult=1.8),
    dict(label_id="B1", kind="anomaly", pattern="비교 불가 업종 단가 급등 + 결제 채널 급변",
         bjd="연동", biz="귀금속점", start="2024-07-01", end="2024-07-14",
         extra=3.0, card="직승인", unit_mult=4.0),
    dict(label_id="B2", kind="anomaly", pattern="비교 불가 업종 결제액 급증",
         bjd="서귀동", biz="가발전문점", start="2023-11-06", end="2023-11-17",
         extra=4.0, card="삼성카드", unit_mult=3.0),
    dict(label_id="C1", kind="normal", pattern="관광 성수기 정상 급증 (일반 카드·관광객 소비 동반 증가)",
         bjd="중문동", biz="숙박업", start="2024-08-01", end="2024-08-31",
         lc_mult=2.5, bc_tourist_mult=3.0),
    dict(label_id="C2", kind="normal", pattern="관광 성수기 정상 급증 (일반 카드·관광객 소비 동반 증가)",
         bjd="성산읍", biz="일반한식", start="2024-04-01", end="2024-04-30",
         lc_mult=2.0, bc_tourist_mult=2.8),
]

TOURIST_SEGMENTS = [  # (user_type, tour_type, 비중)
    ("내국인", "개별", 0.60), ("내국인", "단체", 0.15), ("중국", "개별", 0.10),
    ("일본", "개별", 0.05), ("동남아", "개별", 0.05), ("기타외국", "개별", 0.05),
]
AGES = [("20", .2), ("30", .25), ("40", .25), ("50", .2), ("60", .1)]
SEXES = [("남성", .5), ("여성", .5)]


# ---------------------------------------------------------------------------
def _zip_codes(rng: np.random.Generator) -> list[tuple[int, str]]:
    """지역별 시험용 우편번호 (area_idx, zip). 실제 우편번호와 무관."""
    out, jeju, sgp = [], 63010, 63510
    for i, (city, *_rest) in enumerate(AREAS):
        size = AREAS[i][4]
        n = 3 if size >= 1.0 else 2 if size >= 0.6 else 1
        for _ in range(n):
            if city == "제주시":
                jeju += int(rng.integers(3, 12)); code = jeju
            else:
                sgp += int(rng.integers(3, 12)); code = sgp
            out.append((i, f"{code:05d}"))
    return out


def _pairs(rng, zips):
    """우편번호 x 업종 조합과 가맹점 수."""
    forced = {(inj["bjd"], inj["biz"]) for inj in INJECTIONS}
    first_zip = {}
    for ai, z in zips:
        first_zip.setdefault(AREAS[ai][1], z)
    rows = []
    for ai, z in zips:
        city, bjd, area_type, _d, size, tourism, market = AREAS[ai]
        zip_size = size / (3 if size >= 1.0 else 2 if size >= 0.6 else 1)
        for b in LC_BIZ:
            lam = b.density * zip_size * (1.6 if b.tour > 0.6 and tourism > 0.6 else 1.0)
            n = int(rng.poisson(lam))
            if (bjd, b.nm) in forced and z == first_zip[bjd]:
                n = max(n, 1 if b.bc_cd is None else 4)
            if n == 0:
                continue
            mrkt = market if (market and b.market and z == first_zip[bjd]) else None
            rows.append(dict(area=ai, zip_code=z, emd=bjd, city=city, biz=b.nm, merchants=n,
                             mrkt_nm=mrkt, tourism=tourism, size=zip_size))
    return pd.DataFrame(rows)


def _day_factors(days: pd.DatetimeIndex, pairs: pd.DataFrame, rng) -> np.ndarray:
    """[일, 조합] 배수: 요일, 명절, 관광 성수기, 추세, 적립 중단 영향, 잡음."""
    n_d, n_p = len(days), len(pairs)
    biz = [BIZ_BY_NM[b] for b in pairs["biz"]]
    tour_sens = np.array([b.tour for b in biz])
    grocery = np.array([b.grocery for b in biz])
    food = np.array([b.bc_cd is not None and b.bc_cd.startswith("I56") for b in biz])
    service = np.array([b.cd in ("LC120", "LC121") for b in biz])

    month_ti = np.array([TOURIST_MONTH[m] for m in days.month])
    tourism = (1 + np.outer(month_ti - 1, tour_sens * pairs["tourism"].to_numpy() * 2.0))

    dow = days.day_of_week.to_numpy()
    wk = np.ones((n_d, n_p))
    wk[np.ix_(np.isin(dow, [4, 5]), food)] = 1.15
    wk[np.ix_(dow == 5, grocery)] = 1.10
    wk[np.ix_(dow == 6, service)] = 0.3

    hol = np.ones((n_d, n_p))
    for s, e in HOLIDAYS:
        s, e = pd.Timestamp(s), pd.Timestamp(e)
        pre = (days >= s - pd.Timedelta(days=4)) & (days < s)
        on = (days >= s) & (days <= e)
        hol[np.ix_(pre, grocery)] = 1.6
        hol[on, :] *= 0.55

    years = ((days - days[0]).days / 365.0).to_numpy()
    trend = (1 + 0.05 * years)[:, None]

    s, e = (pd.Timestamp(x) for x in SUSPENSION)
    susp = np.where((days >= s) & (days <= e), 0.78, 1.0)[:, None]

    noise = rng.lognormal(0.0, 0.22, size=(n_d, n_p))
    return tourism * wk * hol * trend * susp * noise


def generate(out_dir: Path | None = None, seed: int = SEED) -> dict[str, Path]:
    rng = np.random.default_rng(seed)
    paths = get_paths()
    out_dir = Path(out_dir) if out_dir else paths.synthetic
    out_dir.mkdir(parents=True, exist_ok=True)

    zips = _zip_codes(rng)
    pairs = _pairs(rng, zips)
    days = pd.date_range(START, END, freq="D")
    n_d, n_p = len(days), len(pairs)

    biz = [BIZ_BY_NM[b] for b in pairs["biz"]]
    pair_level = rng.lognormal(0.0, 0.3, size=n_p)
    base_daily = pairs["merchants"].to_numpy() * np.array([b.per_day for b in biz]) * pair_level
    amount = base_daily[None, :] * _day_factors(days, pairs, rng)

    # 규모 보정: 2024.1.1~12.11 결제액 = 1,540억 원
    m2024 = (days >= "2024-01-01") & (days <= "2024-12-11")
    amount *= TARGET_2024_ACCRUAL_BASE / amount[m2024].sum()

    extra = np.zeros_like(amount)              # 특정 결제 채널로 들어온 이상 결제액
    extra_card = np.full(n_p, "", dtype=object)
    unit_mult = np.ones_like(amount)
    labels = []
    for inj in INJECTIONS:
        idx = pairs.index[(pairs["emd"] == inj["bjd"]) & (pairs["biz"] == inj["biz"])]
        p = int(idx[0])   # 해당 지역 첫 우편번호
        win = (days >= inj["start"]) & (days <= inj["end"])
        if inj["kind"] == "anomaly":
            extra[win, p] = amount[win, p] * inj["extra"]
            extra_card[p] = inj["card"]
            unit_mult[win, p] = inj["unit_mult"]
            card = inj["card"]
        else:
            all_p = idx.to_numpy()
            amount[np.ix_(win, all_p)] *= inj["lc_mult"]
            card = ""
        b = BIZ_BY_NM[inj["biz"]]
        labels.append(dict(label_id=inj["label_id"], kind=inj["kind"], pattern=inj["pattern"],
                           emd=inj["bjd"], zip_code=pairs.at[p, "zip_code"], biz_nm=inj["biz"],
                           bc_biz_cd=b.bc_cd or "", card_nm=card,
                           start=inj["start"], end=inj["end"]))

    # 결제 채널 배분
    is_food = np.array([b.bc_cd is not None and b.bc_cd.startswith("I56") for b in biz])
    shares = np.empty((n_p, len(CARDS)))
    for i in range(n_p):
        base = CARD_SHARE.copy()
        if not is_food[i]:
            base[CARDS.index("먹깨비")] = 0
        base /= base.sum()
        shares[i] = rng.dirichlet(base * 60 + 1e-9)
    unit_base = np.array([b.unit for b in biz]) * rng.lognormal(0, 0.15, size=n_p)
    unit_daily = unit_base[None, :] * rng.lognormal(0, 0.08, size=(n_d, n_p))

    frames = []
    day_str = days.strftime("%Y%m%d").to_numpy()
    for ci, card in enumerate(CARDS):
        a_base = amount * shares[:, ci][None, :]
        a_extra = np.where(extra_card[None, :] == card, extra, 0.0)
        a = a_base + a_extra
        c = a_base / unit_daily + a_extra / (unit_daily * unit_mult)
        keep = a >= 1000
        di, pi = np.nonzero(keep)
        frames.append(pd.DataFrame({
            "base_ymd": day_str[di],
            "pair": pi,
            "card_nm": card,
            "amount": np.round(a[di, pi]).astype("int64"),
            "cnt": np.maximum(1, np.round(c[di, pi])).astype("int64"),
        }))
    lc = pd.concat(frames, ignore_index=True)
    p = pairs.loc[lc["pair"].to_numpy()].reset_index(drop=True)
    lc = pd.DataFrame({
        "pt_year": lc["base_ymd"].str[:4],
        "pt_month": lc["base_ymd"].str[4:6],
        "base_ymd": lc["base_ymd"],
        "zip_code": p["zip_code"].to_numpy(),
        "card_cd": lc["card_nm"].map(CARD_CD),
        "card_nm": lc["card_nm"],
        "biz_cd": p["biz"].map(lambda n: BIZ_BY_NM[n].cd).to_numpy(),
        "biz_nm": p["biz"].to_numpy(),
        "induty": p["biz"].map(lambda n: BIZ_BY_NM[n].induty).to_numpy(),
        "amount": lc["amount"],
        "cnt": lc["cnt"],
        "emd": p["emd"].to_numpy(),
        "mrkt_nm": p["mrkt_nm"].to_numpy(),
    })[LC_COLUMNS].sort_values(["base_ymd", "zip_code", "biz_cd", "card_nm"], ignore_index=True)

    bc = _generate_bc(rng, pairs, days, amount)
    merchants = _generate_merchants(pairs)

    files = {
        "lc": out_dir / "tb_local_currency.parquet",
        "bc": out_dir / "tb_bc_jeju_emd_v02.parquet",
        "merchant": out_dir / "tb_merchant.parquet",
        "labels": out_dir / "labels.csv",
        "region_crosswalk": out_dir / "region_crosswalk.csv",
    }
    lc.to_parquet(files["lc"], index=False)
    bc.to_parquet(files["bc"], index=False)
    merchants.to_parquet(files["merchant"], index=False)
    pd.DataFrame(labels).to_csv(files["labels"], index=False)
    # 시험용 데이터는 1-32 emd를 법정동 이름으로 만들었으므로 1:1 연결
    pd.DataFrame([dict(emd=a[1], city=a[0], bjd=a[1], weight=1.0) for a in AREAS]).to_csv(
        files["region_crosswalk"], index=False)
    return files


def _generate_bc(rng, pairs, days, lc_amount) -> pd.DataFrame:
    """1-08 비씨카드: 탐나는전과 같은 지역·업종 수요(도민)에 관광객 소비를 더해 월별로 생성."""
    months = pd.period_range(BC_START, END.strftime("%Y-%m"), freq="M")
    day_month = days.to_period("M")
    rows = []
    area_biz = {}
    for i, r in pairs.iterrows():
        b = BIZ_BY_NM[r["biz"]]
        if b.bc_cd is None:
            continue
        area_biz.setdefault((r["area"], b.bc_cd), []).append(i)

    c1 = {(inj["bjd"], BIZ_BY_NM[inj["biz"]].bc_cd, pd.Period(inj["start"], "M")): inj["bc_tourist_mult"]
          for inj in INJECTIONS if inj["kind"] == "normal"}

    for (ai, bc_cd), idx in sorted(area_biz.items()):
        city, bjd, area_type, dstrct, size, tourism, _m = AREAS[ai]
        b = next(x for x in LC_BIZ if x.bc_cd == bc_cd)
        k_res = rng.lognormal(np.log(0.7), 0.2)
        for m in months:
            mask = day_month == m
            # 도민 소비: 탐나는전 결제와 같은 흐름 (이상 결제 제외, 관광 성수기 정상 급증은 포함)
            resident = lc_amount[mask][:, idx].sum() * k_res * rng.lognormal(0, 0.06)
            tourist = (lc_amount[mask][:, idx].sum() * b.tour * tourism * 1.5
                       * TOURIST_MONTH[m.month] * rng.lognormal(0, 0.08))
            tourist *= c1.get((bjd, bc_cd, m), 1.0)
            rows += _bc_rows(rng, m, city, bjd, area_type, dstrct, bc_cd, b.unit, resident, tourist)
    for ai, (city, bjd, area_type, dstrct, size, tourism, _m) in enumerate(AREAS):
        for bc_cd in BC_ONLY:
            if tourism < 0.5 and bc_cd == "R91121":
                continue
            base = 3e7 * size * (0.5 + tourism)
            for m in months:
                tourist = base * TOURIST_MONTH[m.month] * rng.lognormal(0, 0.1)
                rows += _bc_rows(rng, m, city, bjd, area_type, dstrct, bc_cd, 80000, base * 0.3, tourist)
    df = pd.DataFrame(rows, columns=BC_COLUMNS)
    return df[df["use_amt"] > 0].reset_index(drop=True)


def _bc_rows(rng, m, city, bjd, area_type, dstrct, bc_cd, unit, resident, tourist):
    ym = m.strftime("%Y%m")
    out = []
    segs = [("제주도민", "도민", resident)] + [(u, t, tourist * w) for u, t, w in TOURIST_SEGMENTS]
    for user_type, tour_type, amt in segs:
        for age, wa in AGES:
            for sex, ws in SEXES:
                a = amt * wa * ws * rng.lognormal(0, 0.1)
                if a < 5000:
                    continue
                use_cnt = max(1, int(round(a / (unit * rng.lognormal(0, 0.1)))))
                out.append((ym, ym[:4], ym[4:], dstrct, city, area_type, bjd, bc_cd,
                            BC_BIZ_NAMES[bc_cd], user_type, tour_type, age, sex,
                            max(1, int(use_cnt * 0.8)), use_cnt, int(round(a))))
    return out


def _generate_merchants(pairs: pd.DataFrame) -> pd.DataFrame:
    rows, k = [], 0
    for _, r in pairs.iterrows():
        for _ in range(int(r["merchants"])):
            k += 1
            rows.append(dict(merchant_id=f"M{k:06d}", biz_nm=r["biz"], zip_code=r["zip_code"], emd=r["emd"]))
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description="시험용 데이터 생성")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()
    files = generate(args.out, args.seed)
    for k, v in files.items():
        print(f"{k:18s} {v}")


if __name__ == "__main__":
    main()
