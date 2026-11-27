@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install -r requirements.txt
if errorlevel 1 (
  pause
  exit /b 1
)
start "" powershell -NoProfile -Command "Start-Sleep -Seconds 3; Start-Process http://127.0.0.1:8801"
python app.py
pause
