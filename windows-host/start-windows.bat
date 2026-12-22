@echo off
setlocal
title Sonora Local — Surround Host (Windows)
cd /d "%~dp0"

echo ============================================================
echo   Sonora Local — Windows Multi-Speaker Surround Host
echo   100%% Offline (Wi-Fi / Hotspot + Bluetooth + HDMI)
echo ============================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python 3.10+ is required. Download it from https://www.python.org/downloads/
    pause
    exit /b 1
)

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python 3.10 or newer is required.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating local Python virtual environment...
    python -m venv ".venv"
)

"%~dp0.venv\Scripts\python.exe" -c "import pip" >nul 2>nul
if %errorlevel% neq 0 (
    echo Repairing the local virtual environment...
    rmdir /s /q ".venv" >nul 2>nul
    python -m venv ".venv"
)

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Could not create the local Python virtual environment.
    pause
    exit /b 1
)

echo Installing/verifying audio & Wi-Fi dependencies...
".venv\Scripts\python.exe" -m ensurepip --upgrade
if %errorlevel% neq 0 (
    echo [ERROR] Could not repair pip in the local virtual environment.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
if %errorlevel% neq 0 (
    echo [ERROR] Could not update pip.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Could not install dependencies from requirements.txt.
    pause
    exit /b 1
)

echo.
echo Tip: If Android phones cannot connect over Wi-Fi, allow Python through Windows Defender Firewall
echo      on Private networks (ports 8765 TCP and 8766 UDP).
echo.
start "" http://localhost:8765
".venv\Scripts\python.exe" server.py --host 0.0.0.0 --port 8765
pause
