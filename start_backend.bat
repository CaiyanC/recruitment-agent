@echo off
setlocal

set "ROOT=%~dp0"
cd /d "%ROOT%"

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment...
    py -3 -m venv .venv
    if errorlevel 1 (
        echo Failed to create virtual environment.
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
if errorlevel 1 (
    echo Failed to activate virtual environment.
    pause
    exit /b 1
)

python -m pip install --upgrade pip
pip install -r "backend\requirements.txt"
if errorlevel 1 (
    echo Failed to install backend dependencies.
    pause
    exit /b 1
)

cd /d "%ROOT%backend"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8010

pause
endlocal
