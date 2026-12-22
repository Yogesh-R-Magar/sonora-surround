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

if not exist ".venv" (
    echo Creating local Python virtual environment...
    python -m venv .venv
)

call ".venv\Scripts\activate.bat"
echo Installing/verifying audio & Wi-Fi dependencies...
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

echo.
echo Tip: If Android phones cannot connect over Wi-Fi, allow Python through Windows Defender Firewall
echo      on Private networks (ports 8765 TCP and 8766 UDP).
echo.
start "" http://localhost:8765
python server.py --host 0.0.0.0 --port 8765
pause
