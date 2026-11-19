@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title TamnaWatch

REM ---- 1. Python 3.12 찾기 (py 런처 우선) ----
set "PY="
where py >nul 2>nul && py -3.12 -c "import sys" >nul 2>nul && set "PY=py -3.12"
if not defined PY (
  REM pyenv-win의 python은 .bat 파일이라 call 없이 부르면 run.bat로 돌아오지 않는다.
  REM 그래서 call로 확인한 뒤, 실제 python.exe 경로를 PY에 넣는다.
  where python >nul 2>nul && call python -c "import sys; sys.exit(0 if sys.version_info[:2]>=(3,12) else 1)" >nul 2>nul && for /f "delims=" %%i in ('python -c "import sys; print(sys.executable)"') do set PY="%%i"
)
if not defined PY (
  echo [오류] Python 3.12 이상이 필요합니다. 설치 매뉴얼(docs\USER_MANUAL.md) 1부 1단계를 확인해 주세요.
  pause
  exit /b 1
)

REM ---- 2. 가상환경과 패키지 (설치가 끝까지 성공해야 표시 파일을 남김) ----
REM 설치 목록(requirements.txt)이 바뀌었으면 다시 설치한다
set NEED_INSTALL=1
if exist ".venv\installed.req" fc /b requirements.txt ".venv\installed.req" >nul 2>&1 && set NEED_INSTALL=0
if "%NEED_INSTALL%"=="1" (
  echo 필요한 프로그램을 설치합니다. 처음에는 몇 분 걸릴 수 있습니다...
  if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv || goto :fail
  ".venv\Scripts\python.exe" -m pip install --upgrade pip -q || goto :fail
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt -q || goto :fail
  copy /y requirements.txt ".venv\installed.req" >nul
)

REM ---- 3. 시험용 데이터 준비 (처음 한 번) ----
if not exist "data\synthetic\tb_local_currency.parquet" (
  echo 시험용 데이터를 만듭니다. 1~2분 걸립니다...
  ".venv\Scripts\python.exe" -m src.seeder || goto :fail
)

REM ---- 4. 화면 열기 ----
echo 브라우저에서 TamnaWatch 화면이 열립니다. 끝낼 때는 화면에서 [작업 종료]를 누른 뒤 이 창을 닫으세요.
".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501 --browser.gatherUsageStats false || goto :fail
exit /b 0

:fail
echo.
echo [오류] 실행 중 문제가 생겼습니다. 위의 메시지를 확인해 주세요.
pause
exit /b 1
