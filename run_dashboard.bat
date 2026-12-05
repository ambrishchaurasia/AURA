@echo off
setlocal
cd /d "%~dp0"

echo =======================================================
echo  AURA Mission Control - Multi-Agent Visualizer
echo =======================================================
echo.

rem Check if virtual environment exists
if not exist .venv\Scripts\python.exe (
    echo [ERROR] Python environment not found. Please run install.bat first.
    pause
    exit /b 1
)

echo Starting AURA Backend & Dashboard Server...
set PYTHONPATH=%~dp0
set AURA_API_TOKEN=aura-demo
set AURA_ALLOWED_ORIGINS=http://127.0.0.1:5000,http://localhost:5000,null

rem Launch default browser after 1 second
start "" powershell -Command "Start-Sleep -Seconds 1; Start-Process 'http://127.0.0.1:5000'"

rem Run the Flask server
.venv\Scripts\python.exe -m automation.api
