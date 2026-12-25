@echo off
rem Export the records or delete the game
if not exist "%~dp0launcher.ps1" (
    echo Extract the whole zip file first, then open this file again.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1" -Action manage
pause
