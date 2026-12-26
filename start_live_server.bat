@echo off
setlocal
rem Launch the live local web server with refresh button and avatar thumbnails, and open it in the browser.
cd /d "%~dp0"

python visualizer.py --serve --open %*
if errorlevel 1 (
    echo.
    echo [ERROR] Live server exited with an error. Check your .env settings and port availability.
    pause
    exit /b 1
)
