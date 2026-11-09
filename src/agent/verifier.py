"""숫자 대조: AI가 쓴 문장 속 숫자가 도구 결과에 실제로 있는지 확인한다.

1. 날짜(2024.12.09 / 2024-12-09 / 24.12.09 / 2024년 12월 9일)는 통째로 뽑아 '날짜'로 대조한다.
2. 연월(2024년 5월 / 2024.05 / 202405)은 '연월'로 대조한다.
3. 남은 숫자 중 단위(%·%p·배·일·곳·개월·위·억·원·건·명)가 붙은 것은 크기와 상관없이 대조한다
   (소수 첫째 자리까지 같아야 통과, 정수 반올림으로 봐주지 않음).
4. 단위 없는 작은 정수(≤31)와 연도만 쓴 것은 흔한 표현이라 대조에서 뺀다.
"""
from __future__ import annotations

import json
import re

DATE = re.compile(r"(?<!\d)(\d{4}|\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?(?!\d)")
YM = re.compile(r"(?<!\d)(20\d\d)\s*(?:년\s*(\d{1,2})\s*월|[.\-/](\d{1,2})(?![.\-/]?\d)|(\d{2})(?!\d))")
NUM_UNIT = re.compile(r"([-+]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(%p|%|배|일|곳|개월|위|억|원|건|명|개)")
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


def _parse(text: str):
    dates, rest = _dates(text)
    months, rest = _months(rest)
    months |= {d[:4] + d[5:7] for d in dates}
    unit_nums = [(float(n.replace(",", "")), u) for n, u in NUM_UNIT.findall(rest)]
    rest2 = NUM_UNIT.sub(" ", rest)
    plain = [float(n.replace(",", "")) for n in NUM.findall(rest2)]
    return dates, months, unit_nums, plain


def numbers(text: str) -> list[float]:
    _, _, unit_nums, plain = _parse(text)
    return [v for v, _ in unit_nums] + plain


def check(text: str, views: list) -> list:
    """도구 결과에 없는 숫자·날짜 목록 (비어 있으면 통과)."""
    src = json.dumps(views, ensure_ascii=False, default=str)
    p_dates, p_months, p_unit, p_plain = _parse(src)
    pool = {round(abs(v), 1) for v, _ in p_unit} | {round(abs(v), 1) for v in p_plain}
    pool |= {round(abs(v), 2) for v, _ in p_unit} | {round(abs(v), 2) for v in p_plain}

    dates, months, unit_nums, plain = _parse(text)
    bad: list = [d for d in dates if d not in p_dates]
    bad += [m for m in months if m not in p_months]
    for v, u in unit_nums:
        if round(abs(v), 1) not in pool and round(abs(v), 2) not in pool:
            bad.append(f"{v:g}{u}")
    for v in plain:
        a = abs(v)
        if a == int(a) and (a <= 31 or 2000 <= a <= 2100):
            continue
        if round(a, 1) not in pool and round(a, 2) not in pool:
            bad.append(v)
    return bad
