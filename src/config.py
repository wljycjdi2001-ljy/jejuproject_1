"""경로와 공통 설정."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Paths:
    data: Path

    @property
    def raw(self) -> Path:          # 센터 원본 (반출 불가, git 제외)
        return self.data / "raw"

    @property
    def synthetic(self) -> Path:    # 시험용 데이터 (재생성 가능, git 제외)
        return self.data / "synthetic"

    @property
    def mapping(self) -> Path:      # 지역·업종 연결표 (공개)
        return self.data / "mapping"

    @property
    def public(self) -> Path:       # 제주데이터허브 공개 데이터
        return self.data / "public"

    @property
    def processed(self) -> Path:
        return self.data / "processed"

    @property
    def db(self) -> Path:
        return self.processed / "tamna.duckdb"


def get_paths(data_dir: str | os.PathLike | None = None) -> Paths:
    base = data_dir or os.environ.get("TAMNA_DATA_DIR") or ROOT / "data"
    return Paths(Path(base))


CONFIG_DIR = ROOT / "config"

# 원본 테이블 이름 (명세서 v13)
LC_TABLE = "tb_local_currency"      # 1-32 탐나는전 이용 현황
BC_TABLE = "tb_bc_jeju_emd_v02"     # 1-08 카드 이용 현황(읍면동)_v02
MERCHANT_TABLE = "tb_merchant"      # 제주데이터허브 가맹점 현황 (형식은 원본 확인 후 확정)

LC_COLUMNS = [
    "pt_year", "pt_month", "base_ymd", "zip_code", "card_cd", "card_nm",
    "biz_cd", "biz_nm", "induty", "amount", "cnt", "emd", "mrkt_nm",
]
BC_COLUMNS = [
    "base_year_month", "pt_year", "pt_month", "dstrct_se", "city", "area_type",
    "bjd", "biz_cd", "biz_nm", "user_type", "tour_type", "age", "sex",
    "user_cnt", "use_cnt", "use_amt",
]
