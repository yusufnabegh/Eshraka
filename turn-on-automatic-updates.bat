@echo off
rem Run once. After this, Windows checks for a new Eshraka version every hour
rem while you are logged in, and installs it by itself (with a backup first).
cd /d "%~dp0"
schtasks /create /f /tn "Eshraka update" /sc hourly /mo 1 /tr "wscript.exe \"%~dp0scripts\windows\run-hidden.vbs\"" || goto fail
echo.
echo Automatic updates are ON. Eshraka will check for a new version every hour.
echo The result of each check is written to update.log in this folder.
echo To stop them, double-click turn-off-automatic-updates.bat
pause
exit /b 0
:fail
echo Could not turn on automatic updates.
pause
exit /b 1
