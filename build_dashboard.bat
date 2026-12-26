@echo off
setlocal
rem Build the standalone one-and-done interactive HTML dashboard and open it in the default browser.
cd /d "%~dp0"

python visualizer.py --build --open %*
if errorlevel 1 (
    echo.
    echo [ERROR] Build failed. Check your .env settings and Python installation.
    pause
    exit /b 1
)

echo.
pause
