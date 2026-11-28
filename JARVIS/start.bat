@echo off
setlocal EnableDelayedExpansion
title JARVIS - Local AI Assistant

:: 1. Open the project directory (where start.bat lives)
cd /d "%~dp0"

echo ========================================
echo              JARVIS
echo        LOCAL AI ASSISTANT
echo ========================================
echo.
echo [ BOOT   ] Project directory: %CD%

:: 2. Verify required project files exist
if not exist "main.py" (
    echo [ ERROR  ] Required file "main.py" was not found in %CD%.
    echo            Make sure you extracted or cloned the complete JARVIS repository.
    echo.
    pause
    exit /b 1
)

if not exist "config\settings.yaml" (
    echo [ ERROR  ] Required file "config\settings.yaml" was not found.
    echo.
    pause
    exit /b 1
)

:: 3. Check Python availability
set "PYTHON_CMD="
where python >nul 2>nul
if %errorlevel%==0 (
    set "PYTHON_CMD=python"
) else (
    where py >nul 2>nul
    if %errorlevel%==0 (
        set "PYTHON_CMD=py -3"
    )
)

if "%PYTHON_CMD%"=="" (
    echo [ ERROR  ] Python 3 was not found in PATH.
    echo            Please install Python 3.10+ from https://www.python.org/downloads/
    echo            and check "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

for /f "delims=" %%v in ('%PYTHON_CMD% --version 2^>^&1') do set "PY_VER=%%v"
echo [ PYTHON ] %PY_VER%

:: 4. Activate virtual environment if present, or offer safe first-run setup
if exist ".venv\Scripts\activate.bat" (
    echo [ VENV   ] Activating .venv...
    call ".venv\Scripts\activate.bat"
) else if exist "venv\Scripts\activate.bat" (
    echo [ VENV   ] Activating venv...
    call "venv\Scripts\activate.bat"
) else (
    echo.
    echo [ SETUP  ] No virtual environment ^(.venv^) detected.
    echo            Jarvis can create a lightweight .venv and install Phase 1
    echo            core packages ^(PyYAML, httpx, pytest^) — no AI models will be downloaded.
    echo.
    set /p "CREATE_VENV=Create .venv and install core dependencies now? (Y/N, or S to run with system Python): "
    if /I "!CREATE_VENV!"=="Y" (
        echo [ SETUP  ] Creating .venv...
        %PYTHON_CMD% -m venv .venv
        if errorlevel 1 (
            echo [ ERROR  ] Failed to create virtual environment.
            pause
            exit /b 1
        )
        call ".venv\Scripts\activate.bat"
        echo [ SETUP  ] Installing lightweight Phase 1 dependencies from requirements.txt...
        python -m pip install --upgrade pip
        python -m pip install -r requirements.txt
        if errorlevel 1 (
            echo [ WARN   ] Some optional dependencies failed to install. Continuing...
        )
    ) else if /I "!CREATE_VENV!"=="S" (
        echo [ SETUP  ] Continuing with system Python ^(standard-library fallback enabled^).
    ) else (
        echo.
        echo [ INFO   ] Manual setup commands:
        echo            python -m venv .venv
        echo            .venv\Scripts\activate
        echo            pip install -r requirements.txt
        echo            Then double-click start.bat again.
        echo.
        pause
        exit /b 0
    )
)

echo.
:: 5. Start Jarvis (passes any command-line flags like --check)
%PYTHON_CMD% main.py %*
set "EXIT_CODE=%errorlevel%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ EXIT   ] Jarvis exited with code %EXIT_CODE%.
    pause
) else (
    echo.
    echo [ EXIT   ] Jarvis session ended cleanly.
    pause
)

endlocal
exit /b %EXIT_CODE%
