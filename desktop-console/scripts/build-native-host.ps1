$ErrorActionPreference = 'Stop'
$AppRoot = Split-Path -Parent $PSScriptRoot
$CargoRoot = Join-Path $AppRoot 'src-tauri'
$ResourceDirectory = Join-Path $CargoRoot 'resources'
$ResourceExecutable = Join-Path $ResourceDirectory 'aura-native-host.exe'

if ($env:CARGO_TARGET_DIR) {
  $TargetDirectory = $env:CARGO_TARGET_DIR
} else {
  $TargetDirectory = Join-Path $CargoRoot 'target'
}

New-Item -ItemType Directory -Force -Path $ResourceDirectory | Out-Null

Push-Location $CargoRoot
try {
  & cargo.exe build --release --features custom-protocol --bin aura-native-host
  if ($LASTEXITCODE -ne 0) { throw "AURA Native Messaging Host build failed: $LASTEXITCODE" }
} finally {
  Pop-Location
}

$BuiltExecutable = Join-Path $TargetDirectory 'release\aura-native-host.exe'
if (-not (Test-Path -LiteralPath $BuiltExecutable -PathType Leaf)) {
  throw "AURA Native Messaging Host executable missing: $BuiltExecutable"
}
if ((Get-Item -LiteralPath $BuiltExecutable).Length -lt 100000) {
  throw "AURA Native Messaging Host executable is unexpectedly small: $BuiltExecutable"
}

Copy-Item -LiteralPath $BuiltExecutable -Destination $ResourceExecutable -Force
Write-Host "AURA Native Messaging Host prepared: $ResourceExecutable"
