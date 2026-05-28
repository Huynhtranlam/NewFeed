@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [setup] Khong tim thay venv, chay setup.bat truoc.
    exit /b 1
)

".venv\Scripts\python.exe" stock_monitor.py
