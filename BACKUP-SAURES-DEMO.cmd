@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3 demo_ops.py backup
pause
exit /b
:python
python demo_ops.py backup
pause
