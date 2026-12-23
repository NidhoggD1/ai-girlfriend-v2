@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag a folder containing role.json onto this file.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" tools\build-role-pack.py --pack "%~1"
if errorlevel 1 (pause & exit /b 1)
echo Refresh the role stage to see your imported character.
pause
