@echo off
setlocal
cd /d "%~dp0"

if not exist .venv\Scripts\activate.bat (
    echo Chua co venv. Chay setup.bat truoc.
    exit /b 1
)
call .venv\Scripts\activate.bat

python main.py
endlocal
