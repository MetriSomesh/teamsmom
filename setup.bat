@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ================================================
echo   TeamsMoM Office Laptop Setup
echo ================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ not found on PATH.
    echo Install Python 3.11 from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

for /f "tokens=*" %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo [OK] Found %PYVER%

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [WARN] FFmpeg not found on PATH. Audio replay MP3 compression needs FFmpeg.
    echo        Install via: winget install Gyan.FFmpeg
) else (
    echo [OK] Found FFmpeg
)

set AGY_FOUND=0
where agy >nul 2>&1 && set AGY_FOUND=1
if exist "%USERPROFILE%\.gemini\bin\agy.exe" set AGY_FOUND=1
if "!AGY_FOUND!"=="1" (
    echo [OK] Found Antigravity CLI ^(agy.exe^)
) else (
    echo [WARN] Antigravity CLI ^(agy.exe^) not found yet. Install and run "agy login".
)

if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Creating virtual environment in .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv
        pause
        exit /b 1
    )
)

echo.
echo Upgrading pip and installing TeamsMoM dependencies ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

if not exist "config.json" (
    copy /Y "config.example.json" "config.json" >nul
    echo [OK] Created config.json ^(Low CPU Antigravity Audio mode default^)
)

echo.
echo [DONE] TeamsMoM is ready!
echo Launch anytime by double clicking teamsmom.bat
echo Press S inside TeamsMoM to add your name, aliases, team glossary, and output folder.
echo.
pause
