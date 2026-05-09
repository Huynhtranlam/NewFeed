@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual env not found. Run setup.bat first.
    pause
    exit /b 1
)

if not exist ".env" (
    echo .env not found. Configure it first (see .env.example).
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
python http_poller.py
pause
