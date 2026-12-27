@echo off
rem UniCall call recorder for an operator's PC. Send only this file to the operator; it downloads the rest. Safe to run again (updates).
setlocal
set "APP=%USERPROFILE%\PTU_UniCall"
if not defined UNICALL_REF set "UNICALL_REF=main"
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY (
  echo Installing Python...
  winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
  set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
if not exist "%APP%" mkdir "%APP%"
echo Downloading UniCall recorder...
"%SystemRoot%\System32\curl.exe" -fsSL -o "%TEMP%\unicall.zip" "https://github.com/PTU-UniCall-CRM/ptu-unicall-crm.github.io/archive/%UNICALL_REF%.zip" || goto fail
"%SystemRoot%\System32\tar.exe" -xf "%TEMP%\unicall.zip" -C "%APP%" --strip-components=1 || goto fail
del "%TEMP%\unicall.zip"
cd /d "%APP%" || goto fail
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv || goto fail
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements-recorder.txt || goto fail
".venv\Scripts\python.exe" recorder.py setup || goto fail
pause
exit /b 0
:fail
echo.
echo NOT READY. Read the line above, fix it and run this file again.
pause
exit /b 1
