@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe -u sharepoint_sync.py --watch >> sharepoint_sync.log 2>&1
