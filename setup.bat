@echo off
cd /d "%~dp0"
title Code-Archaeologist - setup
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install it from python.org ^(tick "Add python.exe to PATH"^), then run this again.
  pause
  exit /b 1
)
where git >nul 2>nul
if errorlevel 1 (
  echo Git is not installed. Install "Git for Windows" from git-scm.com, then run this again.
  pause
  exit /b 1
)
if not exist venv (
  echo Creating a private Python environment...
  python -m venv venv
)
call venv\Scripts\activate.bat
echo Installing the needed packages ^(about a minute^)...
pip install -q -r requirements.txt
if errorlevel 1 (
  echo Install failed. Check your internet connection and run setup.bat again.
  pause
  exit /b 1
)
echo.
echo Running the self-test ^(about 30 seconds^)...
python selftest.py
echo.
echo All done. From now on just double-click start.bat
pause
