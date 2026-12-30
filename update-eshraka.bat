@echo off
rem Gets the newest Eshraka version from GitHub and installs it on the TEST
rem system only (http://localhost:8001). The LIVE system is not touched:
rem after trying the change on Test, double-click approve-live-update.bat.
rem Double-click to update now. The automatic update runs this every hour.

rem This file can be replaced by the update itself, so it runs from a copy.
if not "%ESHRAKA_UPDATE_COPY%"=="1" (
  set "ESHRAKA_UPDATE_COPY=1"
  set "ESHRAKA_ROOT=%~dp0"
  copy /y "%~f0" "%TEMP%\eshraka-update-run.bat" >nul
  call "%TEMP%\eshraka-update-run.bat" %*
  exit /b
)
setlocal
cd /d "%ESHRAKA_ROOT%"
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
  docker image inspect eshraka-app:test >nul 2>&1 && goto startall
  echo Building the Test system for the first time...
  goto build
)

echo New version found.
git merge --ff-only --quiet origin/main || (echo Could not apply the update: files in this folder were changed by hand. & goto fail)

:build
echo Building the new version for the Test system (this can take a few minutes)...
docker compose build web-test || goto fail
docker compose up -d --no-build db backup web-test || goto fail
for /f %%i in ('git rev-parse --short HEAD') do set VER=%%i
> test.version echo %VER%
echo Test system updated to version %VER%: http://localhost:8001
echo Try it there. When it is right, double-click approve-live-update.bat to install it on Live.

:startall
docker compose up -d --no-build db backup web-test >nul 2>&1
docker image inspect eshraka-app:live >nul 2>&1 && docker compose up -d --no-build web-live >nul 2>&1
docker image inspect eshraka-app:live >nul 2>&1 || echo Live has no approved version yet. Double-click approve-live-update.bat once.
echo Done.
goto done

:fail
echo UPDATE FAILED. See the message above. The Live system was not changed.
if /i not "%QUIET%"=="auto" pause
exit /b 1

:done
if /i not "%QUIET%"=="auto" pause
exit /b 0
