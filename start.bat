@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set CHECK_ONLY=0
if "%~1"=="--check" set CHECK_ONLY=1

where py >nul 2>&1
if %errorlevel%==0 (
    set PY_CMD=py -3
) else (
    set PY_CMD=python
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment .venv...
    %PY_CMD% -m venv .venv
    if errorlevel 1 exit /b 1
)

if not exist ".venv\.deps_installed" (
    echo Installing dependencies from requirements.txt...
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
    echo ok > .venv\.deps_installed
)

if %CHECK_ONLY%==1 (
    .venv\Scripts\python.exe scripts\doctor.py --allow-missing-token
    exit /b %errorlevel%
)

.venv\Scripts\python.exe scripts\setup_wizard.py
if errorlevel 1 exit /b 1

.venv\Scripts\python.exe scripts\doctor.py
if errorlevel 1 exit /b 1

echo Starting school-tg-bot...
.venv\Scripts\python.exe run.py
