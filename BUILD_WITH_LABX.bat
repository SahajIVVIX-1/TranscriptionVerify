@echo off
REM Build script using LabX-Global virtual environment
REM Output folder will include the version number inside a 'Releases' directory.

set "VERSION=%~1"
if "%VERSION%"=="" set /p VERSION="Enter Version Number (e.g. 0.1): "
if "%VERSION%"=="" set "VERSION=0.1"

set "RELEASES_DIR=Releases"
if not exist "%RELEASES_DIR%" mkdir "%RELEASES_DIR%"

set "OUTDIR=%RELEASES_DIR%\TranscriptionVerify_v%VERSION%"

echo Activating LabX-Global environment...
call "P:\LabX-Global\Scripts\activate.bat"

echo Cleaning previous builds...
if exist "build" rmdir /s /q "build"
if exist "dist\TranscriptionVerify" rmdir /s /q "dist\TranscriptionVerify"
if exist "%OUTDIR%" rmdir /s /q "%OUTDIR%"

echo Building executable with PyInstaller...
python -m PyInstaller --noconfirm --clean TranscriptionVerify.spec

echo Moving output folder to include version number (%OUTDIR%)...
move "dist\TranscriptionVerify" "%OUTDIR%" >nul

echo Copying runtime files (fonts, samples)...
if not exist "%OUTDIR%\fonts" mkdir "%OUTDIR%\fonts"
xcopy /Y /I /E /Q "fonts" "%OUTDIR%\fonts\" >nul
if exist "01a.jpg.jpeg" copy /Y "01a.jpg.jpeg" "%OUTDIR%\" >nul
if exist "New Text Document.txt" copy /Y "New Text Document.txt" "%OUTDIR%\" >nul
if not exist "%OUTDIR%\verify_out" mkdir "%OUTDIR%\verify_out"

echo.
echo ========================================================
echo SUCCESS! 
echo Your version %VERSION% build is located at: %OUTDIR%
echo Run: %OUTDIR%\TranscriptionVerify.exe
echo ========================================================
echo.
if "%~1"=="" pause
