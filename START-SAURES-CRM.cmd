@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3 run_local_demo.py
if errorlevel 1 pause
exit /b
:python
where python >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.10 or later from python.org.
  pause
  exit /b 1
)
python run_local_demo.py
if errorlevel 1 pause
