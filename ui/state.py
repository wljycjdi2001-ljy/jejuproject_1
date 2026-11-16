"""세션 상태: 작업 공간, DB 연결, 화면 이름, 위젯 값 유지."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from src.data_pipeline import connect_readonly
from src.session import CleanupError, new_session, purge_all

# 메뉴를 옮겨도 기본값으로 돌아가면 안 되는 조건 칸
KEEP = ("f_region", "r_kind", "r_focus", "b_total", "b_rate", "b_asof", "b_start", "b_manual", "b_remain")
KEEP_PREFIX = ("r_area_",)
# 데이터를 바꾸거나 작업을 끝낼 때 지우는 값
RESULTS = ("con", "report", "screen", "budget", "agent_run", "scroll", "hub_only", "ai_down",
           "demo", "period_value", "_dl") + KEEP


def _kept(k) -> bool:
    return k in KEEP or str(k).startswith(KEEP_PREFIX)


def persist_widgets() -> None:
    """Streamlit은 그려지지 않은 위젯의 값을 지우므로, 매 실행 맨 앞에서 다시 넣어 둔다."""
    for k in [k for k in st.session_state if _kept(k)]:
        st.session_state[k] = st.session_state[k]


def session():
    if "sess" not in st.session_state:
        st.session_state.sess = new_session()
        st.session_state.built = None
        left = st.session_state.sess.leftover
        if left:      # 이전 이용자의 폴더를 지우지 못했으면 숨기지 않고 알린다
            st.session_state.flash = ("error", "이전 작업 폴더를 지우지 못했습니다(다른 창에서 사용 중일 수 있음). "
                                               "프로그램을 모두 닫은 뒤 직접 지워 주세요: " + ", ".join(str(p) for p in left))
    return st.session_state.sess


def check_workspace() -> None:
    """다른 창(탭)에서 새 작업을 시작하면 이 창의 작업 공간이 지워진다(센터 PC 한 이용자 원칙).
    그때 오류 대신 안내를 띄우고 처음 화면으로 돌린다."""
    s = st.session_state.get("sess")
    if s is not None and not s.dir.exists():
        reset_results()
        st.session_state.pop("sess", None)
        st.session_state.built = None
        st.session_state.flash = ("warning", "다른 창에서 새 작업을 시작해 이 창의 작업 공간이 정리되었습니다. "
                                             "여기서 다시 시작하거나, 이 창을 닫아 주세요.")


def reset_results() -> None:
    con = st.session_state.pop("con", None)
    if con is not None:
        con.close()
    for k in [k for k in st.session_state if k in RESULTS or _kept(k)]:
        st.session_state.pop(k, None)


def end_session() -> None:
    reset_results()
    sess = st.session_state.pop("sess", None)
    st.session_state.built = None
    try:
        if sess is not None:
            sess.close()
        left = purge_all()
        if left:
            raise CleanupError("일부 작업 폴더를 지우지 못했습니다. 프로그램을 닫은 뒤 직접 지워 주세요: "
                               + ", ".join(str(p) for p in left))
        st.session_state.flash = ("success", "작업을 마쳤습니다. 올린 데이터와 결과를 모두 지웠습니다.")
    except CleanupError as e:
        st.session_state.flash = ("error", str(e))


def con():
    if "con" not in st.session_state:
        st.session_state.con = connect_readonly(db_path=session().db)
    return st.session_state.con


def q(sql: str) -> pd.DataFrame:
    return con().execute(sql).df()


def cached(slot: str, key, make):
    """내려받기 파일처럼 만드는 데 시간이 드는 것: 조건이 같으면 다시 만들지 않는다(자리마다 마지막 1건만 보관)."""
    store = st.session_state.setdefault("_dl", {})
    if slot not in store or store[slot][0] != key:
        store[slot] = (key, make())
    return store[slot][1]
