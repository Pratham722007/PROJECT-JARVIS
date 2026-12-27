@echo off
setlocal

set "PROJECT_ROOT=%~dp0"
if "%PROJECT_ROOT:~-1%"=="\" set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"

set "VENV_PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
set "ENTRY_POINT=%PROJECT_ROOT%\main.py"

if not exist "%VENV_PYTHON%" (
    echo [ERROR] Virtual environment not found at:
    echo   "%VENV_PYTHON%"
    echo.
    echo Run scripts\setup.ps1 or create it manually with Python 3.12:
    echo   python -m venv .venv
    exit /b 1
)

if not exist "%ENTRY_POINT%" (
    echo [ERROR] Entry point not found at:
    echo   "%ENTRY_POINT%"
    exit /b 1
)

"%VENV_PYTHON%" "%ENTRY_POINT%" %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
