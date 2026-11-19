"""TamnaWatch 화면 — 조립만 한다. 화면 조각은 ui/ 폴더에 있다.

구조 (한 화면, 위에서 아래로 읽으면 끝):
  [머리글]  TamnaWatch · 지금 쓰는 데이터 · 다른 파일 / 작업 종료
  [질문창]  🤖 무엇이든 물어보세요
  [조건]    지역 · 기간 (한 번만 고름)
  [답 카드] 이용 현황 | 확인 필요 구역 | 예산 소진 전망  + 종합 보고서 받기
  [자세히]  ① 이용 현황 → ② 확인 필요 구역 → ③ 예산 소진 전망

실행: streamlit run app.py   (Windows는 run.bat, macOS는 run.sh)
"""
from __future__ import annotations

import streamlit as st

from ui import agent, briefing, landing, report, state
from ui.common import inject_css

st.set_page_config(page_title="TamnaWatch", page_icon="📊", layout="wide", initial_sidebar_state="collapsed")
state.persist_widgets()
inject_css()
state.check_workspace()
state.session()

built = bool(st.session_state.get("built"))
hub_only = bool(st.session_state.get("hub_only")) and not built


# ---------------------------------------------------------------------------
# 머리글: 제목 · 지금 쓰는 데이터 · 버튼
def _status() -> tuple[str, dict, int]:
    if hub_only:
        return "📂 제주데이터허브 공개 실데이터 (업로드 없음)", {}, 0
    if not built:
        return "탐나는전 데이터 → 반출 가능한 보고서·그래프", {}, 0
    dq = dict(state.q("SELECT metric, value FROM vw_data_quality").itertuples(index=False))
    bc_months = int(state.q("SELECT count(DISTINCT ym) n FROM vw_bc_monthly_area")["n"][0])

    def ym(v):
        v = (v or "").replace("-", "")
        return f"{v[2:4]}.{v[4:6]}" if len(v) >= 6 else "-"
    demo = st.session_state.get("demo")
    src = "시험용(가상) 데이터" if demo else f"올린 파일 {len(state.session().files())}개"
    lc_months = int(float(dq.get("lc_months") or 0))
    text = (f"✅ {src} · 탐나는전 {lc_months}개월({ym(dq.get('lc_date_min'))}~{ym(dq.get('lc_date_max'))})"
            + (f" · 카드 {bc_months}개월({ym(dq.get('bc_ym_min'))}~{ym(dq.get('bc_ym_max'))})" if bc_months
               else " · 카드 데이터 없음")
            + ("  <span style='color:#B45309'>· 실제 수치 아님</span>" if demo else ""))
    return text, dq, bc_months


status, dq, bc_months = _status()
head, btns = st.columns([3, 1.4], vertical_alignment="center")
head.markdown(f"<div class='tw-title'>📊 TamnaWatch</div><div class='tw-sub'>{status}</div>", unsafe_allow_html=True)
if built or hub_only:
    b1, b2 = btns.columns(2)
    if built:
        with b1.popover("📂 다른 파일", use_container_width=True):
            landing.upload_box("again")
            if st.button("시험용 데이터로 둘러보기", use_container_width=True, key="again_demo"):
                landing.start_demo()
    else:
        b1.button("← 처음으로", use_container_width=True, on_click=state.reset_results)
    # 한 번 누르면 되돌릴 수 없으므로 확인을 한 번 더 받는다(2차 블라인드 테스트)
    with b2.popover("🧹 작업 종료", use_container_width=True,
                    help="올린 데이터와 결과를 모두 지웁니다. 센터 규칙에 따라 퇴실 전에 꼭 눌러 주세요."):
        st.markdown("**올린 데이터와 결과를 모두 지울까요?**")
        st.caption("지운 뒤에는 되돌릴 수 없습니다. 필요한 보고서·그림은 먼저 내려받아 두세요.")
        st.button("네, 모두 지우고 끝냅니다", type="primary", on_click=state.end_session,
                  use_container_width=True, key="end_confirm")

if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)

if hub_only:
    agent.ask_box(hub=True)
    agent.panel()
    report.render(hub_only=True)
    st.stop()
if not built:
    landing.render()
    st.stop()


# ---------------------------------------------------------------------------
# 질문창 · 한 장 브리핑
agent.ask_box()
agent.panel()
briefing.render(dq, bc_months)
if st.session_state.get("scroll") in briefing.SEC:
    briefing.scroll_to(st.session_state.pop("scroll"))
