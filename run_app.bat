@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Meeting Live Transcription

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%~dp0python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

"%PY_EXE%" "%~dp0app.py" %*
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo Program exited with an error. Check the messages above.
  pause
)
exit /b %EXITCODE%
