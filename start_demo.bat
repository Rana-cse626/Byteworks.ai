@echo off
setlocal
cd /d "%~dp0"
echo Byteworks.ai - local DEMO setup (synthetic data only)
if not exist ".venv\Scripts\python.exe" (
  py -m venv .venv
  if errorlevel 1 goto :fail
)
".venv\Scripts\python.exe" -m pip install -r requirements-ai.txt
if errorlevel 1 goto :fail
".venv\Scripts\python.exe" app.py model-setup
if errorlevel 1 goto :fail
".venv\Scripts\python.exe" app.py demo
if errorlevel 1 goto :fail
echo Open http://127.0.0.1:8000 in your browser.
".venv\Scripts\python.exe" app.py run
if errorlevel 1 goto :fail
exit /b 0
:fail
echo Setup or server failed. Verify Python, AI dependency installation, model download and internet connection.
pause
exit /b 1
