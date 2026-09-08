@echo off
setlocal
cd /d "%~dp0"
title Transcription Verify

REM 1. Activate environment (prefer LabX-Global or local venv if present)
if exist "P:\LabX-Global\Scripts\activate.bat" (
    call "P:\LabX-Global\Scripts\activate.bat"
) else if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
) else if exist "venv\Scripts\activate.bat" (
    call "venv\Scripts\activate.bat"
)

REM 2. Launch application
python main.py
if errorlevel 1 (
    py -3 main.py
)
if errorlevel 1 (
    echo.
    echo ========================================================
    echo  [ERROR] Failed to start Transcription Verify.
    echo  Please ensure Python 3.10+ and requirements are installed.
    echo  Run build_app.bat to install or verify the environment.
    echo ========================================================
    echo.
    pause
)
