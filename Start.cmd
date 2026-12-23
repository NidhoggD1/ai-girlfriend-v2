@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run uv sync --locked first. & pause & exit /b 1)
".venv\Scripts\python.exe" desktop.py start
if errorlevel 1 pause
