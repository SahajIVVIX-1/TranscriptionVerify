@echo off
REM ============================================================================
REM  BUILD_EXE.bat  -  ONE-CLICK build for Transcription Verify (Windows)
REM  Double-click this file. It installs deps, repairs Qt, builds the .exe.
REM ============================================================================
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "LOG=%~dp0build_log.txt"
echo. > "%LOG%"
call :log ============================================
call :log  Transcription Verify - ONE CLICK EXE BUILD
call :log  Pure desktop (no HTML / no WebEngine app)
call :log ============================================
call :log.

REM ---- Find Python ----
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  call :fail Python not found. Install Python 3.10 or 3.11 64-bit from python.org and CHECK "Add to PATH". Then re-run this file.
)

call :log [1/7] Using Python:
%PY% -c "import sys; print(sys.version); print(sys.executable)" >> "%LOG%" 2>&1
%PY% -c "import sys; print(' ', sys.version.split()[0], sys.executable)"
%PY% -c "import struct; assert struct.calcsize('P')*8==64" >> "%LOG%" 2>&1
if errorlevel 1 (
  call :fail Need 64-bit Python. Uninstall 32-bit Python and install 64-bit 3.10/3.11.
)

REM ---- Optional: VC++ Redistributable via winget ----
call :log.
call :log [2/7] Checking Visual C++ runtime (needed for Qt DLLs)...
%PY% -c "from PySide6.QtCore import QT_VERSION_STR" >nul 2>&1
if errorlevel 1 (
  where winget >nul 2>&1
  if not errorlevel 1 (
    call :log   Trying winget install of VC++ Redistributable x64...
    winget install --id Microsoft.VCRedist.2015+.x64 -e --accept-package-agreements --accept-source-agreements >> "%LOG%" 2>&1
  ) else (
    call :log   winget not found - if Qt DLL errors appear, install:
    call :log   https://aka.ms/vs/17/release/vc_redist.x64.exe
  )
) else (
  call :log   Qt already importable - OK
)

REM ---- Clean broken PySide / install everything ----
call :log.
call :log [3/7] Clean reinstall of all Python packages...
%PY% -m pip install --upgrade pip setuptools wheel >> "%LOG%" 2>&1
%PY% -m pip uninstall -y PySide6 PySide6-Addons PySide6-Essentials shiboken6 scipy scikit-image 2>> "%LOG%"
%PY% -m pip install --upgrade --force-reinstall -r "%~dp0requirements.txt" >> "%LOG%" 2>&1
if errorlevel 1 (
  call :log   Retry pip with --no-cache-dir...
  %PY% -m pip install --no-cache-dir --force-reinstall -r "%~dp0requirements.txt" >> "%LOG%" 2>&1
)
if errorlevel 1 (
  call :fail pip install failed. See build_log.txt. Check internet / antivirus.
)

REM ---- Verify Qt imports (retry once after force reinstall) ----
call :log.
call :log [4/7] Verifying PySide6 Qt DLLs...
%PY% -c "from PySide6.QtWidgets import QApplication; from PySide6.QtGui import QPixmap; from PySide6.QtCore import Qt; print('Qt OK')" >> "%LOG%" 2>&1
if errorlevel 1 (
  call :log   Qt import failed - force reinstall PySide6 once more...
  %PY% -m pip uninstall -y PySide6 PySide6-Addons PySide6-Essentials shiboken6 >> "%LOG%" 2>&1
  %PY% -m pip install --no-cache-dir --force-reinstall "PySide6>=6.6.0,<6.9" >> "%LOG%" 2>&1
  %PY% -c "from PySide6.QtWidgets import QApplication; print('Qt OK')" >> "%LOG%" 2>&1
)
if errorlevel 1 (
  call :fail Qt DLL load failed. Install VC++ x64 from https://aka.ms/vs/17/release/vc_redist.x64.exe then reboot and run BUILD_EXE.bat again. Details in build_log.txt
)
call :log   Qt OK

REM ---- Smoke test ----
call :log.
call :log [5/7] Smoke test...
%PY% "%~dp0smoke_test.py" >> "%LOG%" 2>&1
if errorlevel 1 (
  type "%LOG%" | more
  call :fail Smoke test failed. See build_log.txt
)
call :log   Smoke PASSED

REM ---- Clean + PyInstaller ----
call :log.
call :log [6/7] Building .exe with PyInstaller (this can take several minutes)...
if exist "%~dp0build" rmdir /s /q "%~dp0build"
if exist "%~dp0dist" rmdir /s /q "%~dp0dist"

%PY% -m PyInstaller --noconfirm --clean "%~dp0TranscriptionVerify.spec" >> "%LOG%" 2>&1
if errorlevel 1 (
  call :fail PyInstaller failed. See build_log.txt
)

set "OUT=%~dp0dist\TranscriptionVerify"
if not exist "%OUT%\TranscriptionVerify.exe" (
  call :fail EXE not found at dist\TranscriptionVerify\TranscriptionVerify.exe
)

REM ---- Copy runtime files ----
call :log.
call :log [7/7] Copying fonts and sample files next to the .exe...
if not exist "%OUT%\fonts" mkdir "%OUT%\fonts"
xcopy /Y /I /E /Q "%~dp0fonts" "%OUT%\fonts\" >> "%LOG%" 2>&1
if exist "%~dp001a.jpg.jpeg" copy /Y "%~dp001a.jpg.jpeg" "%OUT%\" >nul
if exist "%~dp0New Text Document.txt" copy /Y "%~dp0New Text Document.txt" "%OUT%\" >nul
if not exist "%OUT%\verify_out" mkdir "%OUT%\verify_out"

REM Quick launch test: start process briefly then we only check file exists
call :log   Verifying exe file size...
for %%A in ("%OUT%\TranscriptionVerify.exe") do call :log   EXE size: %%~zA bytes

call :log.
call :log ============================================
call :log  SUCCESS
call :log  Run:  dist\TranscriptionVerify\TranscriptionVerify.exe
call :log  Ship the WHOLE folder: dist\TranscriptionVerify\
call :log  Log:  build_log.txt
call :log ============================================
call :log.
echo.
echo Opening output folder...
explorer "%OUT%"
echo.
pause
exit /b 0

:log
echo %*
echo %*>> "%LOG%"
exit /b 0

:fail
echo.
echo ************************************************************
echo  BUILD FAILED
echo  %*
echo  Full log: %LOG%
echo ************************************************************
echo %*>> "%LOG%"
echo.
pause
exit /b 1
