@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title TamnaWatch

REM ---- 1. Python 3.12 찾기 (py 런처 우선) ----
set "PY="
where py >nul 2>nul && py -3.12 -c "import sys" >nul 2>nul && set "PY=py -3.12"
if not defined PY (
  where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info[:2]>=(3,12) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [오류] Python 3.12 이상이 필요합니다. 설치 매뉴얼의 1단계를 확인해 주세요.
  pause
  exit /b 1
)

REM ---- 2. 가상환경과 패키지 (설치가 끝까지 성공해야 표시 파일을 남김) ----
if not exist ".venv\installed.ok" (
  echo 처음 실행: 필요한 프로그램을 설치합니다. 몇 분 걸릴 수 있습니다...
  if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv || goto :fail
  ".venv\Scripts\python.exe" -m pip install --upgrade pip -q || goto :fail
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt -q || goto :fail
  echo ok> ".venv\installed.ok"
)

REM ---- 3. 실행 ----
".venv\Scripts\python.exe" -m src.data_pipeline %* || goto :fail
echo.
echo 완료되었습니다.
pause
exit /b 0

:fail
echo.
echo [오류] 실행 중 문제가 생겼습니다. 위의 메시지를 확인해 주세요.
pause
exit /b 1
