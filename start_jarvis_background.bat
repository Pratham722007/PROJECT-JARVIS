@echo off
rem Starts "Hey JARVIS" with a tray icon and no window. Exit from the tray icon.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo JARVIS is not set up yet. Run scripts\setup.ps1 first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py --background
