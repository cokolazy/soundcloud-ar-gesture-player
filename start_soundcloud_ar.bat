@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else if exist "venv\Scripts\python.exe" (
    set "PY_CMD=venv\Scripts\python.exe"
) else (
    set "PY_CMD=python"
)

echo [SoundCloud AR Gesture Player] Starting with %PY_CMD%...
"%PY_CMD%" "soundcloud_ar_player.py" %*
set "EXIT_CODE=%errorlevel%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Aplikasi berhenti dengan kode %EXIT_CODE%.
    echo Pastikan dependensi terpasang: pip install -r requirements.txt
    pause
    exit /b %EXIT_CODE%
)

endlocal
