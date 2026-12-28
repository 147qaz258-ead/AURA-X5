$ErrorActionPreference = 'Stop'
$AppRoot = Split-Path -Parent $PSScriptRoot

& (Join-Path $PSScriptRoot 'build-native-host.ps1')
if ($LASTEXITCODE -ne 0) { throw "Native host preparation failed: $LASTEXITCODE" }

Push-Location $AppRoot
try {
  & npm.cmd run build
  if ($LASTEXITCODE -ne 0) { throw "Frontend production build failed: $LASTEXITCODE" }
} finally {
  Pop-Location
}
