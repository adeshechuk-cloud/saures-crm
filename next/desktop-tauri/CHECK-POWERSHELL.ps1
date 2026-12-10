$ErrorActionPreference = 'Stop'
foreach ($name in 'run-local.ps1','BUILD-TAURI-WINDOWS.ps1','TEST-INSTALLER.ps1') {
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $name), [ref]$tokens, [ref]$errors) | Out-Null
    if ($errors.Count) {
        $errors | ForEach-Object { Write-Output "$name $($_.Extent.StartLineNumber) $($_.Message)" }
        throw 'PowerShell syntax check failed.'
    }
}
