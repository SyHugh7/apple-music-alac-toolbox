@echo off
title Lyrics TTML Studio - CLI
cd /d "%~dp0"
set "PY=E:\LRCGen\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -u "%~dp0cli.py" %*
echo.
pause
