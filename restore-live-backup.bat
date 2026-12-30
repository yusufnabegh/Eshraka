@echo off
rem Puts the LIVE database back to a backup, and (if you choose) Live back to
rem the version it ran before the last approved update. Use it only when an
rem update went wrong. Everything entered on Live after that backup is lost.
setlocal
cd /d "%~dp0"

docker info >nul 2>&1 || (echo Docker Desktop is not running. Start it and try again. & goto fail)
if not exist backups\eshraka_live_*.dump (echo No Live backups found in the backups folder. & goto fail)

echo Live backups, newest first:
echo.
dir /b /o-d backups\eshraka_live_*.dump
echo.
set /p FILE=Type or paste the backup file name to restore: 
if not exist "backups\%FILE%" (echo That file is not in the backups folder. Nothing was changed. & goto fail)

echo.
echo WARNING: Live data entered after this backup will be lost.
set /p SURE=Type RESTORE to continue: 
if not "%SURE%"=="RESTORE" (echo Cancelled. Nothing was changed. & goto done)

set GOBACK=N
docker image inspect eshraka-app:live-previous >nul 2>&1 && (
  choice /c YN /m "Also put Live back on the version it ran before the last update"
  if not errorlevel 2 set GOBACK=Y
)

docker compose up -d --no-build db backup >nul || goto fail
echo Stopping Live...
docker compose stop web-live
echo Restoring %FILE% ...
docker compose exec -T backup sh -c "pg_restore -h db -U $POSTGRES_USER --clean --if-exists --no-owner -d eshraka_live /backups/%FILE%" || (echo Restore reported errors. Check the messages above before using Live. & goto startlive)

if "%GOBACK%"=="Y" (
  docker tag eshraka-app:live-previous eshraka-app:live
  if exist live-previous.version copy /y live-previous.version live.version >nul
)

:startlive
docker compose up -d --no-build web-live || goto fail
>> live-versions.log echo %date% %time%  RESTORED %FILE%  previous version: %GOBACK%
echo Live is running again on the restored data.
goto done

:fail
echo RESTORE FAILED. See the message above.
pause
exit /b 1

:done
pause
exit /b 0
