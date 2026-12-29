@echo off
title Video Finder
cd /d "%~dp0"

if not exist ".env" (
    echo The .env file is missing. See "Set up" in README.md.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Installing, this happens only once...
    uv sync
    if errorlevel 1 (
        echo Installing failed. Check that uv is installed and you are online.
        pause
        exit /b 1
    )
)

echo Starting Video Finder. It opens in your browser.
echo Keep this window open while you use it. Close it to stop.
".venv\Scripts\python.exe" -m streamlit run app.py
if errorlevel 1 pause
