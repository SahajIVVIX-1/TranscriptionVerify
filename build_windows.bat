@echo off
REM Redirect old name to the one-click builder
cd /d "%~dp0"
call "%~dp0BUILD_EXE.bat"
