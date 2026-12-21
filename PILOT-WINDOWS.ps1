# Local web-only DEMO convenience. No installers, desktop wrapper, services or production mode.
param([ValidateSet('check','start','stop','status')][string]$Action='check')
$ErrorActionPreference='Stop'
$scriptPath=Join-Path $PSScriptRoot 'next\tools\pilot_windows.py'
# Prefer this workspace's existing local toolchain when present; no installs or downloads.
$toolchain=Join-Path (Split-Path -Parent $PSScriptRoot) 'work\local-toolchain'
if(-not (Test-Path -LiteralPath $toolchain -PathType Container)){$toolchain=Join-Path (Split-Path -Parent $PSScriptRoot) 'local-toolchain'}
$nodeDir=Join-Path $toolchain 'node-v22.24.0-win-x64'
$pgDir=Join-Path $toolchain 'postgresql-16.16-x64\pgsql\bin'
if(Test-Path -LiteralPath (Join-Path $nodeDir 'node.exe') -PathType Leaf){$env:PATH="$nodeDir;$env:PATH"}
if(Test-Path -LiteralPath (Join-Path $pgDir 'psql.exe') -PathType Leaf){$env:PATH="$pgDir;$env:PATH"}
$cachedPy=Join-Path $toolchain 'python-test-venv\Scripts\python.exe'
if(Test-Path -LiteralPath $cachedPy -PathType Leaf){ & $cachedPy $scriptPath $Action; exit $LASTEXITCODE }
# Otherwise use an already installed Python in PATH; no downloads or installation.
$py=Get-Command py.exe -ErrorAction SilentlyContinue
if($py){ & $py.Source -3 $scriptPath $Action; exit $LASTEXITCODE }
$py=Get-Command python.exe -ErrorAction SilentlyContinue
if(-not $py){Write-Error 'Installed Python 3 is required; no automatic installation.';exit 1}
& $py.Source $scriptPath $Action
exit $LASTEXITCODE
