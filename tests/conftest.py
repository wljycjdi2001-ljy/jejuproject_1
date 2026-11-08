import os
import shutil

os.environ["TAMNA_AI"] = "off"   # 시험 중에는 외부 AI를 부르지 않는다

import pytest

from src.config import ROOT
from src.data_pipeline import build


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory):
    """시험용 데이터로 만든 독립 데이터 폴더 (프로젝트 data/는 건드리지 않음)."""
    d = tmp_path_factory.mktemp("data")
    shutil.copytree(ROOT / "data" / "mapping", d / "mapping")
    quality = build("synthetic", d)
    return d, quality
