@echo off
setlocal
cd /d "%~dp0"
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe main.py
    exit /b 0
)
python main.py
if errorlevel 1 pause
