param(
    [string]$RdkHost = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PyCandidates = @(
    "D:\app\Anaconda\python.exe",
    "python"
)

$Py = $null
foreach ($c in $PyCandidates) {
    if ($c -eq "python" -or (Test-Path $c)) {
        $Py = $c
        break
    }
}

Write-Host "Starting AURA-X5 PC Live Agent using $Py..." -ForegroundColor Cyan
if ($RdkHost -ne "") {
    & $Py "$RepoRoot\host\pc_live_agent.py" --host $RdkHost
} else {
    & $Py "$RepoRoot\host\pc_live_agent.py"
}
