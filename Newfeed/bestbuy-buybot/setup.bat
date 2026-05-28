@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv" (
    echo Creating venv...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
pip install -r requirements.txt
echo.
echo Setup done. Copy .env.example to .env and fill BESTBUY_API_KEY + TELEGRAM_* values.
echo Then run start_stock_monitor.bat
