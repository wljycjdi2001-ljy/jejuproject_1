"""🤖 질문창과 에이전트 답변."""
from __future__ import annotations

from datetime import date

import streamlit as st

from src import reports
from src.agent import llm, planner, tools as agent_tools

from . import state
from .common import md


def _apply(run) -> None:
    """도구 결과에 맞춰 브리핑의 조건 줄을 맞춘다(화면이 같은 결과를 다시 그리도록)."""
    for name, res in run.results.items():
        if res.local is None:
            continue
        a = res.args
        if name == "make_report" and a.get("kind") in reports.LC_KINDS:    # 공개 실데이터 보고서는 답변 글로만
            st.session_state.r_kind = a["kind"]
            st.session_state.f_region = a.get("area") or reports.ALL
            st.session_state.period_value = (a["start"], a["end"])
        elif name in ("compare_with_card", "check_daily"):
            st.session_state.screen = res.local
        elif name == "budget_calc":
            st.session_state.b_total = float(a["budget_eok"])
            st.session_state.b_rate = float(a["rate_pct"])
            st.session_state.b_asof = date.fromisoformat(a["as_of"])
            st.session_state.b_start = date(st.session_state.b_asof.year, 1, 1)
            st.session_state.b_manual = False


def ask_box() -> None:
    ai_down = st.session_state.get("ai_down")      # 이번 작업에서 AI 연결이 실패했으면 다시 시도하지 않음
    ai_on = llm.available() and not ai_down
    mode = (f"🟢 AI 모드 ({llm.models()[0]})" if ai_on else
            "⚪ 기본 모드 (AI 연결 안 됨)" if ai_down else "⚪ 기본 모드 (외부 AI 없음)")
    with st.form("ask", border=False):
        qc, bc = st.columns([7, 1], vertical_alignment="bottom")
        question = qc.text_input(f"🤖 무엇이든 물어보세요 · {mode} · 숫자는 모두 이 PC에서 계산합니다", key="question",
                                 placeholder="예: 노형동 업종별 현황 · 확인이 필요한 구역 찾아줘 · 적립률 7%면 예산 언제 바닥나?")
        asked = bc.form_submit_button("질문하기", type="primary", use_container_width=True)
    if not (asked and question.strip()):
        return
    sess = state.session()
    with st.spinner("에이전트가 실행 계획을 세우고 도구를 실행하는 중입니다..."):
        run = planner.ask(state.con(), question, db_path=sess.db, log_path=sess.dir / "ai_log.jsonl", use_ai=ai_on)
    if ai_on and run.mode == "기본 모드":
        st.session_state.ai_down = run.note
    st.session_state.agent_run = run
    _apply(run)
    st.session_state.scroll = run.page              # 결과가 있는 구역으로 화면을 내린다
    st.rerun()


def panel() -> None:
    run = st.session_state.get("agent_run")
    if run is None:
        return
    with st.container(border=True):
        h1, h2 = st.columns([5, 1.4])
        h1.markdown(md(f"**🤖 에이전트 답변** — “{run.question}”"))
        h2.caption(f"{run.mode}" + (f" · AI 호출 {run.ai_calls}회" if run.ai_calls else ""))
        if run.note:
            st.caption("ℹ️ " + run.note)
        hub = run.results.get("make_report") and run.results["make_report"].args.get("kind") in reports.HUB_KINDS
        if run.mode == "기본 모드" and run.page in ("report", "budget") and not hub:
            where = {"report": "① 지금 어떤가", "budget": "③ 예산은 언제 바닥나나"}[run.page]
            st.markdown(f"아래 **{where}**에 결과를 맞춰 두었습니다. 조건을 바꾸면 바로 다시 계산합니다.")
        else:
            st.markdown(md("\n".join(f"- {a.lstrip('-• ').strip()}" for a in run.answer)))
        if "query_data" in run.results and run.results["query_data"].ok:
            st.dataframe(run.results["query_data"].local, hide_index=True, use_container_width=True, height=240)
            st.caption("🔒 조회 결과는 화면 확인용입니다(반출·AI 전송 안 함).")
        with st.expander(f"실행 과정 보기 ({len(run.steps)}단계)"):
            for i, s_ in enumerate(run.steps, 1):
                tool = agent_tools.SPECS.get(s_.tool, {}).get("title", "") if s_.tool else ""
                args = ", ".join(f"{k}={v}" for k, v in s_.args.items() if v not in (None, ""))
                line = f"**{i}.** {s_.thought}"
                if tool:
                    line += f"  \n　→ 도구 **{tool}**" + (f" ({args})" if args else "") + f"  \n　→ 결과: {s_.result}"
                st.markdown(md(line))
            st.caption("외부 AI에는 질문, 컬럼 설명, 비율·증감률·순위·날짜만 보냅니다. 합계·원본은 보내지 않습니다.")
