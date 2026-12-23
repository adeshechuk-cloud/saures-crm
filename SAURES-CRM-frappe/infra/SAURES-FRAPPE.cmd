@echo off
setlocal
set "PYTHON=%~dp0..\..\work\local-toolchain\python-test-venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo Retained local Python unavailable. No automatic download or fallback.
  exit /b 1
)
if "%~1"=="" (
  "%PYTHON%" "%~dp0local.py" preflight
) else (
  "%PYTHON%" "%~dp0local.py" %*
)
exit /b %ERRORLEVEL%
