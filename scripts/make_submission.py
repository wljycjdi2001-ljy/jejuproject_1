"""대회 제출용 zip 만들기 (최종 결과물).

    python scripts/make_submission.py                    # dist/TamnaWatch_제출_YYYYMMDD.zip
    python scripts/make_submission.py --eval-env 경로     # 평가용 API 키 파일을 zip 안 .env로 넣기(선택)

담는 것: git에 올라간 파일만(실행 코드, 프롬프트, 도구, 매뉴얼, 기획서, 공개 데이터, 연결표, 테스트).
빼는 것: .env(실제 키), .venv, 이용자 작업 폴더, 시험용 데이터(run.bat이 다시 만듦), 팀 내부 문서.
커밋한 파일만 담으므로, 고친 내용은 먼저 커밋한 뒤 실행한다.
마지막에 금지 파일(데이터 목록·예시데이터·엑셀·키)이 들어가지 않았는지 한 번 더 검사하고, 있으면 zip을 지운다.

평가용 키(--eval-env)는 대회 규칙상 zip에만 넣을 수 있다(GitHub에는 절대 올리지 않음).
사용 한도를 걸어 두고, 평가가 끝나면(11/27) 키를 폐기한다.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP = "TamnaWatch"

# 팀 내부용: 제출물에 넣지 않는다
INTERNAL = (
    "docs/CHECKLIST.md",            # "제출물에는 넣지 않음"
    "docs/CONTEST_QA.md",           # 게시판 답변 내부 정리
    "docs/REVIEW_",                 # 내부 검토 기록
    ".claude/",                     # 개발 도구 설정(내부 Notion 주소 포함)
    "requirements-dev.txt",         # 개발 PC 전용 브라우저 시험
    "tests/e2e/",
    "scripts/make_submission.py",
    "scripts/build_plan_pdf.py",    # 기획서 PDF 만드는 개발 도구(PDF 자체는 docs/에 들어감)
)
# 어떤 경우에도 들어가면 안 되는 것
FORBIDDEN = re.compile(r"(데이터\s*목록|데이터목록|예시데이터|데이터명세서|(^|/)\.env$|\.xlsx$|\.duckdb$|data/sessions/|data/raw/)")
KEY_LIKE = re.compile(rb"AIza[0-9A-Za-z_\-]{30,}")


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def pick(paths: list[str]) -> list[str]:
    keep = [p for p in paths if not p.startswith(INTERNAL)]
    bad = [p for p in keep if FORBIDDEN.search(p) and not p.startswith("data/mapping/")]
    if bad:
        sys.exit("[중단] 제출하면 안 되는 파일이 git에 있습니다: " + ", ".join(bad))
    return keep


def uncommitted() -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ln[3:] for ln in out.splitlines() if ln.strip()]


def build(out: Path, eval_env: Path | None) -> Path:
    files = pick(tracked())
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            data = (ROOT / p).read_bytes()
            if KEY_LIKE.search(data):
                z.close()
                out.unlink()
                sys.exit(f"[중단] API 키처럼 보이는 값이 있습니다: {p}")
            z.writestr(f"{TOP}/{p}", data)
        if eval_env:
            z.write(eval_env, f"{TOP}/.env")
    with zipfile.ZipFile(out) as z:       # 만든 뒤 한 번 더 확인
        names = z.namelist()
    leaked = [n for n in names if FORBIDDEN.search(n.removeprefix(f"{TOP}/"))
              and not n.startswith(f"{TOP}/data/mapping/") and not (eval_env and n == f"{TOP}/.env")]
    if leaked:
        out.unlink()
        sys.exit("[중단] 금지 파일이 zip에 들어갔습니다: " + ", ".join(leaked))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="대회 제출용 zip 만들기")
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / f"TamnaWatch_제출_{date.today():%Y%m%d}.zip")
    ap.add_argument("--eval-env", type=Path, help="평가용 API 키가 든 .env 파일(선택, 한도 설정한 키만)")
    a = ap.parse_args()
    if a.eval_env and not a.eval_env.is_file():
        sys.exit(f"[중단] 파일이 없습니다: {a.eval_env}")
    left = uncommitted()
    if left:   # zip에는 커밋된 파일만 들어간다
        print("[주의] 커밋하지 않은 변경이 있어 zip에 빠집니다: " + ", ".join(left[:8]) + (" …" if len(left) > 8 else ""))
    out = build(a.out, a.eval_env)
    with zipfile.ZipFile(out) as z:
        n = len(z.namelist())
    print(f"만들었습니다: {out} ({n}개 파일, {out.stat().st_size / 1e6:.1f}MB)"
          + (" — 평가용 .env 포함" if a.eval_env else " — API 키 없음(심사 때 기본 모드)"))


if __name__ == "__main__":
    main()
