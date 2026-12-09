@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3 launch.py --local
if errorlevel 1 pause
exit /b
:python
python launch.py --local
if errorlevel 1 pause
