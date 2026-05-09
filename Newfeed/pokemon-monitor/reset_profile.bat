@echo off
setlocal
cd /d "%~dp0"

echo This will DELETE the local chrome-profile copy at:
echo   %~dp0chrome-profile
echo.
echo Your real Chrome profile (Profile 1) is NOT touched.
echo Next run of monitor.py will re-copy a fresh profile.
echo.
set /p CONFIRM=Continue? (y/N):
if /i not "%CONFIRM%"=="y" goto :cancel

if exist "chrome-profile" (
    rmdir /s /q "chrome-profile"
    echo Profile copy deleted.
) else (
    echo No chrome-profile folder found, nothing to delete.
)
pause
exit /b 0

:cancel
echo Cancelled.
pause
exit /b 0
