#!/usr/bin/env bash
# TamnaWatch 실행 (macOS / Linux): 가상환경 준비 → 데이터베이스 생성 (화면은 3단계에서 추가)
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)' \
  || { echo "[오류] Python 3.12 이상이 필요합니다."; exit 1; }
if [ ! -f .venv/installed.ok ]; then
  echo "처음 실행: 필요한 프로그램을 설치합니다..."
  [ -x .venv/bin/python ] || "$PY" -m venv .venv
  .venv/bin/python -m pip install -q --upgrade pip
  .venv/bin/python -m pip install -q -r requirements.txt
  echo ok > .venv/installed.ok
fi
.venv/bin/python -m src.data_pipeline "$@"
