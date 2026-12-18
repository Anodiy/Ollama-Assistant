@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo  Build standalone exe for Ollama Quick Assistant
echo ============================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] .venv not found. Create it with:
    echo     python -m venv .venv
    echo     .venv\Scripts\pip install PySide6 pynput requests pyinstaller
    goto :fail
)

".venv\Scripts\python.exe" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing PyInstaller...
    ".venv\Scripts\python.exe" -m pip install "pyinstaller>=6.11"
)

if exist "tools\upx.exe" (
    echo [INFO] UPX found: tools\upx.exe -- extra compression enabled.
) else (
    echo [INFO] UPX not found -- building without extra compression ^(still ~49MB^).
    echo         To shrink further: put upx.exe into tools\ and rebuild.
)

echo.
echo [INFO] Building...
".venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm build.spec
if errorlevel 1 (
    echo [ERROR] Build failed. See build_output.log / console above.
    goto :fail
)

echo.
echo ============================================================
if exist "dist\OllamaQuickAssistant.exe" (
    echo  DONE: dist\OllamaQuickAssistant.exe
    for %%F in ("dist\OllamaQuickAssistant.exe") do echo  Size: %%~zF bytes
    echo  Put the exe in a WRITABLE folder -- config/history are saved next to it.
) else (
    echo [ERROR] exe not produced.
    goto :fail
)
echo ============================================================
goto :eof

:fail
echo.
echo Build aborted.
pause
exit /b 1
