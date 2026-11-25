@echo off
setlocal
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" -m pytest -q
exit /b %errorlevel%
