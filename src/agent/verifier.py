"""숫자 대조: AI가 쓴 문장 속 숫자가 도구 결과에 실제로 있는지 확인한다.

1. 날짜(2024.12.09 / 2024-12-09 / 24.12.09 / 2024년 12월 9일)는 통째로 뽑아 '날짜'로 대조한다.
2. 연월(2024년 5월 / 2024.05 / 202405)은 '연월'로 대조한다.
3. 남은 숫자 중 단위(%·%p·배·일·곳·개월·위·억·원·건·명)가 붙은 것은 크기와 상관없이 대조한다
   (소수 첫째 자리까지 같아야 통과, 정수 반올림으로 봐주지 않음).
   - 부호: %·%p는 방향까지 맞아야 한다. '+12.5%'인데 '-12.5%'나 '12.5% 감소'라고 쓰면 거부.
   - 단위: 금액(억·원)은 외부 AI에 보내지 않으므로, 근거에 같은 단위로 있지 않으면 거부.
     (근거의 '비중 12.5'를 '12.5억 원'으로 바꿔 쓰는 것을 막는다)
4. 단위 없는 작은 정수(≤31)와 연도만 쓴 것은 흔한 표현이라 대조에서 뺀다.
"""
from __future__ import annotations

import json
import re

DATE = re.compile(r"(?<!\d)(\d{4}|\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?(?![\d위곳개명건배%])")
SHORT_SPAN = re.compile(r"(?<![\d.])(\d{2})\.(\d{2})\s*~\s*(\d{2})\.(\d{2})(?![\d.])")   # 24.01~24.12
MD = re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")                                   # 12월 10일(연도 없음)
YM = re.compile(r"(?<!\d)(20\d\d)\s*(?:년\s*(\d{1,2})\s*월|[.\-/](\d{1,2})(?![.\-/]?\d)|(\d{2})(?!\d))")
NUM_UNIT = re.compile(r"([-+]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(%p|%|배|일|곳|개월|위|억|원|건|명|개)")
SPAN = re.compile(r"(20\d\d)(\d\d)\s*~\s*(20\d\d)(\d\d)")
SIGNED = ("%", "%p")                  # 방향(증가·감소)이 있는 단위
STRICT = ("억", "원")                 # 금액: 외부 AI에 보내지 않으므로 근거에 같은 단위로 있어야만 통과
DOWN = re.compile(r"^\s*(?:\S{0,6}\s*)?(감소|줄|하락|떨어)")
UP = re.compile(r"^\s*(?:\S{0,6}\s*)?(증가|늘|상승|올라|올랐|오른)")
DOWN2 = re.compile(r"^\s*\S{0,4}\s+\S{1,4}\s+(감소|줄|하락|떨어)")     # '6.7%로 크게 줄었습니다'
UP2 = re.compile(r"^\s*\S{0,4}\s+\S{1,4}\s+(증가|늘|상승|올라|올랐|오른)")
NUM = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?")


def _year(y: str) -> str:
    return y if len(y) == 4 else f"20{y}"


def _dates(text: str) -> tuple[set[str], str]:
    found = set()

    def sub(m):
        found.add(f"{_year(m.group(1))}-{int(m.group(2)):02d}-{int(m.group(3)):02d}")
        return " "
    return found, DATE.sub(sub, text)


def _months(text: str) -> tuple[set[str], str]:
    found = set()

    def sub(m):
        mm = m.group(2) or m.group(3) or m.group(4)
        if mm and 1 <= int(mm) <= 12:
            found.add(f"{m.group(1)}{int(mm):02d}")
            return " "
        return m.group(0)
    return found, YM.sub(sub, text)


def _signed(m, rest: str) -> float | None:
    """%·%p 숫자의 방향: 부호가 있으면 그대로, 없으면 바로 뒤 '감소/증가' 낱말로. 모르면 None."""
    raw = m.group(1)
    v = float(raw.replace(",", ""))
    if raw[0] in "+-":
        return v
    after = rest[m.end():m.end() + 12]
    if DOWN.search(after):
        return -abs(v)
    if UP.search(after):
        return abs(v)
    if DOWN2.search(after) and not UP2.search(after):
        return -abs(v)
    if UP2.search(after):
        return abs(v)
    return None


def _parse(text: str):
    text = text.replace("\u2212", "-").replace("\u2013", "-")      # 유니코드 빼기(−, –)도 음수로
    text = SHORT_SPAN.sub(lambda m: f"20{m[1]}.{m[2]} ~ 20{m[3]}.{m[4]}", text)
    dates, rest = _dates(text)
    mds = {(int(m[1]), int(m[2])) for m in MD.finditer(rest)}
    rest = MD.sub(" ", rest)
    months, rest = _months(rest)
    months |= {d[:4] + d[5:7] for d in dates}
    unit_nums = [(float(m.group(1).replace(",", "")), m.group(2), _signed(m, rest) if m.group(2) in SIGNED else None)
                 for m in NUM_UNIT.finditer(rest)]
    rest2 = NUM_UNIT.sub(" ", rest)
    plain = [float(n.replace(",", "")) for n in NUM.findall(rest2)]
    return dates, months, unit_nums, plain, mds


def numbers(text: str) -> list[float]:
    _, _, unit_nums, plain, _ = _parse(text)
    return [v for v, _, _ in unit_nums] + plain


def check(text: str, views: list) -> list:
    """도구 결과에 없는 숫자·날짜 목록 (비어 있으면 통과)."""
    src = json.dumps(views, ensure_ascii=False, default=str)
    p_dates, p_months, p_unit, p_plain, _ = _parse(src)
    p_md = {(int(d[5:7]), int(d[8:10])) for d in p_dates}
    # 근거의 기간('202407~202506')에서 나오는 개월 수(12개월)도 근거로 본다
    for y1, m1, y2, m2 in SPAN.findall(src):
        p_plain.append(float((int(y2) - int(y1)) * 12 + int(m2) - int(m1) + 1))
    # 근거 숫자: 크기(abs)·부호 있는 값·(크기, 금액류 단위) 세 가지로 모은다
    nums = [(v, u) for v, u, _ in p_unit if u not in STRICT] + [(v, None) for v in p_plain]
    pool = {round(abs(v), k) for v, _ in nums for k in (1, 2)}
    signed = {round(v, k) for v, _ in nums for k in (1, 2)}
    strict = {(round(abs(v), k), u) for v, u, _ in p_unit if u in STRICT for k in (1, 2)}

    def hit(v, k_set):
        return round(v, 1) in k_set or round(v, 2) in k_set

    dates, months, unit_nums, plain, mds = _parse(text)
    bad: list = [d for d in dates if d not in p_dates]
    bad += [f"{m}월 {d}일" for m, d in mds if (m, d) not in p_md]
    bad += [m for m in months if m not in p_months]
    for v, u, sv in unit_nums:
        if u in STRICT:
            ok = (round(abs(v), 1), u) in strict or (round(abs(v), 2), u) in strict
        elif sv is not None and sv < 0:
            # 감소로 쓴 숫자는 근거에도 음수로 있어야 한다
            ok = hit(sv, signed)
        elif sv is not None and sv > 0 and hit(-sv, signed) and not hit(sv, signed):
            ok = False                                  # 근거는 감소인데 증가로 씀
        else:
            ok = hit(abs(v), pool)
        if not ok:
            bad.append(f"{v:g}{u}")
    for v in plain:
        a = abs(v)
        if a == int(a) and (a <= 31 or 2000 <= a <= 2100):
            continue
        if round(a, 1) not in pool and round(a, 2) not in pool:
            bad.append(v)
    return bad
