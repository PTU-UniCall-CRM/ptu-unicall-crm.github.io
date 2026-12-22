@echo off
rem One click: install, check, sign in to Telegram, start the shift. Safe to run again.
cd /d "%~dp0"
where ffmpeg >nul 2>nul || winget install --id Gyan.FFmpeg -e
if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :fail
if not exist ".env" (copy ".env.example" ".env" >nul & echo Fill in .env, save it, then run this file again. & notepad .env & goto :end)
".venv\Scripts\python.exe" check_callcenter.py || goto :fail
".venv\Scripts\python.exe" telegram_caller.py status || ".venv\Scripts\python.exe" telegram_caller.py login || goto :fail
".venv\Scripts\python.exe" shift.py start || goto :fail
echo.
echo READY. Make a 30-second Telegram call; it should appear in UniCall within 5 minutes.
goto :end
:fail
echo.
echo NOT READY. Fix the FAIL lines above and run this file again.
:end
pause
