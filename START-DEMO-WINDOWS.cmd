@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3 launch.py
if errorlevel 1 pause
exit /b
:python
where python >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.10 or later from python.org, then try again.
  pause
  exit /b 1
)
python launch.py
if errorlevel 1 pause
