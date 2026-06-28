@echo off
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
  py -m pip install -r requirements.txt
  py automation_studio.py
  if not %errorlevel%==0 pause
  exit /b %errorlevel%
)

where python >nul 2>nul
if %errorlevel%==0 (
  python -m pip install -r requirements.txt
  python automation_studio.py
  if not %errorlevel%==0 pause
  exit /b %errorlevel%
)

echo Python was not found on this Windows account.
echo.
echo Please install Python from:
echo https://www.python.org/downloads/
echo.
echo During install, tick: Add python.exe to PATH
echo Then double-click this file again.
pause
exit /b 1
