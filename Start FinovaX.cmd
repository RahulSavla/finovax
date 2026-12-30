@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv || goto fail
)
if not exist ".venv\ready" (
  ".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt || goto fail
  echo installed > ".venv\ready"
)
".venv\Scripts\python.exe" run.py
if errorlevel 1 goto fail
exit /b 0
:fail
echo Setup failed. See the error above and README.md.
pause
exit /b 1
