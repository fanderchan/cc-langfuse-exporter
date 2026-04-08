@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_CMD=python"
where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set "PYTHON_CMD=py -3"
)

%PYTHON_CMD% scripts\replay-recent-claude-sessions.py --limit 10
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if "%EXIT_CODE%"=="0" (
    echo Scan and replay finished.
) else (
    echo Scan and replay finished with exit code %EXIT_CODE%.
)

pause
exit /b %EXIT_CODE%
