@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo === Meeting Transcriber ===

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%~dp0python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

if "%~1"=="" (
    echo Usage: drag a session folder onto this file, or run:
    echo     run_transcribe.bat ^<session_folder^> [options]
    echo.
    echo Options:
    echo     --no-summary        skip the LLM summary
    echo     --mix               also write mixed.wav for listening
    echo     --backend qwen3-asr-1.7b   use Qwen3-ASR 1.7B
    echo     --hotwords a,b,c    extra hotwords
    echo     --quiet             do not print transcript/summary to console
    pause
    exit /b 1
)

"%PY_EXE%" "%~dp0transcribe.py" %*
set "EXITCODE=%ERRORLEVEL%"
echo.
echo Exit code: %EXITCODE%
pause
exit /b %EXITCODE%
