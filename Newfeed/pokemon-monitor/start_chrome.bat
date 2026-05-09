@echo off
setlocal
cd /d "%~dp0"

set "CHROME_EXE=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME_EXE%" set "CHROME_EXE=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME_EXE%" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME_EXE%" (
    echo Could not find chrome.exe. Edit this script with the correct path.
    pause
    exit /b 1
)

set "PROFILE_DIR=%~dp0chrome-profile"
if not exist "%PROFILE_DIR%\Profile 1" (
    echo chrome-profile copy not found yet.
    echo Run start.bat once first - it will create the profile copy automatically.
    pause
    exit /b 1
)

echo Launching Chrome with CDP on port 9222...
echo (You can close this window after Chrome opens.)
start "" "%CHROME_EXE%" --remote-debugging-port=9222 --remote-allow-origins=* --user-data-dir="%PROFILE_DIR%" --profile-directory="Profile 1" --no-first-run --no-default-browser-check --start-maximized

exit /b 0
