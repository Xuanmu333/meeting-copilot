@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo === Meeting Recorder ===

if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else if exist "%~dp0python\python.exe" (
    set "PY_EXE=%~dp0python\python.exe"
) else if exist "D:\python\python.exe" (
    set "PY_EXE=D:\python\python.exe"
) else (
    set "PY_EXE=python"
)

"%PY_EXE%" --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found: %PY_EXE%
    echo Install Python 3.10+ and run: pip install -r requirements.txt
    pause
    exit /b 1
)

"%PY_EXE%" -c "import numpy, scipy, soundcard, sherpa_onnx" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Missing dependencies. Run:
    echo     %PY_EXE% -m pip install -r requirements.txt
    echo Then run: %PY_EXE% setup_models.py
    pause
    exit /b 1
)

"%PY_EXE%" "%~dp0voice_record.py" %*
set "EXITCODE=%ERRORLEVEL%"
echo.
echo Exit code: %EXITCODE%
pause
exit /b %EXITCODE%
