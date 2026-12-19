@echo off
rem Start Series Sync in its own window (no console), from the source code.
rem For server mode (browser, other devices) use start_server.bat instead.
cd /d "%~dp0"

set "PYW=%~dp0.venv-win\Scripts\pythonw.exe"
if not exist "%PYW%" (
    echo Could not find "%PYW%".
    echo Create it first:  py -m venv .venv-win  ^&^&  .venv-win\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

start "" "%PYW%" app_window.py
