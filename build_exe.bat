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

"%PY_CMD%" -m PyInstaller --version >nul 2>nul
if not "%errorlevel%"=="0" (
    echo [ERROR] PyInstaller belum terpasang di %PY_CMD%.
    echo Jalankan terlebih dahulu: pip install pyinstaller
    pause
    exit /b 1
)

echo [BUILD] Building dist\ARMusicGesturePlayer\ARMusicGesturePlayer.exe ...
"%PY_CMD%" -m PyInstaller --noconfirm --clean "ar_music_gesture_player.spec"
set "EXIT_CODE=%errorlevel%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Build gagal dengan kode %EXIT_CODE%.
    pause
    exit /b %EXIT_CODE%
)

echo.
echo [DONE] Standalone bundle siap di: dist\ARMusicGesturePlayer\ARMusicGesturePlayer.exe
endlocal
