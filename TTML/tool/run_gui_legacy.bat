@echo off
title Lyrics TTML Studio (legacy single page)
cd /d "%~dp0"
set "PY=E:\LRCGen\venv\Scripts\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
start "" "%PY%" "%~dp0lyrics_gui.py"
