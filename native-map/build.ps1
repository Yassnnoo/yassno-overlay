$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot 'main.rs'
$exe = Join-Path (Split-Path -Parent $PSScriptRoot) 'yassno-map-rust.exe'
& rustc --edition=2021 --target x86_64-pc-windows-msvc -C opt-level=z -C lto=fat -C codegen-units=1 -C panic=abort -C strip=symbols $src -o $exe
exit $LASTEXITCODE
