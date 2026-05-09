@echo off
setlocal
cd /d "%~dp0"

if exist ".venv" (
    echo === Removing old/broken virtual environment ===
    rmdir /s /q .venv
)

echo === Creating virtual environment ===
python -m venv .venv
if errorlevel 1 goto :err

call .venv\Scripts\activate.bat

echo === Installing Python deps ===
python -m pip install -r requirements.txt
if errorlevel 1 goto :err

echo === Installing Playwright browsers (only chromium binaries; we will still use channel=chrome) ===
python -m playwright install chromium

echo.
echo Setup done. Next steps:
echo   1. Copy .env.example to .env and fill TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
echo   2. Make sure ALL Chrome windows are CLOSED before first run (so the profile copy is clean)
echo   3. Run start.bat
echo.
pause
exit /b 0

:err
echo Setup FAILED.
pause
exit /b 1
