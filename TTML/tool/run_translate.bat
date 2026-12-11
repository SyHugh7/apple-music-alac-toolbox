@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

REM ===============================================================
REM  TTML sync translation  --  migrate bilingual .lrc into TTML
REM ---------------------------------------------------------------
REM  Default: migrate only. No network, no model.
REM  Output span: <span ttm:role="x-translation" xml:lang="zh-Hans">
REM
REM  Examples:
REM    run_translate.bat --dry-run             preview, write nothing
REM    run_translate.bat                       write all (33 songs)
REM    run_translate.bat --force               rewrite existing spans
REM    run_translate.bat --only "Koiwa"        filter by relative path
REM
REM  Writes both <song>.ttml and the mirror under D:\Music\TTML
REM  Backup: tool\backups\<timestamp>\
REM  Report: D:\Music\TTML\reports\translate-*.csv
REM ===============================================================

set "PY=E:\LRCGen\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "PYTHONIOENCODING=utf-8"

"%PY%" "%~dp0translate_ttml.py" %*

echo.
pause
