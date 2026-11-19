"""브라우저 자동 시험(Playwright) 준비.

- 시험마다 쓰는 앱 서버를 따로 띄운다: 데이터 폴더는 임시 폴더(TAMNA_DATA_DIR)라 실제 data/sessions는 건드리지 않는다.
- 브라우저는 새로 내려받지 않고 Windows에 있는 Edge를 쓴다(--browser-channel로 바꿀 수 있음).
- 센터 PC에는 Playwright를 설치하지 않는다(requirements-dev.txt). 설치돼 있지 않으면 이 폴더는 건너뛴다.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def e2e_data(tmp_path_factory) -> Path:
    if not (ROOT / "data/synthetic/tb_local_currency.parquet").exists():
        pytest.skip("시험용 데이터 없음 (python -m src.seeder)")
    d = tmp_path_factory.mktemp("e2e_data")
    for sub in ("mapping", "synthetic", "public"):
        if (ROOT / "data" / sub).exists():
            shutil.copytree(ROOT / "data" / sub, d / sub)
    return d


@pytest.fixture(scope="session")
def thin_csvs(tmp_path_factory) -> list[str]:
    """2024년 12월 한 달치만 있는 업로드 파일(데이터가 적을 때 '참고용' 경고 시험)."""
    d = tmp_path_factory.mktemp("thin")
    out = []
    for name, src in (("lc_202412.csv", "tb_local_currency"), ("bc_202412.csv", "tb_bc_jeju_emd_v02")):
        p = d / name
        duckdb.sql(f"COPY (SELECT * FROM '{(ROOT / 'data/synthetic' / src).as_posix()}.parquet' "
                   f"WHERE pt_year='2024' AND pt_month IN ('12','012')) TO '{p.as_posix()}' (HEADER)")
        out.append(str(p))
    return out


@pytest.fixture(scope="session")
def app_url(e2e_data):
    port = _free_port()
    env = {**os.environ, "TAMNA_DATA_DIR": str(e2e_data), "TAMNA_AI": "off", "PYTHONUTF8": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true",
         "--server.port", str(port), "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            if urllib.request.urlopen(url + "/_stcore/health", timeout=1).status == 200:
                break
        except OSError:
            time.sleep(0.5)
    else:
        proc.kill()
        pytest.fail("앱 서버가 60초 안에 뜨지 않았습니다")
    yield url
    proc.terminate()
    proc.wait(10)


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args, pytestconfig):
    # --browser-channel을 따로 주지 않으면 Windows 기본 Edge를 쓴다(브라우저 내려받기 불필요)
    if not pytestconfig.getoption("--browser-channel", None):
        return {**browser_type_launch_args, "channel": "msedge"}
    return browser_type_launch_args


@pytest.fixture
def page(page):
    page.set_default_timeout(60_000)
    page.set_viewport_size({"width": 1600, "height": 1000})
    return page
