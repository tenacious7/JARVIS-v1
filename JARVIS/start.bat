@echo off
setlocal
title JARVIS - Local AI Assistant

:: Move to the directory containing this file
cd /d "%~dp0"

echo ========================================
echo              JARVIS
echo        LOCAL AI ASSISTANT
echo ========================================
echo.
echo [ BOOT   ] Project directory: %CD%

:: Verify project files
if not exist "main.py" (
    echo [ ERROR  ] main.py not found.
    pause
    exit /b 1
)

if not exist "config\settings.yaml" (
    echo [ ERROR  ] config\settings.yaml not found.
    pause
    exit /b 1
)

:: Use existing system Python only
set "PYTHON_CMD="

where python >nul 2>nul
if not errorlevel 1 (
    set "PYTHON_CMD=python"
) else (
    where py >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3"
)

if "%PYTHON_CMD%"=="" (
    echo [ ERROR  ] Python was not found.
    pause
    exit /b 1
)

echo [ PYTHON ] Using system Python
%PYTHON_CMD% --version

:: Check existing dependencies without installing anything
echo.
echo [ CHECK  ] Checking existing Python dependencies...

%PYTHON_CMD% -c "import yaml, httpx; print('PyYAML:', yaml.__version__); print('httpx:', httpx.__version__)"
if errorlevel 1 (
    echo.
    echo [ WARN   ] One or more dependencies are missing.
    echo            No packages will be downloaded automatically.
    echo            Please install missing packages manually if required.
)

:: Launch Jarvis
echo.
echo [ START  ] Launching local Jarvis...
echo.

%PYTHON_CMD% main.py %*
set "EXIT_CODE=%errorlevel%"

echo.
if "%EXIT_CODE%"=="0" (
    echo [ EXIT   ] Jarvis session ended cleanly.
) else (
    echo [ EXIT   ] Jarvis exited with code %EXIT_CODE%.
)

pause
endlocal
exit /b %EXIT_CODE%
