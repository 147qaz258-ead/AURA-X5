$ErrorActionPreference = "Stop"
$python = if ($env:RADAR_PYTHON) { $env:RADAR_PYTHON } else { "D:\app\anaconda\python.exe" }
if (-not (Test-Path $python)) { throw "Python not found: $python. Set RADAR_PYTHON to a working Python 3.11+ interpreter." }
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
  & $python -m radar_engine.cli serve --host 127.0.0.1 --port 8786
} finally {
  Pop-Location
}
