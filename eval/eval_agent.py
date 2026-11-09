"""AI 모드 도구 선택 정답률 (시험용 데이터). 실행: python -m eval.eval_agent [모델 이름 ...]

질문마다 '처음 고른 도구'가 기대한 도구인지, 답변이 숫자 대조를 통과했는지, 걸린 시간을 잰다.
외부 AI(Gemini)를 실제로 부르므로 API 비용이 조금 든다(질문당 약 10원).
"""
from __future__ import annotations

import os
import sys
import time

import duckdb

from src.agent import llm, planner
from src.config import get_paths

CASES = [
    ("노형동에서 어떤 업종이 많이 늘었어?", {"make_report"}),
    ("전통시장 결제 비중이 어떻게 변했는지 정리해줘", {"make_report"}),
    ("먹깨비 배달앱 이용 추이 알려줘", {"make_report"}),
    ("동지역이랑 읍면 지역 결제 비중 비교해줘", {"make_report"}),
    ("평소랑 다르게 결제가 튄 곳 찾아줘", {"compare_with_card", "check_daily"}),
    ("귀금속점 같은 업종에서 이상한 곳 있어?", {"check_daily", "compare_with_card"}),
    ("적립률을 7%로 낮추면 예산이 언제 바닥나?", {"budget_calc"}),
    ("이 데이터에 뭐가 들어 있어?", {"data_summary"}),
]


def main(model_names: list[str]) -> None:
    db = get_paths().db
    con = duckdb.connect(str(db), read_only=True)
    for m in model_names:
        os.environ["GEMINI_MODEL"] = m
        ok_tool = ok_num = 0
        times = []
        print(f"\n=== {m} ===")
        for q, expect in CASES:
            t = time.time()
            run = planner.ask(con, q, db_path=db)
            dt = time.time() - t
            times.append(dt)
            first = next((s.tool for s in run.steps if s.tool), None)
            good_tool = first in expect
            good_num = run.mode == "AI 모드" and "모두 일치" in run.steps[-1].thought
            ok_tool += good_tool
            ok_num += good_num
            print(f"{'✓' if good_tool else '✗'} {'✓' if good_num else '✗'} {dt:4.1f}s {run.mode} "
                  f"도구={[s.tool for s in run.steps if s.tool]} | {q}")
            if run.note:
                print("   note:", run.note)
            if not good_num and run.mode == "AI 모드":
                print("   ", run.steps[-1].thought[:120])
        print(f"도구 선택 {ok_tool}/{len(CASES)}, 숫자 대조 통과 {ok_num}/{len(CASES)}, 평균 {sum(times)/len(times):.1f}s")


if __name__ == "__main__":
    main(sys.argv[1:] or list(llm.MODELS[:1]))
