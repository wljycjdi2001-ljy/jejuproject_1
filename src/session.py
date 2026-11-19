"""이용자 작업 공간: 올린 CSV와 데이터베이스를 이용자별 폴더에 두고, 끝나면 지운다.

센터 규칙: 반출 승인 자료 외의 데이터는 이용자 퇴실 후 모두 삭제한다.
→ 같은 PC를 쓰는 다음 이용자에게 이전 이용자의 데이터·결과가 보이지 않도록,
  작업이 끝나면(또는 오래된 작업 공간은 다음 실행 때) 폴더째 삭제한다.
  삭제에 실패하면 조용히 넘어가지 않고 오류를 낸다(화면에 "직접 지워 주세요" 안내).
"""
from __future__ import annotations

import hashlib
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import get_paths
from .data_pipeline import DEFAULT_MAPPING, build_from_files, classify

STALE_HOURS = 12
ENCODINGS = ("utf-8-sig", "cp949")   # 센터 CSV는 UTF-8. 엑셀에서 다시 저장한 파일은 CP949일 수 있음


class CleanupError(RuntimeError):
    """작업 공간을 지우지 못했을 때 (Windows에서 파일이 열려 있는 경우 등)."""


def sessions_root(data_dir=None) -> Path:
    return get_paths(data_dir).data / "sessions"


def to_utf8(content: bytes) -> bytes:
    """CSV 내용을 UTF-8로 맞춘다. 읽을 수 없으면 ValueError."""
    for enc in ENCODINGS:
        try:
            return content.decode(enc).encode("utf-8")
        except UnicodeDecodeError:
            continue
    raise ValueError("파일 글자 인코딩을 알 수 없습니다. 센터에서 받은 CSV를 그대로 올려 주세요.")


@dataclass
class Session:
    id: str
    dir: Path
    _hashes: dict[str, str] = field(default_factory=dict)
    leftover: list[Path] = field(default_factory=list)   # 시작할 때 지우지 못한 이전 작업 폴더(화면에 알림)

    @property
    def uploads(self) -> Path:
        return self.dir / "uploads"

    @property
    def db(self) -> Path:
        return self.dir / "processed" / "tamna.duckdb"

    def save_upload(self, name: str, content: bytes) -> Path | None:
        """올린 파일을 저장한다. 내용이 똑같은 파일을 다시 올리면 무시하고 None을 돌려준다.

        이름이 같아도 내용이 다르면(예: 센터 기본 파일명으로 여러 달을 받은 경우) 번호를 붙여 따로 저장한다.
        """
        safe = Path(name).name or "upload.csv"
        if not safe.lower().endswith(".csv"):
            raise ValueError(f"{safe}: 센터 PC에는 CSV 파일만 넣을 수 있습니다.")
        data = to_utf8(content)
        digest = hashlib.sha256(data).hexdigest()
        if digest in self._hashes.values():
            return None
        self.uploads.mkdir(parents=True, exist_ok=True)
        path, stem, k = self.uploads / safe, Path(safe).stem, 1
        while path.exists():
            k += 1
            path = self.uploads / f"{stem}_{k}.csv"
        path.write_bytes(data)
        self._hashes[path.name] = digest
        return path

    def clear_uploads(self) -> None:
        """올린 파일을 모두 지운다. 화면의 업로드 목록과 폴더 내용을 다시 맞출 때 쓴다."""
        if self.uploads.exists():
            _remove(self.uploads)
        self._hashes.clear()

    def files(self) -> list[Path]:
        return sorted(self.uploads.glob("*.csv")) if self.uploads.exists() else []

    def build(self, mapping_dir: Path = DEFAULT_MAPPING, region_xwalk: Path | None = None) -> dict:
        lc, bc, _ = classify(self.files())
        return build_from_files(lc, bc, self.db, mapping_dir=mapping_dir,
                                region_xwalk=region_xwalk or mapping_dir / "region_crosswalk.csv",
                                source="upload")

    def claim(self) -> list[Path]:
        """이 작업 공간만 남기고 나머지(이전 이용자·다른 창의 작업 공간)를 지운다. 지우지 못한 폴더 목록을 돌려준다.

        센터 PC는 한 번에 한 이용자만 쓴다. 다만 지우는 시점은 '새 작업을 실제로 시작할 때'여야 한다:
        페이지를 열기만 해도 지우면, 브라우저 탭을 하나 더 열거나 run.bat를 다시 눌렀을 때
        작업 중이던 데이터가 사라진다(2차 블라인드 테스트에서 발견)."""
        return _purge(self.dir.parent, keep=self.dir)

    def close(self) -> None:
        """작업 공간 전체 삭제. 열려 있는 DB 연결을 먼저 닫아야 한다. 실패하면 CleanupError."""
        _remove(self.dir)


def _remove(d: Path, retries: int = 3) -> None:
    for i in range(retries):
        shutil.rmtree(d, ignore_errors=True)
        if not d.exists():
            return
        time.sleep(0.5 * (i + 1))   # Windows: 파일 잠금이 풀릴 때까지 잠시 기다림
    raise CleanupError(f"작업 폴더를 지우지 못했습니다. 프로그램을 닫은 뒤 직접 지워 주세요: {d}")


def new_session(data_dir=None, *, purge: bool = True) -> Session:
    """새 작업 공간. purge=True면 남아 있는 이전 작업 공간을 모두 지운다
    (브라우저를 새로고침하거나 [작업 종료]를 누르지 않고 떠난 경우).
    화면은 purge=False로 만들고, 새 작업을 시작할 때 Session.claim()으로 지운다."""
    failed = purge_all(data_dir) if purge else []
    sid = uuid.uuid4().hex[:12]
    d = sessions_root(data_dir) / sid
    d.mkdir(parents=True)
    return Session(sid, d, leftover=failed)


def purge_all(data_dir=None, keep: Path | None = None) -> list[Path]:
    """keep을 뺀 모든 작업 공간을 지운다. 지우지 못한 폴더 목록을 돌려준다."""
    return _purge(sessions_root(data_dir), keep)


def _purge(root: Path, keep: Path | None = None) -> list[Path]:
    failed: list[Path] = []
    if not root.exists():
        return failed
    for d in root.iterdir():
        if d.is_dir() and (keep is None or d.resolve() != Path(keep).resolve()):
            try:
                _remove(d, retries=1)
            except CleanupError:
                failed.append(d)
    return failed


def purge_stale(data_dir=None, hours: float = STALE_HOURS) -> list[Path]:
    """오래된(기본 12시간) 작업 공간을 지운다. 지우지 못한 폴더 목록을 돌려준다.

    화면은 쓰지 않는다: 새 작업을 시작할 때 new_session()이 이전 작업 폴더를 '모두' 지우므로(더 엄격) 필요 없다.
    명령줄 정리용으로만 남겨 둔다.
    """
    root = sessions_root(data_dir)
    failed: list[Path] = []
    if not root.exists():
        return failed
    cutoff = time.time() - hours * 3600
    for d in root.iterdir():
        if d.is_dir() and d.stat().st_mtime < cutoff:
            try:
                _remove(d, retries=1)
            except CleanupError:
                failed.append(d)
    return failed
