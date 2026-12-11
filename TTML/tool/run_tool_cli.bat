@echo off
title Lyrics Toolbox - CLI
cd /d "%~dp0"
set "PY=E:\LRCGen\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -u -m musiclib.cli %*
echo.
pause
