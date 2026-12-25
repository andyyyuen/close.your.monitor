@echo off
rem One-click build wrapper for cmd.exe.
rem Double-click this file, or run:  src\build.bat
rem All real work (including the Chinese output filename) is done by build.ps1,
rem which is saved as UTF-8 with BOM so both PowerShell 5.1 and 7 read it correctly.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1"
if errorlevel 1 (
  echo.
  echo BUILD FAILED
  pause
  exit /b 1
)
echo.
pause
