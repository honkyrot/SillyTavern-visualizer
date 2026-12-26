@echo off
setlocal
rem Generate the standalone HTML snapshot AND start the live local web server from a single scan.
cd /d "%~dp0"

python visualizer.py --both --open %*
if errorlevel 1 (
    echo.
    echo [ERROR] Visualizer exited with an error. Check your .env settings and port availability.
    pause
    exit /b 1
)
