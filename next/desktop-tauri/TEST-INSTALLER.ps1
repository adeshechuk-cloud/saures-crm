$ErrorActionPreference = 'Stop'
$setup = Join-Path $PSScriptRoot 'src-tauri\target\release\bundle\SAURES-CRM-Setup.exe'
$expected = (Get-Content -LiteralPath "$setup.sha256").Split(' ')[0]
if ((Get-FileHash -LiteralPath $setup).Hash -ine $expected) { throw 'Installer hash mismatch.' }
$install = Join-Path $env:RUNNER_TEMP 'SAURES CRM clean install'
$data = Join-Path $env:LOCALAPPDATA 'ru.saures.crm'
$desktop = Join-Path $install 'saures-crm.exe'
$uninstall = Join-Path $install 'uninstall.exe'
$base = 'http://127.0.0.1:8790'
$debug = 'http://127.0.0.1:58790/json/list'
$password = 'Synthetic-' + [Guid]::NewGuid().ToString('N')
$app = $null
if ((Test-Path -LiteralPath $data) -or (Test-Path -LiteralPath $install)) { throw 'Clean runner required.' }

function Wait-For([scriptblock]$Condition, [string]$Failure) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt 110) {
        try { if (& $Condition) { return } } catch { }
        Start-Sleep -Milliseconds 500
    }
    throw $Failure
}
function Install-Candidate {
    $result = Start-Process $setup -ArgumentList @('/S',"/D=$install") -PassThru -Wait
    if ($result.ExitCode -ne 0 -or !(Test-Path -LiteralPath $desktop)) { throw "Install failed ($($result.ExitCode))." }
}
function Start-Candidate([switch]$FirstRun) {
    $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=58790'
    try { $script:app = Start-Process $desktop -PassThru }
    finally { Remove-Item Env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS }
    if ($FirstRun) {
        $env:SAURES_TEST_PASSWORD = $password
        try {
            & python (Join-Path $PSScriptRoot 'enter-test-password.py') $script:app.Id
            if ($LASTEXITCODE -ne 0) {
                if ($script:app.HasExited) { throw "Tauri exited during setup ($($script:app.ExitCode))." }
                throw 'Installed first-run dialog did not complete.'
            }
        }
        finally { Remove-Item Env:SAURES_TEST_PASSWORD }
    }
    Wait-For { (Invoke-RestMethod "$base/api/pilot/ready" -TimeoutSec 2).ok -eq $true } 'NestJS or PostgreSQL readiness failed.'
    Wait-For { @(Invoke-RestMethod $debug -TimeoutSec 2).Where({ $_.url -eq "$base/" }).Count -gt 0 } 'Tauri WebView did not load the CRM.'
}
function Stop-Candidate {
    if ($script:app -and !$script:app.HasExited) { Stop-Process -Id $script:app.Id }
    $script:app = $null
    Wait-For { @(Get-NetTCPConnection -State Listen -ErrorAction Stop).Where({ $_.LocalPort -in 8790,55432 }).Count -eq 0 } 'API or PostgreSQL continued listening after exit.'
}
function Remove-Candidate {
    $result = Start-Process $uninstall -ArgumentList '/S' -PassThru -Wait
    if ($result.ExitCode -ne 0) { throw "Uninstall failed ($($result.ExitCode))." }
}
function Get-Authorization {
    $login = Invoke-RestMethod "$base/api/pilot/auth/login" -Method Post -ContentType 'application/json' -Body (@{login='admin';password=$password} | ConvertTo-Json -Compress)
    if ($login.user.role -ne 'admin' -or !$login.token) { throw 'Initial administrator login failed.' }
    @{Authorization="Bearer $($login.token)"}
}

try {
    Write-Output 'Installing package on a fresh Windows profile.'
    Install-Candidate
    Write-Output 'Opening the desktop and completing initial setup.'
    Start-Candidate -FirstRun
    Write-Output 'Checking initial administrator and storing a synthetic client.'
    $headers = Get-Authorization
    $record = Invoke-RestMethod "$base/api/pilot/clients" -Method Post -Headers $headers -ContentType 'application/json' -Body '{"name":"Synthetic Windows setup","kind":"Физлицо","city":"","status":"Активный"}'
    if (!$record.id) { throw 'Synthetic client was not created.' }
    Stop-Candidate
    Write-Output 'Uninstalling and reinstalling while preserving the database.'
    Remove-Candidate
    if (!(Test-Path -LiteralPath (Join-Path $data 'cluster\pgdata\PG_VERSION'))) { throw 'Uninstall removed the data cluster.' }
    Install-Candidate
    Start-Candidate
    $profile = Invoke-RestMethod "$base/api/pilot/clients/$($record.id)/360" -Headers (Get-Authorization)
    if ($profile.client.name -ne 'Synthetic Windows setup') { throw 'Synthetic client did not survive reinstallation.' }
    Stop-Candidate
    Remove-Candidate
    Write-Output 'Installed package passed provisioning, WebView navigation, login, persistence, and restart.'
}
finally {
    if ($app -and !$app.HasExited) { Stop-Process -Id $app.Id -ErrorAction SilentlyContinue }
    $diagnostics = Join-Path $env:RUNNER_TEMP 'saures-install-diagnostics'
    New-Item -ItemType Directory -Force -Path $diagnostics | Out-Null
    foreach ($name in 'launcher.log','startup.log','postgres.log','pg-control.log','pg-control-error.log','api-error.log') {
        $path = Join-Path $data $name
        if (Test-Path -LiteralPath $path) { Copy-Item -LiteralPath $path -Destination $diagnostics }
    }
}
