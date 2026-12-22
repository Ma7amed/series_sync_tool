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

rem Hand this window over to Python and end the batch file: with cmd no longer waiting, Ctrl+C
rem just stops the server and the window closes, without "Terminate batch job (Y/N)?".
rem On an error the launcher waits for Enter first, so the message stays readable.
set "SERIES_SYNC_PAUSE_ON_ERROR=1"
start "" /b "%PY%" launcher.py %*
exit /b 0
