@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual env not found. Run setup.bat first.
    pause
    exit /b 1
)

if not exist ".env" (
    echo .env not found. Copy .env.example to .env and fill in your tokens.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
python monitor.py
pause
