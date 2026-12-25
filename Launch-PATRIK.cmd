@echo off
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\PATRIK-AI\venv312\Scripts\python.exe"
if not exist "%PY%" (
    echo PATRIK needs its Python 3.12 environment. Run install.ps1 first.
    pause
    exit /b 1
)
"%PY%" "%~dp0desktop_launcher.py" %*
if errorlevel 1 (
    pause
    exit /b 1
)
exit /b 0
