@echo off
setlocal
set "CRM_ROOT=%~dp0"
set "TOOLCHAIN=%~dp0..\local-toolchain"
set "PYTHON=%TOOLCHAIN%\python-test-venv\Scripts\python.exe"
set "NODE=%TOOLCHAIN%\node-v22.24.0-win-x64"
set "PG=%TOOLCHAIN%\postgresql-16.16-x64\pgsql\bin"
set "PYTHONPATH="
set "PYTHONHOME="
set "PATH=%NODE%;%PG%;%SystemRoot%\System32"
if not exist "%PYTHON%" goto missing
if not exist "%NODE%\node.exe" goto missing
if not exist "%PG%\pg_dump.exe" goto missing
if not exist "%CRM_ROOT%\next\tools\managed_demo_backup.py" goto missing
if "%~1"=="--help" goto help
if "%~2"=="" goto usage
if not "%~3"=="" goto usage
if "%~1"=="backup" goto run
if "%~1"=="verify" goto run
:usage
echo Usage: "%~nx0" backup^|verify "ABSOLUTE_ARCHIVE_FILE"
echo Stop the managed local CRM before backup. No restore is offered.
exit /b 2
:run
"%PYTHON%" "%CRM_ROOT%\next\tools\managed_demo_backup.py" "%~1" "%~2"
exit /b %ERRORLEVEL%
:help
"%PYTHON%" "%CRM_ROOT%\next\tools\managed_demo_backup.py" --help
exit /b %ERRORLEVEL%
:missing
echo Exact prepared runtime or retained offline toolchain missing. No automatic download.
exit /b 1
