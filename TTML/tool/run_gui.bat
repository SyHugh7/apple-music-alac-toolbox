@echo off
title Lyrics Toolbox (Lyrics / Cover / Metadata)
cd /d "%~dp0"
set "PY=E:\LRCGen\venv\Scripts\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
start "" "%PY%" "%~dp0gui_app.py"
