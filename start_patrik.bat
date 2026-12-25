@echo off
cd /d "%~dp0"
set "VENV_PY=%LOCALAPPDATA%\PATRIK-AI\venv312\Scripts\python.exe"
if not exist "%VENV_PY%" (
 echo Python 3.12 environment missing. Run the original installer or restore the environment.
 pause
 exit /b 1
)
"%VENV_PY%" app.py %*
if errorlevel 1 pause
