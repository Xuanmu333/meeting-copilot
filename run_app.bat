@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Meeting Live Transcription

set "PY=C:\Python314\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" app.py %*
if errorlevel 1 (
  echo.
  echo Program exited with an error. Check the messages above.
  pause
)
