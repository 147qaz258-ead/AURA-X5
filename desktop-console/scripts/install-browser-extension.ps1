param(
  [string]$NativeHostPath = '',
  [switch]$NoOpenBrowser
)

$ErrorActionPreference = 'Stop'
$AppRoot = Split-Path -Parent $PSScriptRoot
$ExtensionSource = Join-Path $AppRoot 'browser-extension'
$InstallRoot = Join-Path $env:LOCALAPPDATA 'AURA'
$ExtensionTarget = Join-Path $InstallRoot 'browser-extension'
$NativeHostTarget = Join-Path $InstallRoot 'bin\aura-native-host.exe'
$ManifestDirectory = Join-Path $InstallRoot 'native-host'
$ManifestPath = Join-Path $ManifestDirectory 'com.aura.desktop.json'
$ExtensionId = 'npgjncgcifmaejpbelabchcmbafamdgo'

if (-not (Test-Path -LiteralPath $ExtensionSource -PathType Container)) {
  throw "Browser extension source directory not found: $ExtensionSource"
}

if (-not $NativeHostPath) {
  $candidates = @(
    (Join-Path $AppRoot '.runtime\build\release\aura-native-host.exe'),
    (Join-Path $AppRoot 'src-tauri\target\release\aura-native-host.exe'),
    (Join-Path $AppRoot '.runtime\build\debug\aura-native-host.exe'),
    (Join-Path $AppRoot 'src-tauri\target\debug\aura-native-host.exe'),
    (Join-Path $AppRoot 'src-tauri\resources\aura-native-host.exe')
  )
  $NativeHostPath = $candidates | Where-Object {
    (Test-Path -LiteralPath $_ -PathType Leaf) -and (Get-Item -LiteralPath $_).Length -ge 100000
  } | Sort-Object { (Get-Item -LiteralPath $_).LastWriteTimeUtc } -Descending | Select-Object -First 1
}

if (-not $NativeHostPath -or -not (Test-Path -LiteralPath $NativeHostPath -PathType Leaf) -or (Get-Item -LiteralPath $NativeHostPath).Length -lt 100000) {
  throw 'aura-native-host.exe not found or invalid. Build the AURA desktop release first or pass -NativeHostPath.'
}

New-Item -ItemType Directory -Force -Path $InstallRoot, (Split-Path -Parent $NativeHostTarget), $ManifestDirectory | Out-Null
if (Test-Path -LiteralPath $ExtensionTarget) {
  Remove-Item -LiteralPath $ExtensionTarget -Recurse -Force
}
Copy-Item -LiteralPath $ExtensionSource -Destination $ExtensionTarget -Recurse -Force
$sourceHostHash = (Get-FileHash -LiteralPath $NativeHostPath -Algorithm SHA256).Hash
$targetHostHash = if (Test-Path -LiteralPath $NativeHostTarget -PathType Leaf) {
  (Get-FileHash -LiteralPath $NativeHostTarget -Algorithm SHA256).Hash
} else { '' }
if ($sourceHostHash -ne $targetHostHash) {
  try {
    Copy-Item -LiteralPath $NativeHostPath -Destination $NativeHostTarget -Force
  } catch {
    throw "Failed to update $NativeHostTarget (it may be locked by a running browser native-messaging process). Close active archive jobs or restart Chrome/Edge and retry. Details: $($_.Exception.Message)"
  }
  if ((Get-FileHash -LiteralPath $NativeHostTarget -Algorithm SHA256).Hash -ne $sourceHostHash) {
    throw "Installed native host checksum mismatch: $NativeHostTarget"
  }
}

$manifest = [ordered]@{
  name = 'com.aura.desktop'
  description = 'AURA Desktop Console local conversation archive bridge'
  path = $NativeHostTarget
  type = 'stdio'
  allowed_origins = @("chrome-extension://$ExtensionId/")
}
[System.IO.File]::WriteAllText($ManifestPath, ($manifest | ConvertTo-Json -Depth 5), [System.Text.UTF8Encoding]::new($false))

$registryPaths = @(
  'HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.aura.desktop',
  'HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\com.aura.desktop'
)
foreach ($registryPath in $registryPaths) {
  New-Item -Path $registryPath -Force | Out-Null
  Set-Item -Path $registryPath -Value $ManifestPath
}

Write-Host ''
Write-Host 'AURA Native Messaging Host registered for Chrome and Edge.'
Write-Host "Extension directory: $ExtensionTarget"
Write-Host "Native host: $NativeHostTarget"
Write-Host "Extension ID: $ExtensionId"
Write-Host ''
Write-Host 'Next: enable Developer mode in chrome://extensions or edge://extensions,'
Write-Host 'then choose Load unpacked and select the extension directory above.'

if (-not $NoOpenBrowser) {
  try { Start-Process 'chrome.exe' 'chrome://extensions' } catch {}
  try { Start-Process 'msedge.exe' 'edge://extensions' } catch {}
}
