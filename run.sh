#!/usr/bin/env bash
# TamnaWatch 실행: 가상환경 준비 → 데이터베이스 생성 → (화면은 3단계에서 추가)
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
.venv/bin/python -m src.data_pipeline "$@"
