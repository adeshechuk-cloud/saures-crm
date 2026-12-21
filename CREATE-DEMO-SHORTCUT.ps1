# Creates a web-only shortcut beside this script; never writes Desktop automatically.
$ErrorActionPreference='Stop'
$launch=Join-Path $PSScriptRoot 'PILOT-WINDOWS.ps1'
if(-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'next\dist\web\index.html') -PathType Leaf)){throw 'Use the tested prepared local runtime, not the source-only candidate.'}
if(-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'next\dist\api\apps\api\src\main.js') -PathType Leaf)){throw 'Prepared API build required.'}
$link=Join-Path $PSScriptRoot 'SAURES CRM - DEMO.lnk'
if(Test-Path -LiteralPath $link){throw 'Shortcut exists; refusing overwrite.'}
$wsh=New-Object -ComObject WScript.Shell
$shortcut=$wsh.CreateShortcut($link)
$shortcut.TargetPath=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$shortcut.Arguments="-NoProfile -File `"$launch`" start"
$shortcut.WorkingDirectory=$PSScriptRoot
$shortcut.Description='SAURES CRM local synthetic DEMO browser-only launcher'
$shortcut.Save()
Write-Host 'Workspace shortcut created. Copy it to Desktop manually if desired; keep runtime directory in place.'
