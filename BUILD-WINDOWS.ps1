param([switch]$SkipInstaller, [string]$IsccPath = "", [string]$PythonPath = "")
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot
function Check-Exit($action) { if ($LASTEXITCODE -ne 0) { throw "$action failed (exit $LASTEXITCODE)" } }
if ($env:OS -ne 'Windows_NT') { throw 'Windows x64 is required' }
if ($PythonPath) {
  & $PythonPath -c "import struct,sys; assert struct.calcsize('P') == 8 and sys.version_info[:2] == (3,12)"
  Check-Exit 'Python x64 check'
  & $PythonPath -m venv .venv-desktop
} else {
  py -3.12 -c "import struct; assert struct.calcsize('P') == 8"
  Check-Exit 'Python x64 check'
  py -3.12 -m venv .venv-desktop
}
Check-Exit 'Virtual environment'
$python = Join-Path $PSScriptRoot '.venv-desktop\Scripts\python.exe'
& $python -m pip install -r requirements-desktop.txt -r requirements-test-local.txt
Check-Exit 'Dependencies'
& $python -m playwright install chromium
Check-Exit 'Browser test runtime'
& $python -m unittest discover -s tests
Check-Exit 'Local CRM regression tests'
& $python -m unittest discover -s tests/reference
Check-Exit 'Template import tests'
& $python -m PyInstaller --noconfirm --clean --onedir --windowed --name SAURES-CRM --collect-all webview --collect-all pythonnet --collect-all clr_loader --hidden-import openpyxl --add-data 'web;web' --add-data 'VERSION;.' desktop_app.py
Check-Exit 'PyInstaller'
$exe = Join-Path $PSScriptRoot 'dist\SAURES-CRM\SAURES-CRM.exe'
if (!(Test-Path $exe)) { throw 'Missing desktop executable' }
$report = Join-Path $PSScriptRoot 'dist\desktop-smoke.json'
Remove-Item $report -ErrorAction SilentlyContinue
$proc = Start-Process -FilePath $exe -ArgumentList @('--self-test', ('"'+$report+'"')) -Wait -PassThru
if ($proc.ExitCode -ne 0 -or !(Test-Path $report)) { throw 'Frozen app smoke test failed' }
if ((Get-Content $report -Raw | ConvertFrom-Json).status -ne 'ok') { throw 'Smoke test did not report ok' }
if (!$SkipInstaller) {
  if (!$IsccPath) {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { $IsccPath = $cmd.Source }
    else { $IsccPath = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe' }
  }
  if (!(Test-Path $IsccPath)) { throw 'Install Inno Setup 6.3+ or provide -IsccPath' }
  & $IsccPath 'installers\SAURES-CRM.iss'
  Check-Exit 'Inno Setup'
  $setup = Join-Path $PSScriptRoot 'release\SAURES-CRM-Desktop-v0.13.0-Setup-x64.exe'
  if (!(Test-Path $setup)) { throw 'Missing installer' }
  Get-FileHash -Algorithm SHA256 $setup | Format-List | Out-File "$setup.sha256.txt" -Encoding utf8
}
