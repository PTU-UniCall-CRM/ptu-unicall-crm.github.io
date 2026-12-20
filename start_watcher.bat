@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment not found. Run install_agent.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" microsip_bridge.py --telegram
pause
