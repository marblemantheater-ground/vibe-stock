@echo off
rem vibe-stock 업데이트 (Windows): 장 시간 확인 - 매매 프로그램 정리 후 종료 - git pull - 패키지·설정 확인 - 다시 시작
rem 사용법: update.bat 더블클릭 (장 마감 정산 10:00 이후 ~ 프리마켓 18:00 전 권장)
chcp 65001 >nul
setlocal
title vibe-stock 업데이트
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

echo === [1/5] 장 시간 확인 ===
if exist "%PY%" (
    "%PY%" -c "import sys; from market.clock import MarketClock, Session; s = MarketClock().session(); print('현재 시장:', s.label); sys.exit(1 if s is not Session.CLOSED else 0)"
    if errorlevel 1 (
        echo 지금은 장 시간입니다. 업데이트하는 동안 1~2분 매매가 멈춥니다.
        echo 보유 종목은 다시 시작하면 이어서 감시하지만, 가능하면 10:00 정산 뒤에 하세요.
        choice /C YN /M "그래도 지금 업데이트할까요"
        if errorlevel 2 goto :cancel
    )
)

echo.
echo === [2/5] 매매 프로그램 정리 후 종료 ===
if exist "%PY%" (
    "%PY%" main.py --shutdown
    if errorlevel 1 goto :stopfail
)

echo.
echo === [3/5] git pull ===
git pull
if errorlevel 1 goto :pullfail

echo.
echo === [4/5] 패키지 설치 · 코드 · 설정 확인 ===
if not exist "%PY%" (
    echo 가상환경이 없습니다 → 다음 단계의 run.bat 이 처음 실행할 때 만듭니다
    goto :start
)
"%PY%" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :checkfail
"%PY%" -m compileall -q main.py backtest broker config core market report risk sim strategy web >nul
if errorlevel 1 goto :checkfail
"%PY%" main.py --risk-status
if errorlevel 1 goto :checkfail

:start
echo.
echo === [5/5] 매매 프로그램 시작 (새 창) ===
start "vibe-stock" cmd /c run.bat
echo.
echo 완료! 새 창에서 매매 프로그램이 시작됩니다.
pause
exit /b 0

:cancel
echo 업데이트를 취소했습니다. 매매 프로그램은 그대로 실행 중입니다.
pause
exit /b 1

:stopfail
echo.
echo [오류] 매매 프로그램이 시간 안에 종료되지 않았습니다. 업데이트하지 않았습니다.
echo        매매 창을 확인한 뒤 다시 실행하세요. (두 개가 동시에 돌지 않도록 pull·재시작을 하지 않음)
pause
exit /b 1

:pullfail
echo.
echo [오류] git pull 실패 (로컬에서 고친 파일과 충돌 등). 코드는 바뀌지 않았습니다.
echo        매매가 멈춰 있지 않도록 기존 버전으로 다시 시작합니다.
start "vibe-stock" cmd /c run.bat
pause
exit /b 1

:checkfail
echo.
echo [오류] 새 버전의 패키지 설치 또는 코드·설정 확인에 실패했습니다. 매매 프로그램을 시작하지 않았습니다.
echo        위 메시지를 확인하세요. 이전 버전으로 되돌리려면: git reset --hard ORIG_HEAD  후 run.bat
pause
exit /b 1
