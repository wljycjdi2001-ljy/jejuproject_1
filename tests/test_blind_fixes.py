"""블라인드 테스트(2026-11-19)에서 찾은 버그가 다시 생기지 않게 하는 시험."""
import threading

import duckdb
import pytest

from src import reports
from src.agent import planner
from src.config import get_paths
from src.data_pipeline import connect_readonly


@pytest.fixture(scope="module")
def con(data_dir):
    return duckdb.connect(str(get_paths(data_dir[0]).db), read_only=True)


# 1) 버튼을 빠르게 두 번 누르면 두 실행이 한 연결을 동시에 써서 ResourceInUseException으로 멈췄다.
#    화면은 실행(스레드)마다 cursor()를 쓴다 — 그 방식이 동시에 불려도 안전한지 확인.
def test_cursor_per_thread_survives_concurrent_queries(data_dir):
    base = connect_readonly(db_path=get_paths(data_dir[0]).db)
    errors = []

    def run():
        try:
            base.cursor().execute("SELECT count(*) FROM vw_lc_daily a, range(20) b").fetchone()
        except Exception as e:  # noqa: BLE001
            errors.append(type(e).__name__)

    ts = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == []
    with pytest.raises(duckdb.Error):          # 커서도 읽기 전용·외부 파일 차단을 그대로 따른다
        base.cursor().execute("SELECT * FROM read_csv('requirements.txt')")
    base.close()


# 2) '확인 필요한 곳'(조사 '이' 없음)을 못 알아듣고, 질문 속 동네를 무시했다.
@pytest.mark.parametrize("q", ["확인 필요한 곳 알려줘", "애월읍에서 확인 필요한 곳 알려줘", "수상한 결제 점검해줘"])
def test_screen_words_route_to_screening(con, q):
    run = planner.ask(con, q, use_ai=False)
    assert run.steps[0].tool == "compare_with_card" and run.page == "screen"


def test_screen_answer_keeps_only_asked_area(con):
    whole = planner.ask(con, "확인이 필요한 구역 찾아줘", use_ai=False)
    assert any("노형동" in a for a in whole.answer)
    run = planner.ask(con, "애월읍 확인이 필요한 구역 찾아줘", use_ai=False)
    assert run.screen_area == "애월읍"
    text = " ".join(run.answer)
    assert "애월읍" in text and "노형동" not in text and "연동" not in text


# 3) 데이터에 없는 해의 결제액을 물으면 '자료 없음' 대신 일반 안내만 나왔다.
def test_out_of_range_period_goes_to_report(con):
    run = planner.ask(con, "2030년 결제액 보여줘", use_ai=False)
    assert run.steps[0].tool == "make_report" and not run.results["make_report"].ok


# 4) 엑셀 '긴 표'에서 '기타 업종'이 1위로 나왔다(다른 표는 순위 없음).
def test_residual_rows_have_no_monthly_rank(con):
    r = reports.build_report(con, "area", "202401", "202412")
    other = r.applied[r.applied["구분"].isin(reports.RESIDUAL)]
    assert not other.empty and other["순위"].isna().all()
    assert (r.applied.loc[~r.applied["구분"].isin(reports.RESIDUAL), "순위"].dropna() >= 1).all()


# 5) '가린 이용자과' 같은 조사 오류
@pytest.mark.parametrize("word, expect", [("이용자", "와"), ("업종", "과"), ("시장", "과"), ("결제 수단", "과"),
                                          ("지역", "과")])
def test_josa(word, expect):
    assert reports.josa(word, "과", "와") == expect


# ---------------------------------------------------------------------------
# 2차 블라인드 테스트(2026-11-19)
# 6) 새 탭을 열기만 해도(작업 시작 전) 다른 탭의 작업 공간이 지워졌다.
def test_opening_page_does_not_wipe_other_workspace(tmp_path):
    from src.session import new_session
    working = new_session(tmp_path, purge=False)
    (working.dir / "x.txt").write_text("작업 중")
    opened = new_session(tmp_path, purge=False)          # 새 탭을 열기만 함
    assert working.dir.exists() and opened.dir.exists()
    assert opened.claim() == []                          # 새 탭에서 실제로 작업을 시작하면
    assert not working.dir.exists() and opened.dir.exists()


# 7) 데이터가 1개월뿐이어도 소진일을 단정적으로 보여 줬다.
def test_budget_flags_thin_data(data_dir):
    from datetime import date

    import pandas as pd

    from src import budget
    days = pd.Series(1e8, index=pd.date_range("2024-12-01", "2024-12-31"))
    rb = budget.calculate(None, 154e8, 0.1, date(2024, 12, 31), date(2024, 1, 1), series=days)
    assert rb.caution and "0으로" in rb.caution
    assert budget.summary_lines(rb)[0].startswith("⚠️ 참고용")


def test_budget_full_data_has_no_caution(con):
    from datetime import date

    from src import budget
    rb = budget.calculate(con, 154e8, 0.1, date(2024, 6, 30))
    assert rb.caution is None


# 8) 예산 0.1억이 '총 0억 원'으로 보였다.
@pytest.mark.parametrize("won, text", [(154e8, "154"), (0.1e8, "0.1"), (1234.5e8, "1,234.5")])
def test_fmt_eok(won, text):
    from src.budget import fmt_eok
    assert fmt_eok(won) == text


# 9) 질문 속 링크·굵게·수식이 그대로 해석됐다.
def test_plain_escapes_markdown():
    from ui.common import plain
    out = plain("<b>x</b> **굵게** [클릭](https://example.com) $x^2$ " + "가" * 300, limit=150)
    assert "&lt;b&gt;" in out and "<b>" not in out and out.endswith("…") and len(out) < 200


# 10) 동네·기간 없이 물으면 답변(전체 기간)과 ② 화면(고른 기간)의 개수가 달랐다 → 같은 pick 기준
def test_screen_answer_uses_period_from_question(con):
    run = planner.ask(con, "2024년 확인이 필요한 구역 찾아줘", use_ai=False)
    text = " ".join(run.answer)
    assert run.screen_period == ("202401", "202412")
    assert "서귀동" not in text and "노형동" in text          # 2023.11 후보는 빠진다


# 11) [작업 종료] 직후에도 내려받기 파일(Word·엑셀·그림)이 메모리에 남아 주소로 받을 수 있었다.
def test_end_session_drops_download_files_at_once(monkeypatch):
    from streamlit.runtime import media_file_manager as mfm
    from streamlit.runtime.memory_media_file_storage import MemoryMediaFileStorage

    from ui.state import drop_media_files
    mgr = mfm.MediaFileManager(MemoryMediaFileStorage("/media"))

    def add(session, data):                 # add()는 지금 실행 중인 창 id를 쓴다
        monkeypatch.setattr(mfm, "_get_session_id", lambda: session)
        mgr.add(data, "application/octet-stream", "c1", file_name="a.docx", is_for_static_download=True)
        return mgr._files_by_session_and_coord[session]["c1"]

    mine, other = add("me", b"my report"), add("other", b"other report")
    drop_media_files(mgr, "me")
    assert mine not in mgr._file_metadata          # 내 파일은 유예 없이 바로 사라진다
    assert other in mgr._file_metadata             # 다른 창이 지금 쓰는 파일은 남는다
