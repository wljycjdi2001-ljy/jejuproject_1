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
    assert any("자동 요약" in h.value for h in at.header)
    make = next(b for b in at.button if b.label == "보고서 만들기")
    make.click().run()
    assert not at.exception
    assert at.session_state.report.bullets
    sess_dir = at.session_state.sess.dir
    end = next(b for b in at.button if "작업 종료" in b.label)
    end.click().run()
    assert not sess_dir.exists()
