@echo off
rem Double-click once to install everything the simulator needs on Windows
rem (face tracking, no ball): Python, Node.js if needed, the .venv and the build.
rem Afterwards, start the simulator with Start.bat.
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
set "RESULT=%ERRORLEVEL%"
echo.
pause
exit /b %RESULT%
