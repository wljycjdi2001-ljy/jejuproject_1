"""🤖 질문창과 에이전트 답변."""
from __future__ import annotations

from datetime import date

import streamlit as st

from src import reports
from src.agent import llm, planner, tools as agent_tools

from . import state
from .common import md, plain


def _apply(run) -> None:
    """도구 결과에 맞춰 화면의 조건 칸을 맞춘다(화면이 같은 결과를 다시 그리도록)."""
    for name, res in run.results.items():
        if res.local is None:
            continue
        a = res.args
        if name == "make_report" and a.get("kind") in reports.HUB_KINDS:    # 공개 실데이터 화면에서만
            if not st.session_state.get("hub_only"):
                continue
            kind = a["kind"]
            st.session_state.r_kind = kind
            st.session_state[f"r_area_{kind}"] = a.get("area") or ("전체 업종" if kind == "hub_users" else "전체 이용자")
            st.session_state.period_value = (a["start"], a["end"])
            continue
        if name == "make_report" and a.get("kind") in reports.LC_KINDS:    # 탐나는전 화면
            st.session_state.r_kind = a["kind"]
            st.session_state.f_region = a.get("area") or reports.ALL
            st.session_state.period_value = (a["start"], a["end"])
        elif name in ("compare_with_card", "check_daily"):
            st.session_state.screen = res.local
            # 아래 ② 화면을 답변과 같은 범위로 맞춘다: 동네가 없으면 제주 전체, 기간이 없으면 데이터 전체 기간
            # (답변은 전체 기간인데 화면은 고른 기간만 보여 주면 개수가 서로 달랐다 — 2차 블라인드 테스트)
            st.session_state.f_region = run.screen_area or reports.ALL
            ms = reports.months(state.con())
            s, e = run.screen_period or (ms[0], ms[-1])
            s, e = max(s, ms[0]), min(e, ms[-1])          # 데이터 밖 기간은 데이터 안으로 맞춘다
            st.session_state.period_value = (s, e) if s <= e else (ms[0], ms[-1])
        elif name == "budget_calc":
            st.session_state.b_total = float(a["budget_eok"])
            st.session_state.b_rate = float(a["rate_pct"])
            st.session_state.b_asof = date.fromisoformat(a["as_of"])
            st.session_state.b_start = date(st.session_state.b_asof.year, 1, 1)
            st.session_state.b_manual = False


def ask_box(hub: bool = False) -> None:
    """hub=True: 업로드 없이 공개 실데이터만 볼 때."""
    ai_down = st.session_state.get("ai_down")      # 이번 작업에서 AI 연결이 실패했으면 다시 시도하지 않음
    ai_on = llm.available() and not ai_down
    mode = (f"🟢 AI 모드 ({llm.models()[0]})" if ai_on else
            "⚪ 기본 모드 (AI 연결 안 됨)" if ai_down else "⚪ 기본 모드 (외부 AI 없음)")
    with st.form("ask", border=False):
        qc, bc = st.columns([7, 1], vertical_alignment="bottom")
        hint = ("예: 외국인 이용자 비중 알려줘 · 면세점 이용자 구성 · 도민 업종별 소비" if hub else
                "예: 노형동 업종별 현황 · 확인이 필요한 구역 찾아줘 · 적립률 7%면 예산 언제 바닥나?")
        question = qc.text_input(f"🤖 무엇이든 물어보세요 · {mode} · 숫자는 모두 이 PC에서 계산합니다", key="question",
                                 placeholder=hint)
        asked = bc.form_submit_button("질문하기", type="primary", use_container_width=True)
    if not (asked and question.strip()):
        return
    sess = state.session()
    with st.spinner("에이전트가 실행 계획을 세우고 도구를 실행하는 중입니다..."):
        run = planner.ask(None if hub else state.con(), question, db_path=None if hub else sess.db,
                          log_path=sess.dir / "ai_log.jsonl", use_ai=ai_on, hub=hub)
    if ai_on and run.mode == "기본 모드":
        st.session_state.ai_down = run.note
    st.session_state.agent_run = run
    _apply(run)
    mr = run.results.get("make_report")
    other_data = mr is not None and mr.args.get("kind") in reports.HUB_KINDS and not hub
    if any(r.ok for r in run.results.values()) and not other_data:   # 실패했거나 공개 데이터 답이면 답변 칸에 머문다
        st.session_state.scroll = run.page          # 결과가 있는 구역으로 화면을 내린다
    st.rerun()


def panel() -> None:
    run = st.session_state.get("agent_run")
    if run is None:
        return
    with st.container(border=True):
        h1, h2 = st.columns([5, 1.4])
        # 질문은 이용자가 쓴 글 그대로(마크다운으로 해석하지 않고, 너무 길면 줄여서) 보여 준다
        h1.markdown(f"<div><b>🤖 에이전트 답변</b> — “{plain(run.question, limit=150)}”</div>",
                    unsafe_allow_html=True)
        h2.caption(f"{run.mode}" + (f" · AI 호출 {run.ai_calls}회" if run.ai_calls else ""))
        if run.note:
            st.caption("ℹ️ " + run.note)
        hub = bool(st.session_state.get("hub_only"))
        main = {"report": "make_report", "budget": "budget_calc"}.get(run.page)
        done = main in run.results and run.results[main].ok and run.results[main].local is not None
        is_hub = done and main == "make_report" and run.results[main].args.get("kind") in reports.HUB_KINDS
        if run.mode == "기본 모드" and done and not hub and not is_hub:
            where = {"report": "① 이용 현황", "budget": "③ 예산 소진 전망"}[run.page]
            st.markdown(f"아래 **{where}**에 결과를 맞춰 두었습니다. 조건을 바꾸면 바로 다시 계산합니다.")
        elif run.mode == "기본 모드" and hub and done:
            st.markdown("아래 보고서에 결과를 맞춰 두었습니다. 왼쪽 조건을 바꾸면 바로 다시 계산합니다.")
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
