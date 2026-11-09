"""화면 연기 시험: 시험용 데이터로 각 화면이 오류 없이 그려지고, 작업 종료 시 폴더가 지워지는지."""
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


def test_home_report_screen_and_cleanup():
    at = _start()
    assert any("무엇을 할까요" in m.value for m in at.markdown)          # 홈 화면
    _btn(at, "현황 바로 보기").click().run()                              # 홈의 바로가기 → 보고서 화면
    assert not at.exception and at.session_state.report.bullets
    assert at.session_state.feature == "📝 현황 보고서"
    _btn(at, "보고서 만들기").click().run()
    assert not at.exception
    at.session_state.feature = "🔎 급증 구역 확인"
    at.run()
    _btn(at, "확인이 필요한 구역 찾기").click().run()
    assert not at.exception
    assert len(at.session_state.screen.candidates) == 4
    sess_dir = at.session_state.sess.dir
    _btn(at, "작업 종료").click().run()
    assert not sess_dir.exists()


def test_budget_page_runs():
    at = _start()
    _btn(at, "예산 계산하러 가기").click().run()
    assert at.session_state.feature == "⏱️ 예산 소진 계산"
    _btn(at, "계산하기").click().run()
    assert not at.exception
    rb, cmp_df = at.session_state.budget
    assert rb.dates["보통"] is not None and len(cmp_df) >= 3
    _btn(at, "작업 종료").click().run()


def test_question_box_runs_agent_and_opens_page():
    at = _start()
    at.text_input(key="question").input("확인이 필요한 구역 찾아줘")
    next(b for b in at.button if b.label == "질문하기").click().run()
    assert not at.exception
    run = at.session_state.agent_run
    assert run.mode == "기본 모드" and run.page == "screen"
    assert at.session_state.feature == "🔎 급증 구역 확인"
    assert len(at.session_state.screen.candidates) == 4
    _btn(at, "작업 종료").click().run()


def test_public_data_without_upload():
    from src import public_data
    if not public_data.available():
        pytest.skip("공개 데이터 없음")
    at = st_testing.AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    _btn(at, "공개 데이터로 시작").click().run()
    assert not at.exception
    _btn(at, "보고서 만들기").click().run()
    assert not at.exception
    assert "공개 실데이터" in at.session_state.report.title
