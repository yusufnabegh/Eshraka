@echo off
rem Installs the version that is running on the TEST system onto the LIVE
rem system (http://localhost:8000). Run it only after trying the change on Test.
rem 1. backs up the Live database   2. keeps the current Live version for undo
rem 3. starts Live on the Test version (database updates run by themselves)
setlocal
cd /d "%~dp0"

docker info >nul 2>&1 || (echo Docker Desktop is not running. Start it and try again. & goto fail)
docker image inspect eshraka-app:test >nul 2>&1 || (echo There is no Test version yet. Double-click update-eshraka.bat first. & goto fail)

set TESTVER=unknown
set LIVEVER=none
if exist test.version set /p TESTVER=<test.version
if exist live.version set /p LIVEVER=<live.version

echo.
echo   Live is running version: %LIVEVER%
echo   Test is running version: %TESTVER%
echo.
if "%TESTVER%"=="%LIVEVER%" (echo Live already runs the Test version. Nothing to do. & goto done)
choice /c YN /m "Install the Test version on Live now"
if errorlevel 2 (echo Cancelled. Live was not changed. & goto done)

docker compose up -d --no-build db backup >nul || goto fail
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HHmm"') do set STAMP=%%i
set BACKUP=eshraka_live_before-%TESTVER%_%STAMP%.dump
echo Backing up the Live database to backups\%BACKUP% ...
docker compose exec -T backup sh -c "pg_dump -h db -U $POSTGRES_USER -Fc eshraka_live > /backups/%BACKUP%" || (echo Backup failed, nothing was changed. & goto fail)

rem Keep the current Live version so restore-live-backup.bat can go back to it.
docker image inspect eshraka-app:live >nul 2>&1 && docker tag eshraka-app:live eshraka-app:live-previous
if exist live.version copy /y live.version live-previous.version >nul

docker tag eshraka-app:test eshraka-app:live || goto fail
echo Starting Live on version %TESTVER% ...
docker compose up -d --no-build web-live || goto fail
> live.version echo %TESTVER%
>> live-versions.log echo %date% %time%  Live: %LIVEVER% to %TESTVER%  backup: %BACKUP%
echo.
echo Live now runs version %TESTVER%. Backup: backups\%BACKUP%
echo If something is wrong, double-click restore-live-backup.bat to go back.
goto done

:fail
echo APPROVAL FAILED. See the message above.
pause
exit /b 1

:done
pause
exit /b 0
