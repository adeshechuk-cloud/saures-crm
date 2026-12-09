$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (!$env:DATABASE_URL) { throw 'Set DATABASE_URL for an already provisioned synthetic loopback saures_pilot schema' }
if (!(Test-Path 'dist/web/index.html') -or !(Test-Path 'dist/api/apps/api/src/main.js')) { throw 'Run npm run build first' }
$env:SAURES_PILOT_DEMO = '1'
$env:SAURES_PILOT_WEB = '1'
$env:SAURES_OLLAMA_ENABLED = '0'
Write-Host 'Open http://127.0.0.1:8790/ (synthetic data only)'
node dist/api/apps/api/src/main.js
if ($LASTEXITCODE -ne 0) { throw 'Pilot startup failed' }
