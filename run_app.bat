@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Meeting Live Transcription

set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0python\python.exe"
if not exist "%PY%" set "PY=C:\Python314\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" app.py %*
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo Program exited with an error. Check the messages above.
  pause
)
exit /b %EXITCODE%
