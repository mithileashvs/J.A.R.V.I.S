@echo off
setlocal enabledelayedexpansion
title J.A.R.V.I.S. 2.0
cd /d "%~dp0"

echo ============================================================
echo                    J.A.R.V.I.S. 2.0
echo ============================================================
echo.

REM ------------------------------------------------------------
REM 1. Validate Python Virtual Environment
REM ------------------------------------------------------------
set "VENV_DIR=%~dp0venv"
set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"
set "ACTIVATE_BAT=%~dp0venv\Scripts\activate.bat"

if not exist "%PYTHON_EXE%" (
    echo [ERROR] Python virtual environment was not found at:
    echo         %PYTHON_EXE%
    echo.
    echo Please make sure the venv directory exists:
    echo   python -m venv venv
    echo   venv\Scripts\pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

if exist "%ACTIVATE_BAT%" (
    call "%ACTIVATE_BAT%"
)

REM ------------------------------------------------------------
REM 2. Log Rotation (keep last 5 runs in logs/)
REM ------------------------------------------------------------
if not exist "logs" mkdir "logs"
if exist "logs\server.log.4" move /y "logs\server.log.4" "logs\server.log.5" >nul 2>&1
if exist "logs\server.log.3" move /y "logs\server.log.3" "logs\server.log.4" >nul 2>&1
if exist "logs\server.log.2" move /y "logs\server.log.2" "logs\server.log.3" >nul 2>&1
if exist "logs\server.log.1" move /y "logs\server.log.1" "logs\server.log.2" >nul 2>&1
if exist "logs\server.log"   move /y "logs\server.log"   "logs\server.log.1" >nul 2>&1

REM ------------------------------------------------------------
REM 3. Ollama Pre-flight Check (ollama.exe)
REM ------------------------------------------------------------
echo [1/3] Checking Ollama LLM server on http://127.0.0.1:11434 ...

curl.exe -s -f -o nul -m 3 http://127.0.0.1:11434/api/tags >nul 2>&1
if !ERRORLEVEL! EQU 0 (
    echo       Ollama server is online and responding.
) else (
    echo.
    echo ============================================================
    echo [WARNING] Ollama is not running.
    echo Start Ollama: run ollama.exe and pull the models before using voice or chat:
    echo     ollama run qwen3.5:4b
    echo ============================================================
    echo.
)

REM ------------------------------------------------------------
REM 4. Launch J.A.R.V.I.S. Core and Automatic Browser Coordinator
REM python -m app.launcher
REM ------------------------------------------------------------
echo [2/3] Initializing J.A.R.V.I.S. Core and HUD Browser Opener...
"%PYTHON_EXE%" -m app.launcher %*
set "LAUNCHER_EXIT=!ERRORLEVEL!"

if !LAUNCHER_EXIT! NEQ 0 (
    echo.
    echo ============================================================
    echo [ERROR] J.A.R.V.I.S. backend stopped with exit code !LAUNCHER_EXIT!.
    echo Check the error logs in logs/server.log for details.
    echo ============================================================
    echo.
    pause
    exit /b !LAUNCHER_EXIT!
)

echo.
echo [SHUTDOWN] J.A.R.V.I.S. stopped cleanly.
pause
