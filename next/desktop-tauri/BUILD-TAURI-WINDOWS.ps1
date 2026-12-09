$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows x64 is required' }
Set-Location $PSScriptRoot
if (!(Get-Command cargo -ErrorAction SilentlyContinue)) { throw 'Install Rust MSVC toolchain and Visual Studio C++ Build Tools' }
# User installs Tauri CLI 2 explicitly. This script never installs dependencies silently.
cargo tauri --version
if ($LASTEXITCODE -ne 0) { throw 'Install Tauri CLI 2: cargo install tauri-cli --version "^2" --locked' }
cargo tauri build --bundles nsis,msi
if ($LASTEXITCODE -ne 0) { throw 'Tauri build failed' }
$artifacts = @(Get-ChildItem 'src-tauri/target/release/bundle' -Recurse -File | Where-Object { $_.Extension -in @('.exe','.msi') })
if (!($artifacts | Where-Object Extension -eq '.exe') -or !($artifacts | Where-Object Extension -eq '.msi')) { throw 'Missing NSIS or MSI installer' }
$artifacts | ForEach-Object { Get-FileHash -Algorithm SHA256 $_.FullName }
