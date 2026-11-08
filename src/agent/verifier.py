"""숫자 대조: AI가 쓴 문장 속 숫자가 도구 결과에 실제로 있는지 확인한다.

- 문장에서 숫자(정수·소수·날짜의 각 부분)를 뽑는다.
- 도구 결과(AI에 보낸 요약)에 있는 숫자 집합과 비교한다. 반올림(소수 1자리)·부호 차이는 허용.
- 1~31 같은 작은 정수(순위·월·일·'3곳')와 연도는 흔해서 대조에서 뺀다.
"""
from __future__ import annotations

import json
import re

NUM = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?")


def numbers(text: str) -> list[float]:
    out = []
    for m in NUM.findall(text):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def _pool(views: list) -> set[float]:
    pool = set()
    for v in numbers(json.dumps(views, ensure_ascii=False, default=str)):
        pool.update({round(abs(v), 1), round(abs(v)), round(abs(v), 2)})
    return pool


def check(text: str, views: list) -> list[float]:
    """도구 결과에 없는 숫자 목록 (비어 있으면 통과)."""
    pool = _pool(views)
    bad = []
    for v in numbers(text):
        a = abs(v)
        if a <= 31 and a == int(a):          # 순위·월·일·개수
            continue
        if 2000 <= a <= 2100 and a == int(a):   # 연도
            continue
        if round(a, 1) in pool or round(a) in pool or round(a, 2) in pool:
            continue
        bad.append(v)
    return bad
