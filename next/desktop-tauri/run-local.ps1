[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$UserData,
    [int]$OwnerPid,
    [switch]$ProvisionOnly,
    [Security.SecureString]$AdministratorPassword
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows x64 is required' }
if (!$ProvisionOnly -and ($OwnerPid -le 0 -or $AdministratorPassword)) { throw 'Invalid desktop invocation' }
if (!$ProvisionOnly) { $owner = Get-Process -Id $OwnerPid -ErrorAction Stop }
$runtime = $PSScriptRoot
$pg = Join-Path $runtime 'postgres\bin'
$node = Join-Path $runtime 'node\node.exe'
$server = Join-Path $runtime 'server'
$sql = Join-Path $runtime 'sql'
$dataRoot = [IO.Path]::GetFullPath($UserData)
New-Item -ItemType Directory -Force -Path $dataRoot | Out-Null
$cluster = Join-Path $dataRoot 'cluster'
$log = Join-Path $dataRoot 'startup.log'
$pgLog = Join-Path $dataRoot 'postgres.log'
$dbPath = $null
$api = $null
$lock = $null
$stage = $null
$exitCode = 1

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments *>> $log
    if ($LASTEXITCODE -ne 0) { throw "$([IO.Path]::GetFileName($Program)) failed (code $LASTEXITCODE)." }
}
function Assert-FreePort([int]$Port) {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$Port)
    try { $listener.Start() }
    catch { throw "Local port $Port is already in use." }
    finally { $listener.Stop() }
}
function Get-PlainPassword([Security.SecureString]$Password) {
    $memory = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Password)
    try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($memory) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($memory) }
}
function New-DatabasePassword {
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $bytes = New-Object byte[] 32
        $rng.GetBytes($bytes)
        ConvertTo-SecureString ([Convert]::ToBase64String($bytes)) -AsPlainText -Force
    }
    finally { $rng.Dispose() }
}
function Read-AdminPassword {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $form = New-Object Windows.Forms.Form
    $form.Text = 'Настройка SAURES CRM'
    $form.StartPosition = 'CenterScreen'
    $form.ClientSize = [Drawing.Size]::new(490,225)
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $label = New-Object Windows.Forms.Label
    $label.SetBounds(18,18,454,48)
    $label.Text = 'Локальная демонстрационная база. Задайте пароль администратора admin (12–128 символов).'
    $first = New-Object Windows.Forms.TextBox
    $first.SetBounds(18,72,454,25)
    $first.UseSystemPasswordChar = $true
    $first.MaxLength = 128
    $confirmation = New-Object Windows.Forms.Label
    $confirmation.Text = 'Повторите пароль'
    $confirmation.SetBounds(18,110,454,20)
    $second = New-Object Windows.Forms.TextBox
    $second.SetBounds(18,134,454,25)
    $second.UseSystemPasswordChar = $true
    $second.MaxLength = 128
    $ok = New-Object Windows.Forms.Button
    $ok.Text = 'Создать'
    $ok.SetBounds(265,174,95,30)
    $cancel = New-Object Windows.Forms.Button
    $cancel.Text = 'Отмена'
    $cancel.SetBounds(375,174,95,30)
    $cancel.DialogResult = [Windows.Forms.DialogResult]::Cancel
    $ok.Add_Click({
        if ($first.Text.Length -lt 12 -or $first.Text -cne $second.Text) {
            [Windows.Forms.MessageBox]::Show('Введите два одинаковых пароля длиной от 12 символов.') | Out-Null
            return
        }
        $form.DialogResult = [Windows.Forms.DialogResult]::OK
    })
    $form.Controls.AddRange(@($label,$first,$confirmation,$second,$ok,$cancel))
    $form.AcceptButton = $ok
    $form.CancelButton = $cancel
    $timer = New-Object Windows.Forms.Timer
    $timer.Interval = 500
    $timer.Add_Tick({ if ($owner.HasExited) { $form.Close() } })
    if ($owner) { $timer.Start() }
    try {
        if ($form.ShowDialog() -ne [Windows.Forms.DialogResult]::OK) { throw 'Initial setup cancelled.' }
        ConvertTo-SecureString $first.Text -AsPlainText -Force
    }
    finally { $timer.Dispose(); $first.Clear(); $second.Clear(); $form.Dispose() }
}
function Start-Database([string]$Path) {
    $script:dbPath = $Path
    # pg_ctl starts a Windows command process which can inherit its I/O handles.
    # Wait for the control process by PID without waiting on the server's I/O.
    $start = @{
        FilePath = (Join-Path $pg 'pg_ctl.exe')
        ArgumentList = @('-D',('"' + $Path + '"'),'-l',('"' + $pgLog + '"'),'-w','-t','45',
            '-o','"-h 127.0.0.1 -p 55432"','start')
        PassThru = $true
        WindowStyle = 'Hidden'
        RedirectStandardOutput = (Join-Path $dataRoot 'pg-control.log')
        RedirectStandardError = (Join-Path $dataRoot 'pg-control-error.log')
    }
    $control = Start-Process @start
    try {
        if (!$control.WaitForExit(55000)) {
            Stop-Process -Id $control.Id -ErrorAction SilentlyContinue
            throw 'PostgreSQL start command timed out.'
        }
        $code = $control.ExitCode
        if ($null -ne $code -and $code -ne 0) { throw "PostgreSQL start failed (code $code)." }
        # Windows PowerShell may lose the exit status of an already-ended child.
        # Verify the running instance for this specific data directory in every case.
        Invoke-Checked (Join-Path $pg 'pg_ctl.exe') @('-D',$Path,'status')
    }
    finally { $control.Dispose() }
}
function Stop-Database {
    if ($script:dbPath) {
        Invoke-Checked (Join-Path $pg 'pg_ctl.exe') @('-D',$script:dbPath,'-w','-t','30','-m','fast','stop')
        $script:dbPath = $null
    }
}
function Invoke-Psql([string[]]$Arguments) {
    Invoke-Checked (Join-Path $pg 'psql.exe') ($connection + $Arguments)
}
function Set-DatabaseEnvironment([Security.SecureString]$Password) {
    $env:PGPASSWORD = Get-PlainPassword $Password
    $env:DATABASE_URL = 'postgresql://saures_demo:' + [Uri]::EscapeDataString($env:PGPASSWORD) + '@127.0.0.1:55432/saures_demo?schema=saures_pilot'
}
$connection = @('-X','--no-password','-h','127.0.0.1','-p','55432','-U','saures_demo','-d','saures_demo','-v','ON_ERROR_STOP=1')

try {
    $lock = [IO.File]::Open((Join-Path $dataRoot 'desktop.lock'),'OpenOrCreate','ReadWrite','None')
    Set-Content -LiteralPath $log -Value 'SAURES CRM local startup'
    Assert-FreePort 55432
    Assert-FreePort 8790
    Set-Location $server
    $env:SAURES_PILOT_DEMO = '1'
    $env:SAURES_PILOT_WEB = '1'
    $env:SAURES_OLLAMA_ENABLED = '0'
    Get-ChildItem Env: | Where-Object { $_.Name -like 'PG*' } | ForEach-Object {
        Remove-Item -LiteralPath ('Env:' + $_.Name)
    }
    Remove-Item Env:PILOT_USER_PASSWORD,Env:NODE_OPTIONS,Env:NODE_PATH -ErrorAction SilentlyContinue
    $env:PGCLIENTENCODING = 'UTF8'

    if (!(Test-Path -LiteralPath $cluster)) {
        if (!$AdministratorPassword) { $AdministratorPassword = Read-AdminPassword }
        $databasePassword = New-DatabasePassword
        $clusterPassword = New-DatabasePassword
        $stage = Join-Path $dataRoot ('initialize-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $stage | Out-Null
        $stageDb = Join-Path $stage 'pgdata'
        $passwordFile = Join-Path $stage 'init-password'
        Set-Content -LiteralPath $passwordFile -Value (Get-PlainPassword $clusterPassword) -Encoding Ascii
        try {
            Invoke-Checked (Join-Path $pg 'initdb.exe') @('-D',$stageDb,'--username=saures_cluster',
                '--auth=scram-sha-256','--encoding=UTF8','--locale=C','--locale-provider=icu',
                '--icu-locale=und',("--pwfile="+$passwordFile))
        }
        finally { Remove-Item -LiteralPath $passwordFile -Force }
        ConvertFrom-SecureString $databasePassword | Set-Content -LiteralPath (Join-Path $stage 'database.dpapi') -Encoding Ascii
        Start-Database $stageDb
        $env:PGPASSWORD = Get-PlainPassword $clusterPassword
        $env:SAURES_PRIVATE_DATABASE_PASSWORD = Get-PlainPassword $databasePassword
        try {
            Invoke-Checked (Join-Path $pg 'psql.exe') @('-X','--no-password','-h','127.0.0.1','-p','55432',
                '-U','saures_cluster','-d','postgres','-v','ON_ERROR_STOP=1','-f',(Join-Path $runtime 'provision.sql'))
        }
        finally { Remove-Item Env:SAURES_PRIVATE_DATABASE_PASSWORD -ErrorAction SilentlyContinue }
        Set-DatabaseEnvironment $databasePassword
        Invoke-Psql @('--single-transaction','-f',(Join-Path $sql 'initial.sql'))
        $env:PILOT_USER_PASSWORD = Get-PlainPassword $AdministratorPassword
        try { Invoke-Checked $node @('dist/api/apps/api/src/bootstrap.js','1','admin') }
        finally { Remove-Item Env:PILOT_USER_PASSWORD -ErrorAction SilentlyContinue }
        Stop-Database
        Move-Item -LiteralPath $stage -Destination $cluster
        $stage = $null
    }

    $databasePassword = Get-Content -LiteralPath (Join-Path $cluster 'database.dpapi') | ConvertTo-SecureString
    Set-DatabaseEnvironment $databasePassword
    Start-Database (Join-Path $cluster 'pgdata')
    $rawVersion = & (Join-Path $pg 'psql.exe') @connection -At -c 'SELECT revision FROM saures_desktop.version WHERE id=1' 2>> $log
    if ($LASTEXITCODE -ne 0 -or "$rawVersion" -notmatch '^\d+$') { throw 'Invalid local database schema version.' }
    $installed = [int]$rawVersion
    $target = [int](Get-Content -LiteralPath (Join-Path $sql 'version.txt'))
    if ($installed -gt $target) { throw 'This installation is older than the local database.' }
    if ($installed -lt $target) {
        $archive = Join-Path $dataRoot ('before-update-' + $installed + '-' + [Guid]::NewGuid().ToString('N') + '.dump')
        Invoke-Checked (Join-Path $pg 'pg_dump.exe') @('--no-password','-h','127.0.0.1','-p','55432',
            '-U','saures_demo','-d','saures_demo','--format=custom',
            '--exclude-table-data=saures_pilot.pilot_sessions',
            '--exclude-table-data=saures_pilot.pilot_partner_sessions',
            '--exclude-table-data=saures_pilot.pilot_customer_sessions','-f',$archive)
        for ($version = $installed + 1; $version -le $target; $version++) {
            $files = @(Get-ChildItem (Join-Path $sql 'updates') -Filter ('{0:000}_*.sql' -f $version))
            if ($files.Count -ne 1) { throw 'A required upgrade script is missing.' }
            Invoke-Psql @('--single-transaction','-f',$files[0].FullName)
        }
    }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    if (!$ProvisionOnly) {
        $options = @{
            FilePath = $node
            ArgumentList = 'dist/api/apps/api/src/main.js'
            WorkingDirectory = $server
            WindowStyle = 'Hidden'
            PassThru = $true
            RedirectStandardOutput = (Join-Path $dataRoot 'api.log')
            RedirectStandardError = (Join-Path $dataRoot 'api-error.log')
        }
        $api = Start-Process @options
        $ready = $false
        for ($attempt=0; $attempt -lt 90 -and !$api.HasExited -and !$owner.HasExited; $attempt++) {
            try {
                $listener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8790 -State Listen -ErrorAction Stop
                if ($listener.OwningProcess -eq $api.Id) {
                    $probe = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8790/api/pilot/ready' -TimeoutSec 2
                    if ($probe.StatusCode -eq 200) { $ready = $true; break }
                }
            }
            catch { }
            Start-Sleep -Milliseconds 500
        }
        if (!$ready) { throw 'Local API readiness failed.' }
        [Console]::WriteLine('READY')
        while (!$owner.HasExited -and !$api.HasExited) { Start-Sleep -Milliseconds 500 }
        if (!$owner.HasExited) { throw 'Local API stopped unexpectedly.' }
    }
    $exitCode = 0
}
catch {
    if ($lock) { Add-Content -LiteralPath $log -Value $_.Exception.Message }
    [Console]::WriteLine('ERROR')
}
finally {
    if ($api -and !$api.HasExited) { Stop-Process -Id $api.Id -ErrorAction SilentlyContinue; $null = $api.WaitForExit(5000) }
    try { Stop-Database } catch { Add-Content -LiteralPath $log -Value $_.Exception.Message }
    if ($stage -and !$dbPath -and (Test-Path -LiteralPath $stage)) { Remove-Item -LiteralPath $stage -Recurse -Force }
    if ($lock) { $lock.Dispose() }
}
exit $exitCode
