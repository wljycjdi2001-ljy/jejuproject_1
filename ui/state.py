"""세션 상태: 작업 공간, DB 연결, 화면 이름, 위젯 값 유지."""
from __future__ import annotations

import threading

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
    """이 창의 작업 공간. 페이지를 열 때는 만들기만 하고 다른 작업 공간은 지우지 않는다(claim 참고)."""
    if "sess" not in st.session_state:
        st.session_state.sess = new_session(purge=False)
        st.session_state.built = None
    return st.session_state.sess


def claim() -> None:
    """새 작업을 시작할 때 부른다: 이 창의 작업 공간만 남기고 이전 이용자·다른 창의 작업 공간을 지운다."""
    left = session().claim()
    if left:      # 이전 이용자의 폴더를 지우지 못했으면 숨기지 않고 알린다
        st.session_state.flash = ("error", "이전 작업 폴더를 지우지 못했습니다(다른 창에서 사용 중일 수 있음). "
                                           "프로그램을 모두 닫은 뒤 직접 지워 주세요: " + ", ".join(str(p) for p in left))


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


def _drop_media() -> None:
    """이 창이 만든 내려받기 파일(Word·엑셀·그림)을 메모리에서 바로 지운다.

    Streamlit은 화면에서 사라진 내려받기 파일을 '한 번 더 실행될 때까지' 남겨 둔다(늦게 누른 내려받기를
    살리려는 유예). 그래서 [작업 종료] 직후에도 파일 주소를 알면 잠깐 내려받을 수 있었다(2차 블라인드 테스트).
    이 창의 참조를 끊고, 어느 창에서도 쓰지 않는 파일을 유예 없이 지운다(센터 PC 한 이용자 원칙)."""
    try:
        from streamlit.runtime import Runtime
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        ctx = get_script_run_ctx()
        if ctx is None or not Runtime.exists():
            return
        drop_media_files(Runtime.instance().media_file_mgr, ctx.session_id)
    except Exception:  # noqa: BLE001 — 지우기에 실패해도 다음 실행 때 Streamlit이 지운다
        pass


def drop_media_files(mgr, session_id: str) -> None:
    """mgr(MediaFileManager)에서 session_id의 참조를 끊고 아무도 쓰지 않는 파일을 바로 지운다.
    내부 API를 쓰므로 Streamlit을 올리면 tests/test_blind_fixes.py가 먼저 알려 준다."""
    with mgr._lock:
        mgr._files_by_session_and_coord.pop(session_id, None)
        for fid in mgr._get_inactive_file_ids():
            mgr._delete_file(fid)


def end_session() -> None:
    _drop_media()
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


_run_local = threading.local()


def con():
    """이번 실행(rerun) 전용 DB 커서.

    Streamlit은 버튼을 빠르게 두 번 누르면 앞 실행이 끝나기 전에 새 실행을 다른 스레드에서 시작한다.
    DuckDB 연결 하나는 한 번에 한 쿼리만 받으므로(동시에 부르면 ResourceInUseException),
    세션의 기본 연결은 하나만 열고 실행(스레드)마다 cursor()로 따로 쓴다.
    커서는 같은 DB를 공유하므로 읽기 전용·외부 접근 차단 설정도 그대로 따른다."""
    if "con" not in st.session_state:
        st.session_state.con = connect_readonly(db_path=session().db)
    base = st.session_state.con
    if getattr(_run_local, "base", None) is not base:
        _run_local.base = base
        _run_local.cur = base.cursor()
    return _run_local.cur


def q(sql: str) -> pd.DataFrame:
    return con().execute(sql).df()


def cached(slot: str, key, make):
    """내려받기 파일처럼 만드는 데 시간이 드는 것: 조건이 같으면 다시 만들지 않는다(자리마다 마지막 1건만 보관)."""
    store = st.session_state.setdefault("_dl", {})
    if slot not in store or store[slot][0] != key:
        store[slot] = (key, make())
    return store[slot][1]
