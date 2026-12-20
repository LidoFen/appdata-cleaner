@echo off
cd /d "%~dp0"
echo AppData Cleaner Launcher
echo.

REM Check for admin rights
net session >nul 2>&1
if %errorLevel% == 0 (
  echo Running with administrator privileges...
  echo.
  ) else (
  echo This program requires administrator privileges.
  echo Please run this batch file as Administrator.
  echo.
  pause
  exit /b 1
)

REM Check if Python is installed
python --version >nul 2>&1
if %errorLevel% == 0 (
  echo Python found.
  ) else (
  echo Python is not installed or not in PATH.
  echo Please install Python first.
  pause
  exit /b 1
)

REM Keep everything inside this folder: dependencies go into venv\
REM (the same folder setup.bat and build.bat use). Delete venv\ to remove them.
if not exist "venv\Scripts\python.exe" (
  echo Creating virtual environment in %~dp0venv ...
  python -m venv venv
  if errorlevel 1 (
    echo Could not create the virtual environment.
    pause
    exit /b 1
  )
)

REM Install requirements if needed
if exist requirements.txt (
  echo Installing/updating requirements into venv...
  "venv\Scripts\python.exe" -m pip install -r requirements.txt
  echo.
)

REM Run the application with pythonw.exe: no console window, so the taskbar
REM shows only the app with its own icon (python.exe adds a Python console
REM button). This window closes once the app has started.
echo Starting AppData Cleaner...
if exist "venv\Scripts\pythonw.exe" (
  start "" "venv\Scripts\pythonw.exe" appdata_cleaner.py
) else (
  "venv\Scripts\python.exe" appdata_cleaner.py
  pause
)
