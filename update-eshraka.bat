@echo off
rem Gets the newest Eshraka version from GitHub and restarts the system.
rem Double-click to update now. The automatic update runs this every hour.
setlocal
cd /d "%~dp0"
set QUIET=%1

rem Use Git for Windows if installed; otherwise the copy of Git inside GitHub Desktop.
where git >nul 2>&1 && goto gitready
for /d %%d in ("%LOCALAPPDATA%\GitHubDesktop\app-*") do (
  if exist "%%d\resources\app\git\cmd\git.exe" set "PATH=%%d\resources\app\git\cmd;%PATH%"
)
where git >nul 2>&1 || (echo Git was not found. Install Git for Windows from git-scm.com and try again. & goto fail)
:gitready

echo [%date% %time%] Checking for updates...

rem Wait for Docker Desktop to be ready (up to 5 minutes, e.g. right after login).
set /a tries=0
:waitdocker
docker info >nul 2>&1 && goto dockerready
set /a tries+=1
if %tries% geq 30 (echo Docker Desktop is not running. Start it and try again. & goto fail)
ping -n 11 127.0.0.1 >nul
goto waitdocker
:dockerready

git fetch --quiet origin main || (echo Could not reach GitHub. Check the internet connection. & goto fail)
for /f %%i in ('git rev-parse HEAD') do set OLD=%%i
for /f %%i in ('git rev-parse origin/main') do set NEW=%%i
if "%OLD%"=="%NEW%" (
  echo Already up to date.
  docker compose up -d || goto fail
  goto done
)

echo New version found. Backing up the Live database first...
docker compose exec -T backup sh -c "pg_dump -h db -U $POSTGRES_USER -Fc eshraka_live > /backups/eshraka_live_before-update_$(date +%%Y-%%m-%%d_%%H%%M).dump" || (echo Backup failed, update stopped. Nothing was changed. & goto fail)

git merge --ff-only --quiet origin/main || (echo Could not apply the update: files in this folder were changed by hand. & goto fail)
echo Restarting with the new version (this can take a few minutes)...
docker compose up -d --build || goto fail
echo Updated successfully.
goto done

:fail
echo UPDATE FAILED. See the message above.
if /i not "%QUIET%"=="auto" pause
exit /b 1

:done
if /i not "%QUIET%"=="auto" pause
exit /b 0
