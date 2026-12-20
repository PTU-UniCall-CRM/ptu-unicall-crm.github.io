@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher not found. Install Python 3.10 or newer from python.org and enable Add Python to PATH.
  pause
  exit /b 1
)
py -3 -m venv .venv
if errorlevel 1 goto :error
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error
if not exist ".env" copy ".env.example" ".env"
echo.
echo Installation completed. Edit .env, then run start_watcher.bat.
where ffmpeg >nul 2>nul
if errorlevel 1 echo WARNING: ffmpeg is not on PATH. Recordings will wait in Incoming until it is installed.
echo.
pause
exit /b 0
:error
echo Installation failed. Check the error above.
pause
exit /b 1
