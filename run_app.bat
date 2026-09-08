@echo off
cd /d "%~dp0"
REM Try python launcher (py -3), system python, or virtual environment
py -3 main.py
if errorlevel 1 python main.py
if errorlevel 1 (
    echo.
    echo Failed to launch Transcription Verify.
    echo Please make sure Python 3.10+ and required packages are installed.
    echo Run BUILD_EXE.bat to install dependencies and build executable.
    echo.
    pause
)
