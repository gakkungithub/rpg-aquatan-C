@echo off
rem Install or update the game if needed, then start it
if not exist "%~dp0launcher.ps1" (
    echo Extract the whole zip file first, then open this file again.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1" -Action start
rem Keep the window open unless the game ended normally, so that messages can be read
if errorlevel 1 pause
