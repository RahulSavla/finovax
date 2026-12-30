@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" configure_ai.py
) else (
  python configure_ai.py
)
pause
