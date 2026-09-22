@echo off
setlocal
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" -m unittest discover -s tests -p test_dxf_regression.py -v
exit /b %errorlevel%
