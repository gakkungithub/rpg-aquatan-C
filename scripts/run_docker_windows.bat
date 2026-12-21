@echo off
rem Run run_docker_windows.ps1 by double-click (pass "novnc" to show the game in a browser)
if "%~1"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_docker_windows.ps1"
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_docker_windows.ps1" -Mode %1
)
pause
