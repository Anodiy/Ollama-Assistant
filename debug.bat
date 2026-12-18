@echo off
chcp 65001 >nul
title Ollama Translator (Debug)
cd /d "%~dp0"
echo Debug mode: errors show here and are written to error.log
echo.

set "PYEXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYEXE%" (
    echo .venv not found. Run run.bat first to initialize.
    pause
    exit /b 1
)
"%PYEXE%" main.py
pause
