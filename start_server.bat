@echo off
rem Start Series Sync in server mode (web server) and open it in the browser.
rem Close this window (or press Ctrl+C) to stop the server.
cd /d "%~dp0"

set "PY=%~dp0.venv-win\Scripts\python.exe"
if not exist "%PY%" (
    echo Could not find "%PY%".
    echo Create it first:  py -m venv .venv-win  ^&^&  .venv-win\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

"%PY%" launcher.py
if errorlevel 1 pause
