@echo off
REM TamnaWatch 실행 (Windows / 센터 PC)
cd /d %~dp0
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -q -r requirements.txt
)
.venv\Scripts\python -m src.data_pipeline %*
