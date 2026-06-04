@echo off
setlocal

set "ROOT=%~dp0"
cd /d "%ROOT%frontend"

echo Frontend root: %CD%

where npm >nul 2>nul
if errorlevel 1 (
    echo npm was not found. Please install Node.js first.
    pause
    exit /b 1
)

if not exist "node_modules" (
    echo Installing frontend dependencies...
    call npm install
    if errorlevel 1 (
        echo Failed to install frontend dependencies.
        pause
        exit /b 1
    )
)

echo Starting frontend dev server...
call npm run dev -- --host 0.0.0.0 --port 5310
if errorlevel 1 (
    echo Frontend dev server failed to start.
)

pause
endlocal
