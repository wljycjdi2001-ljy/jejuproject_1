#!/usr/bin/env bash
# TamnaWatch 실행 (macOS / Linux): 가상환경 준비 → 시험용 데이터 준비 → 화면 열기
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
[ -f data/synthetic/tb_local_currency.parquet ] || .venv/bin/python -m src.seeder
.venv/bin/python -m streamlit run app.py --server.port 8501 --browser.gatherUsageStats false
