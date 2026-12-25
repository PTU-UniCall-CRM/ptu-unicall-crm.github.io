@echo off
rem One-time load of the previous intake workbook (Main admission 2026-27). Double-click, follow the questions.
rem   load_old_intake.cmd           backup, check against the live database, then load after you type YES
rem   load_old_intake.cmd undo NAME removes everything one load created (NAME is printed at the end of the load)
setlocal
cd /d "%~dp0"
set PY=.venv\Scripts\python.exe
if not exist "%PY%" (echo Python of this project not found: %PY% & pause & exit /b 1)
if not exist ".env" (echo .env not found next to this file & pause & exit /b 1)
set BACKUPS=%USERPROFILE%\UniCall_Backups
if not exist "%BACKUPS%" mkdir "%BACKUPS%"

if /i "%~1"=="undo" goto undo

echo.
set /p FILE=Drag the "Main admission 2026-27" file here and press Enter: 
set FILE=%FILE:"=%
if not exist "%FILE%" (echo File not found. & pause & exit /b 1)
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmm"') do set STAMP=%%i

set SHAREPOINT_EXCEL_PATH=%FILE%
set SHAREPOINT_SHEETS=All,Rejected,IFY,IFYS,Bio
set SHAREPOINT_INTAKE=2026
set SHAREPOINT_BATCH=2026-27-%STAMP%

echo.
echo [1/4] Saving a backup of all applicants ...
"%PY%" sharepoint_sync.py --backup "%BACKUPS%\applicants_before_%SHAREPOINT_BATCH%.json"
if errorlevel 1 (echo Backup failed. Nothing was changed. & pause & exit /b 1)

echo.
echo [2/4] Check against the live database (nothing is written) ...
"%PY%" sharepoint_sync.py --dry-run --live > "%BACKUPS%\check_%SHAREPOINT_BATCH%.txt"
if errorlevel 1 (echo Check failed. Nothing was changed. & pause & exit /b 1)
type "%BACKUPS%\check_%SHAREPOINT_BATCH%.txt"
echo.
echo "created" is what would be added. "existing" is skipped (already in UniCall or repeated in the file).
echo "intake_list" are unfinished applicants that go only to the "2026 intake" list.
set /p OK=Type YES (capital letters) to load now, anything else cancels: 
if not "%OK%"=="YES" (echo Cancelled. Nothing was changed. & pause & exit /b 0)

echo.
echo [3/4] Stopping the running list sync ...
powershell -NoProfile -Command "$p=Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*sharepoint_sync.py*--watch*' }; if($p){ $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; exit 10 } else { exit 0 }"
set WAS=%errorlevel%

echo [4/4] Loading ...
"%PY%" sharepoint_sync.py
set RC=%errorlevel%

if "%WAS%"=="10" (echo Starting the list sync again ... & start "" /min cmd /c start_sharepoint_sync.cmd)
echo.
if not "%RC%"=="0" (echo THE LOAD FAILED. Send a screenshot. Backup: %BACKUPS%\applicants_before_%SHAREPOINT_BATCH%.json & pause & exit /b 1)
echo Done. Check "2026 intake" under More tools.
echo To undo this load: load_old_intake.cmd undo %SHAREPOINT_BATCH%
echo Backup: %BACKUPS%\applicants_before_%SHAREPOINT_BATCH%.json
pause
exit /b 0

:undo
if "%~2"=="" (echo Give the load name, for example: load_old_intake.cmd undo 2026-27-20261225-1030 & pause & exit /b 1)
set /p OK=Type YES to delete every applicant created by load %~2: 
if not "%OK%"=="YES" (echo Cancelled. & pause & exit /b 0)
"%PY%" sharepoint_sync.py --undo "%~2"
pause
