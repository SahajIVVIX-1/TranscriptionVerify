@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title Transcription Verify - Build Application

echo ========================================================
echo  Transcription Verify - Build Portable Windows App
echo ========================================================
echo.

REM 1. Activate environment (prefer LabX-Global or local venv)
if exist "P:\LabX-Global\Scripts\activate.bat" (
    echo [*] Activating LabX-Global environment...
    call "P:\LabX-Global\Scripts\activate.bat"
) else if exist ".venv\Scripts\activate.bat" (
    echo [*] Activating local virtual environment (.venv)...
    call ".venv\Scripts\activate.bat"
) else if exist "venv\Scripts\activate.bat" (
    echo [*] Activating local virtual environment (venv)...
    call "venv\Scripts\activate.bat"
)

REM 2. Determine Python executable
set "PY=python"
where %PY% >nul 2>&1
if errorlevel 1 (
    where py >nul 2>&1 && set "PY=py -3"
)
if errorlevel 1 (
    echo [ERROR] Python not found. Please install 64-bit Python 3.10+ and add it to PATH.
    pause
    exit /b 1
)

REM 3. Determine version number
set "VERSION=%~1"
if "%VERSION%"=="" set /p VERSION="Enter Version Number (default: 0.2): "
if "%VERSION%"=="" set "VERSION=0.2"

echo.
echo [*] Step 1/4: Running pre-build smoke tests...
%PY% smoke_test.py
if errorlevel 1 (
    echo.
    echo [ERROR] Smoke tests failed! Aborting build.
    pause
    exit /b 1
)

echo.
echo [*] Step 2/4: Cleaning previous builds...
if exist "build" rmdir /s /q "build"
if exist "dist\TranscriptionVerify" rmdir /s /q "dist\TranscriptionVerify"

set "RELEASES_DIR=releases"
set "OUTDIR=%releases_DIR%\TranscriptionVerify_v%VERSION%"
if not exist "%releases_DIR%" mkdir "%releases_DIR%"
if exist "%OUTDIR%" rmdir /s /q "%OUTDIR%"

echo.
echo [*] Step 3/4: Compiling executable with PyInstaller...
%PY% -m PyInstaller --noconfirm --clean TranscriptionVerify.spec
if errorlevel 1 (
    echo.
    echo [ERROR] PyInstaller compilation failed! Check output above.
    pause
    exit /b 1
)

set "DIST_OUT=dist\TranscriptionVerify"
if not exist "%DIST_OUT%\TranscriptionVerify.exe" (
    echo [ERROR] TranscriptionVerify.exe was not created!
    pause
    exit /b 1
)

echo.
echo [*] Step 4/4: Packaging runtime files and versioned release...
if not exist "%DIST_OUT%\fonts" mkdir "%DIST_OUT%\fonts"
xcopy /Y /I /E /Q "assets\fonts" "%DIST_OUT%\fonts\" >nul 2>&1
if not exist "%DIST_OUT%\samples" mkdir "%DIST_OUT%\samples"
xcopy /Y /I /E /Q "samples" "%DIST_OUT%\samples\" >nul 2>&1
if not exist "%DIST_OUT%\verify_out" mkdir "%DIST_OUT%\verify_out"

REM Duplicate to versioned Releases folder
xcopy /Y /I /E /Q "%DIST_OUT%" "%OUTDIR%\" >nul 2>&1

echo.
echo ========================================================
echo  BUILD SUCCESSFUL!
echo ========================================================
echo  Portable app:  %DIST_OUT%\TranscriptionVerify.exe
echo  Release copy:  %OUTDIR%\TranscriptionVerify.exe
echo ========================================================
echo.

if "%~1"=="" pause
exit /b 0
