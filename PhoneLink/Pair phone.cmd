@echo off
cd /d "%~dp0"
"%LOCALAPPDATA%\PATRIK-AI\venv312\Scripts\python.exe" link.py
if errorlevel 1 pause
