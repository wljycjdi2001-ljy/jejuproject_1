"""화면 연기 시험: 시험용 데이터로 한 장 브리핑이 오류 없이 그려지고, 조건·질문이 연결되며, 작업 종료 시 폴더가 지워지는지."""
from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")
ROOT = Path(__file__).resolve().parents[1]


def _start():
    if not (ROOT / "data/synthetic/tb_local_currency.parquet").exists():
        pytest.skip("시험용 데이터 없음 (python -m src.seeder)")
    at = st_testing.AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    assert not at.exception
    next(b for b in at.button if b.label == "시험용 데이터로 둘러보기").click().run()
    assert not at.exception
    return at


def _btn(at, text):
    return next(b for b in at.button if text in b.label)


def test_briefing_shows_all_three_and_cleans_up():
    at = _start()
    md = " ".join(m.value for m in at.markdown)
    for title in ("① 이용 현황", "② 확인 필요 구역", "③ 예산 소진 전망"):
        assert title in md
    assert "제주 전체" in at.session_state.report.title
    assert len(at.session_state.screen.candidates) == 4
    rb, cmp_df = at.session_state.budget
    assert rb.dates["보통"] is not None and len(cmp_df) >= 3
    assert any("종합 보고서" in d.label for d in at.get("download_button"))
    sess_dir = at.session_state.sess.dir
    _btn(at, "모두 지우고 끝냅니다").click().run()      # [작업 종료]는 확인 칸을 연다
    assert not sess_dir.exists()


def test_region_filter_changes_report_and_candidates():
    at = _start()
    at.selectbox(key="f_region").select("노형동").run()
    assert not at.exception
    assert "노형동" in at.session_state.report.title
    at.selectbox(key="f_region").select("제주 전체").run()
    assert "제주 전체" in at.session_state.report.title


def test_budget_inputs_recalculate():
    at = _start()
    at.number_input(key="b_rate").set_value(7.0).run()
    assert not at.exception and at.session_state.budget[0].rate == 0.07


def test_question_fills_conditions():
    at = _start()
    at.text_input(key="question").input("노형동 업종별 현황 보여줘")
    next(b for b in at.button if b.label == "질문하기").click().run()
    assert not at.exception
    assert at.session_state.agent_run.mode == "기본 모드"
    assert at.session_state.f_region == "노형동"
    assert "노형동" in at.session_state.report.title


def test_public_data_without_upload():
    from src import public_data
    if not public_data.available():
        pytest.skip("공개 데이터 없음")
    at = st_testing.AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    _btn(at, "공개 데이터로 시작").click().run()
    assert not at.exception
    assert "공개 실데이터" in at.session_state.report.title


def test_other_tab_cleanup_shows_notice():
    """다른 창에서 새 작업을 시작해 이 창의 작업 공간이 지워져도, 오류 대신 안내 후 처음 화면으로."""
    import shutil
    at = _start()
    sess_dir = at.session_state.sess.dir
    at.session_state.con.close()
    del at.session_state["con"]
    shutil.rmtree(sess_dir)
    at.run()
    assert not at.exception
    assert any("다른 창에서" in w.value for w in at.warning)
