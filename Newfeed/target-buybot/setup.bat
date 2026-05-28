@echo off
setlocal
cd /d "%~dp0"

if not exist .venv (
    python -m venv .venv
)
call .venv\Scripts\activate.bat

python -m pip install --upgrade pip
pip install -r requirements.txt

python -m patchright install chromium

if not exist .env (
    copy .env.example .env
    echo.
    echo === .env vua duoc tao tu .env.example. Mo no va dien token. ===
)
echo.
echo Setup xong. Chay: start.bat
endlocal
