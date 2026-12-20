@echo off
cd /d "%~dp0"
title Code-Archaeologist - keep this window open
if not exist venv\Scripts\activate.bat (
  echo First time? Double-click setup.bat first.
  pause
  exit /b 1
)
call venv\Scripts\activate.bat
echo Starting Code-Archaeologist... your browser will open at http://127.0.0.1:5001
python app.py
echo.
echo Stopped. Press any key to close this window.
pause >nul
