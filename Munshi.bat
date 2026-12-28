@echo off
rem Double-click to use Munshi. First time: sets everything up (a few minutes). After that:
rem opens the app in your browser, starting it in the background if it is not already running.
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\windows\launch.ps1"
if errorlevel 1 (
    echo.
    echo Munshi could not start. The message above says why.
    pause
)
