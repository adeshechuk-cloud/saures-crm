$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows x64 is required' }
Set-Location $PSScriptRoot
$next = (Resolve-Path '..').Path
$runtime = Join-Path $PSScriptRoot 'runtime'
if (Test-Path -LiteralPath $runtime) { Remove-Item -LiteralPath $runtime -Force -Recurse }
New-Item -ItemType Directory -Path $runtime | Out-Null
$work = Join-Path ([IO.Path]::GetTempPath()) ('saures-bundle-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null

function Invoke-Native([string]$Program,[string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed (code $LASTEXITCODE)" }
}
function Get-VerifiedArchive([string]$Url,[string]$Sha256,[string]$Path) {
    Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Path
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ine $Sha256) {
        throw 'Portable dependency SHA-256 mismatch.'
    }
}
try {
    $postgresZip = Join-Path $work 'postgres.zip'
    Get-VerifiedArchive 'https://get.enterprisedb.com/postgresql/postgresql-16.16-1-windows-x64-binaries.zip' '5c0d06f3d26a929ecb36dd931409f1e51a4181355794a259b90aae8bffc57a9f' $postgresZip
    $nodeZip = Join-Path $work 'node.zip'
    Get-VerifiedArchive 'https://nodejs.org/dist/v22.24.0/node-v22.24.0-win-x64.zip' '4263b6f719b291ceec663d4416100e745429f3981e76eb97d362409e635e3366' $nodeZip
    Invoke-Native python @((Join-Path $PSScriptRoot 'extract-runtimes.py'),$postgresZip,$nodeZip,$runtime)

    # Redistribute the official MSVC runtime app-locally. No elevation or machine-wide install.
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (!$vs) { throw 'Visual Studio MSVC toolchain is missing.' }
    $crt = Get-ChildItem (Join-Path $vs 'VC\Redist\MSVC') -Directory | Where-Object { $_.Name -match '^\d+\.\d+\.\d+(\.\d+)?$' } |
        Sort-Object { [Version]$_.Name } -Descending |
        ForEach-Object { Join-Path $_.FullName 'x64\Microsoft.VC143.CRT' } |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'vcruntime140.dll') } | Select-Object -First 1
    if (!$crt) { throw 'MSVC redistributable DLLs are missing.' }
    Copy-Item (Join-Path $crt '*.dll') (Join-Path $runtime 'postgres\bin')
    Copy-Item (Join-Path $crt '*.dll') (Join-Path $runtime 'node')

    Set-Location $next
    $env:DATABASE_URL = 'postgresql://saures_demo:build-only@127.0.0.1:55432/saures_demo?schema=saures_pilot'
    Invoke-Native npm.cmd @('ci','--no-fund','--no-audit')
    Invoke-Native npm.cmd @('run','build')
    $server = Join-Path $runtime 'server'
    New-Item -ItemType Directory -Path $server | Out-Null
    Copy-Item 'package.json','package-lock.json' -Destination $server
    Invoke-Native npm.cmd @('--prefix',$server,'ci','--omit=dev','--ignore-scripts','--no-fund','--no-audit')
    Copy-Item 'node_modules/.prisma' -Destination (Join-Path $server 'node_modules') -Recurse -Force
    Copy-Item 'dist' -Destination $server -Recurse -Force
    Copy-Item (Join-Path $PSScriptRoot 'run-local.ps1'),(Join-Path $PSScriptRoot 'provision.sql') -Destination $runtime
    Invoke-Native python @((Join-Path $PSScriptRoot 'prepare-sql.py'),(Join-Path $runtime 'sql'))

    if ($env:CI -eq 'true') {
        Write-Output 'Testing the staged PostgreSQL and NestJS package before bundling.'
        $windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0'
        $originalModules = $env:PSModulePath
        $env:PSModulePath = Join-Path $windowsPowerShell 'Modules'
        $env:SAURES_TEST_DATA = Join-Path $work 'synthetic-data'
        $env:SAURES_TEST_PROVISIONER = Join-Path $runtime 'run-local.ps1'
        try {
            Invoke-Native (Join-Path $windowsPowerShell 'powershell.exe') @('-NoProfile','-NonInteractive',
                '-ExecutionPolicy','RemoteSigned','-Command',
                '& $env:SAURES_TEST_PROVISIONER -UserData $env:SAURES_TEST_DATA -ProvisionOnly -AdministratorPassword (ConvertTo-SecureString (''Synthetic-'' + [Guid]::NewGuid().ToString(''N'')) -AsPlainText -Force)')
        }
        catch {
            foreach ($name in 'startup.log','postgres.log','pg-control-error.log') {
                $detail = Join-Path $env:SAURES_TEST_DATA $name
                if (Test-Path -LiteralPath $detail) { Get-Content -LiteralPath $detail -Tail 25 }
            }
            throw
        }
        finally {
            $env:PSModulePath = $originalModules
            Remove-Item Env:SAURES_TEST_DATA,Env:SAURES_TEST_PROVISIONER
        }
    }

    Set-Location $PSScriptRoot
    Invoke-Native npx.cmd @('--yes','--package','@tauri-apps/cli@2.13.0','--','tauri','build','--bundles','nsis,msi')
    $bundles = Join-Path $PSScriptRoot 'src-tauri\target\release\bundle'
    $nsis = @(Get-ChildItem (Join-Path $bundles 'nsis') -Filter '*setup.exe')
    $msi = @(Get-ChildItem (Join-Path $bundles 'msi') -Filter '*.msi')
    if ($nsis.Count -ne 1 -or $msi.Count -ne 1) { throw 'Exact NSIS and MSI build outputs are required.' }
    $setup = Join-Path $bundles 'SAURES-CRM-Setup.exe'
    Copy-Item -LiteralPath $nsis[0].FullName -Destination $setup -Force
    $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
    Set-Content -LiteralPath "$setup.sha256" -Value "$hash  SAURES-CRM-Setup.exe" -Encoding Ascii
}
finally { Remove-Item -LiteralPath $work -Recurse -Force }
