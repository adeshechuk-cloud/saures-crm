# Actual installer rehearsal, restricted to disposable GitHub-hosted Windows runners.
# No live CRM or user data. The installer remains an unsigned local-demo candidate.
param([Parameter(Mandatory=$true)][string]$InstallerPath)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'Only disposable GitHub-hosted Windows runners are supported'
}
$installer = (Resolve-Path $InstallerPath).Path
$root = Join-Path $env:RUNNER_TEMP ('saures-install-'+[Guid]::NewGuid().ToString('N'))
$dest = Join-Path $root 'app'
$report = Join-Path $root 'installed-smoke.json'
New-Item -ItemType Directory -Path $root | Out-Null
$uninstaller = Join-Path $dest 'unins000.exe'
$evidence = [ordered]@{ installer_sha256=(Get-FileHash -Algorithm SHA256 $installer).Hash; installed=$false; self_test=$false; uninstalled=$false; gui_tested=$false; production_release=$false }
try {
    $p = Start-Process -FilePath $installer -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/TASKS=""',('/DIR="'+$dest+'"')) -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Installer exit $($p.ExitCode)" }
    $app = Join-Path $dest 'SAURES-CRM.exe'
    if (!(Test-Path $app) -or !(Test-Path $uninstaller)) { throw 'Installed application or uninstaller missing' }
    $evidence.installed = $true
    $p = Start-Process -FilePath $app -ArgumentList @('--self-test',('"'+$report+'"')) -Wait -PassThru
    if ($p.ExitCode -ne 0 -or !(Test-Path $report)) { throw 'Installed application self-test failed' }
    $r = Get-Content $report -Raw | ConvertFrom-Json
    if ($r.status -ne 'ok' -or !$r.frozen) { throw 'Unexpected installed self-test result' }
    $evidence.self_test = $true
} finally {
    if (Test-Path $uninstaller) {
        $p = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') -Wait -PassThru
        $evidence.uninstalled = ($p.ExitCode -eq 0 -and !(Test-Path (Join-Path $dest 'SAURES-CRM.exe')))
    }
    $out = Join-Path (Split-Path $installer -Parent) 'installed-candidate-evidence.json'
    $evidence | ConvertTo-Json | Set-Content -Encoding utf8 -Path $out
    # Remove only this invocation's temporary directory, never a user's installation.
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}
if (!$evidence.installed -or !$evidence.self_test -or !$evidence.uninstalled) { throw 'Installed candidate rehearsal did not pass' }
