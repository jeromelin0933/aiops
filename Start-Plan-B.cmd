@echo off
setlocal
cd /d "%~dp0"
set "PLAN_B_PYTHON=%~dp0..\venv\Scripts\python.exe"
if not exist "%PLAN_B_PYTHON%" (
    echo Plan B Python environment is missing.
    pause
    exit /b 1
)
if not "%~1"=="" goto run
echo [1] Native demo  [2] Jira / Discord demo  [3] Recorded RCA  [4] External data offline
choice /c 1234 /n /m "Mode (1, 2, 3 or 4): "
if errorlevel 4 goto externalLocal
if errorlevel 3 goto recorded
if errorlevel 2 goto operations
:run
"%PLAN_B_PYTHON%" -I -B demo\plan-b\launch.py %*
goto result
:operations
"%PLAN_B_PYTHON%" -I -B demo\plan-b\launch.py --operations
goto result
:recorded
"%PLAN_B_PYTHON%" -I -B demo\plan-b\launch.py --recorded
goto result
:externalLocal
"%PLAN_B_PYTHON%" -I -B demo\plan-b\launch.py --external-local
:result
if errorlevel 1 pause
