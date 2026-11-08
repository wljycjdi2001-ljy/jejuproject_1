"""화면 연기 시험: 시험용 데이터로 요약까지 오류 없이 그려지고, 작업 종료 시 폴더가 지워지는지."""
from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")


def test_demo_summary_and_cleanup():
    root = Path(__file__).resolve().parents[1]
    if not (root / "data/synthetic/tb_local_currency.parquet").exists():
        pytest.skip("시험용 데이터 없음 (python -m src.seeder)")
    at = st_testing.AppTest.from_file(str(root / "app.py"), default_timeout=120).run()
    assert not at.exception
    demo = next(b for b in at.button if b.label == "시험용 데이터로 둘러보기")
    demo.click().run()
    assert not at.exception
    assert any("한눈에 보기" in m.value for m in at.markdown)
    # 추천 버튼 한 번으로 보고서가 만들어진다
    sug = next(b for b in at.button if "업종별 현황 보기" in b.label)
    sug.click().run()
    assert not at.exception
    assert at.session_state.report.bullets
    make = next(b for b in at.button if b.label == "보고서 만들기")
    make.click().run()
    assert not at.exception
    # 추천 버튼으로 급증 구역 찾기
    scr = next(b for b in at.button if "확인이 필요한 구역 찾기" in b.label)
    scr.click().run()
    assert not at.exception
    assert len(at.session_state.screen.candidates) == 4
    sess_dir = at.session_state.sess.dir
    end = next(b for b in at.button if "작업 종료" in b.label)
    end.click().run()
    assert not sess_dir.exists()


def test_budget_tab_runs():
    root = Path(__file__).resolve().parents[1]
    if not (root / "data/synthetic/tb_local_currency.parquet").exists():
        pytest.skip("시험용 데이터 없음")
    at = st_testing.AppTest.from_file(str(root / "app.py"), default_timeout=120).run()
    next(b for b in at.button if b.label == "시험용 데이터로 둘러보기").click().run()
    at.session_state.feature = "⏱️ 예산 소진 계산"
    at.run()
    next(b for b in at.button if b.label == "계산하기").click().run()
    assert not at.exception
    rb, cmp_df = at.session_state.budget
    assert rb.dates["보통"] is not None and len(cmp_df) >= 3
    next(b for b in at.button if "작업 종료" in b.label).click().run()
