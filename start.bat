@echo off
rem Starts the app on Windows. The first run also installs what it needs.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
if not exist .venv\Scripts\python.exe (
  echo Python 3.11 or newer is needed. Install it from python.org, tick "Add python.exe to PATH", then try again.
  pause
  exit /b 1
)
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo The packages could not be installed. Check the internet connection, then try again.
  pause
  exit /b 1
)
.venv\Scripts\python -m app
if errorlevel 1 pause
