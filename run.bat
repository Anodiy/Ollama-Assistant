@echo off
chcp 65001 >nul
title Ollama Translator
cd /d "%~dp0"

echo ============================================
echo   Ollama Translator
echo ============================================
echo.

set "PYEXE=%~dp0.venv\Scripts\python.exe"
set "PYWEXE=%~dp0.venv\Scripts\pythonw.exe"

if not exist "%PYEXE%" goto SETUP
"%PYEXE%" -c "import PySide6, pynput, requests" >nul 2>&1
if errorlevel 1 goto SETUP
goto LAUNCH

:SETUP
echo First run: creating environment, please wait...
set "BOOT="
for /f "delims=" %%i in ('where python 2^>nul') do (
    "%%i" -c "import sys; sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>&1
    if not errorlevel 1 (
        set "BOOT=%%i"
        goto BOOT_OK
    )
)
if not defined BOOT (
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "BOOT=py -3"
)
:BOOT_OK
if not defined BOOT (
    echo [ERROR] Python 3.9+ not found. Install Python and add to PATH.
    pause
    exit /b 1
)
if not exist "%~dp0.venv\Scripts\python.exe" (
    %BOOT% -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo [ERROR] Failed to create venv.
        pause
        exit /b 1
    )
)
echo Installing dependencies (PySide6 is large, may take a few minutes)...
"%PYEXE%" -m pip install -r "%~dp0requirements.txt" --disable-pip-version-check
if errorlevel 1 (
    echo [ERROR] Dependency install failed. Check network or use debug.bat.
    pause
    exit /b 1
)

:LAUNCH
echo Starting (no console mode)...
start "" "%PYWEXE%" "%~dp0main.py"
exit /b 0
