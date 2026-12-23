@echo off
rem Call analysis and the website Copilot, on the RTX PC. Starts again by itself if it ever stops.
cd /d "%~dp0"
:again
.venv\Scripts\python.exe -u cloud_worker.py >nul 2>&1
timeout /t 30 /nobreak >nul
goto again
