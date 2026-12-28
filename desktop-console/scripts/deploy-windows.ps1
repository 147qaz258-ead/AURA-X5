param(
  [string]$ReleaseDir = '',
  [string]$InstallDir = '',
  [string]$DataDir = '',
  [switch]$RecoverSplitDatabase,
  [switch]$NoLaunch
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $ReleaseDir) { $ReleaseDir = Join-Path $root '.runtime\build\release' }
if (-not $InstallDir) { $InstallDir = Join-Path $root '.runtime\app' }
if (-not $DataDir) { $DataDir = Join-Path $env:APPDATA 'com.aura.x5.desktop' }
$exe = 'aura-desktop-console.exe'
$release = (Resolve-Path -LiteralPath $ReleaseDir).Path
$null = New-Item -ItemType Directory -Path $InstallDir -Force
$install = (Resolve-Path -LiteralPath $InstallDir).Path
$expectedExe = Join-Path $install $exe
$engine = Join-Path $release 'radar-engine'
$sourceConfig = Join-Path $root 'radar-engine\config\sources.json'
$config = Join-Path $engine 'config\sources.json'
$releaseManifest = Join-Path $release 'build-manifest.json'
foreach ($file in @((Join-Path $release $exe), $releaseManifest, $config, (Join-Path $engine 'pyproject.toml'))) {
  if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing release resource: $file" }
}
$hash = (Get-FileHash -LiteralPath $config).Hash.ToLowerInvariant()
if ($hash -ne (Get-FileHash -LiteralPath $sourceConfig).Hash.ToLowerInvariant()) { throw 'Packaged source configuration is stale; rebuild first.' }
foreach ($file in Get-ChildItem (Join-Path $root 'radar-engine\radar_engine') -Recurse -File -Filter '*.py') {
  $relative = $file.FullName.Substring((Join-Path $root 'radar-engine').Length + 1)
  $packed = Join-Path $engine $relative
  if (-not (Test-Path -LiteralPath $packed) -or (Get-FileHash -LiteralPath $packed).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) { throw "Packaged radar source is stale: $relative" }
}
$version = [regex]::Match((Get-Content (Join-Path $engine 'pyproject.toml') -Raw), '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
if (-not $version) { throw 'Missing packaged radar version' }
$backup = Join-Path $install ('backup\deploy-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $backup | Out-Null
if (Test-Path -LiteralPath $expectedExe) { Copy-Item -LiteralPath $expectedExe -Destination $backup }
if (Test-Path -LiteralPath (Join-Path $install 'aura-native-host.exe')) { Copy-Item -LiteralPath (Join-Path $install 'aura-native-host.exe') -Destination $backup }
if (Test-Path (Join-Path $install 'browser-extension')) { Copy-Item -LiteralPath (Join-Path $install 'browser-extension') -Destination $backup -Recurse }
if (Test-Path (Join-Path $install 'radar-engine')) { Copy-Item -LiteralPath (Join-Path $install 'radar-engine') -Destination $backup -Recurse }
if (Test-Path (Join-Path $install 'libcrypto-3-x64.dll')) { Copy-Item -LiteralPath (Join-Path $install 'libcrypto-3-x64.dll') -Destination $backup }
if (Test-Path (Join-Path $install 'build-manifest.json')) { Copy-Item -LiteralPath (Join-Path $install 'build-manifest.json') -Destination $backup }
$apps = @(Get-CimInstance Win32_Process -Filter "Name='$exe'")
if (@($apps | Where-Object {$_.ExecutablePath -ne $expectedExe}).Count) { throw 'Another Timeline executable is running; refusing to stop it.' }
$listeners = @(Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
$radarPid = $null
if ($listeners.Count -gt 0) {
  if ($listeners.Count -ne 1) { throw 'Multiple radar listeners; refusing to stop unknown processes.' }
  $health = Invoke-RestMethod http://127.0.0.1:8787/api/health -TimeoutSec 5
  $radarPid = [int]$health.process_id
  $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$radarPid"
  $parentIds = @($apps | Select-Object -ExpandProperty ProcessId)
  $ownedByApp = $proc.ParentProcessId -in $parentIds
  $ownedStandalone = $apps.Count -eq 0 -and $proc.ExecutablePath -eq 'D:\app\anaconda\python.exe' -and $health.database -eq (Join-Path $DataDir 'radar\radar_dev.sqlite3')
  if ($radarPid -ne $listeners[0] -or $health.service_name -ne 'personal-timeline-opportunity-radar' -or $proc.CommandLine -notmatch ' -m radar_engine\.cli serve --host 127\.0\.0\.1 --port 8787' -or (-not $ownedByApp -and -not $ownedStandalone)) { throw 'Cannot prove radar belongs to the running Timeline data directory; no processes stopped.' }
}
$targetDb = Join-Path $DataDir 'radar\radar_dev.sqlite3'
$sourceDb = Join-Path $root 'radar-engine\data\radar_dev.sqlite3'
if ($RecoverSplitDatabase -and $health -and $health.database -ne $sourceDb) { throw 'The running radar is not using the expected project database.' }
if ($RecoverSplitDatabase -and (-not (Test-Path -LiteralPath $sourceDb) -or -not (Test-Path -LiteralPath $targetDb))) { throw 'Both recovery databases are required.' }
foreach ($app in $apps) { Stop-Process -Id $app.ProcessId -ErrorAction Stop; Wait-Process -Id $app.ProcessId -Timeout 15 -ErrorAction SilentlyContinue }
if ($radarPid -and (Get-Process -Id $radarPid -ErrorAction SilentlyContinue)) {
  $current = Get-CimInstance Win32_Process -Filter "ProcessId=$radarPid"
  if ($current.CreationDate -ne $proc.CreationDate -or $current.CommandLine -ne $proc.CommandLine) { throw 'Radar process identity changed.' }
  Stop-Process -Id $radarPid -ErrorAction Stop
  Wait-Process -Id $radarPid -Timeout 15 -ErrorAction SilentlyContinue
}
for ($i=0; $i -lt 20; $i++) {
  if (-not (Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue)) { break }
  Start-Sleep -Milliseconds 500
}
if (Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue) { throw 'Radar port still occupied.' }
# Preserve the encrypted calendar and radar databases after both writers stop.
$dataBackup = Join-Path $backup 'data'
New-Item -ItemType Directory -Path $dataBackup | Out-Null
foreach ($db in @((Join-Path $DataDir 'timeline.db'), $targetDb)) {
  foreach ($suffix in @('', '-wal', '-shm')) {
    $file = $db + $suffix
    if (Test-Path -LiteralPath $file -PathType Leaf) { Copy-Item -LiteralPath $file -Destination $dataBackup }
  }
}
if ($RecoverSplitDatabase) {
  $python = 'D:\app\anaconda\python.exe'
  & $python (Join-Path $PSScriptRoot 'merge-radar-database.py') $sourceDb $targetDb $backup
  if ($LASTEXITCODE -ne 0) { throw 'Database recovery failed; original databases remain untouched.' }
  foreach ($suffix in @('-wal','-shm')) {
    if (Test-Path -LiteralPath ($targetDb+$suffix)) { Move-Item -LiteralPath ($targetDb+$suffix) -Destination (Join-Path $backup ('user-original.sqlite3'+$suffix)) }
  }
  Move-Item -LiteralPath $targetDb -Destination (Join-Path $backup 'user-original.sqlite3')
  Copy-Item -LiteralPath (Join-Path $backup 'merged-radar.sqlite3') -Destination $targetDb
}
$destEngine = Join-Path $install 'radar-engine'
if (Test-Path -LiteralPath $destEngine) { Move-Item -LiteralPath $destEngine -Destination (Join-Path $backup 'previous-engine') }
Copy-Item -LiteralPath $engine -Destination $destEngine -Recurse
$releaseDll = Join-Path $release 'libcrypto-3-x64.dll'
if (Test-Path -LiteralPath $releaseDll) { Copy-Item -LiteralPath $releaseDll -Destination $install -Force }
Copy-Item -LiteralPath $releaseManifest -Destination (Join-Path $install 'build-manifest.json') -Force
Copy-Item -LiteralPath (Join-Path $release $exe) -Destination $expectedExe -Force
if ((Get-FileHash $expectedExe).Hash -ne (Get-FileHash (Join-Path $release $exe)).Hash) { throw 'Installed executable checksum mismatch.' }
if ((Get-FileHash (Join-Path $install 'build-manifest.json')).Hash -ne (Get-FileHash $releaseManifest).Hash) { throw 'Installed build manifest checksum mismatch.' }
$releaseHost = Join-Path $release 'aura-native-host.exe'
if (-not (Test-Path -LiteralPath $releaseHost -PathType Leaf)) {
  $releaseHost = Join-Path $root 'src-tauri\resources\aura-native-host.exe'
}
if (Test-Path -LiteralPath $releaseHost -PathType Leaf) {
  $installedHost = Join-Path $install 'aura-native-host.exe'
  Copy-Item -LiteralPath $releaseHost -Destination $installedHost -Force
  if ((Get-FileHash $installedHost).Hash -ne (Get-FileHash $releaseHost).Hash) { throw 'Installed native host checksum mismatch.' }
  $destExtension = Join-Path $install 'browser-extension'
  if (Test-Path -LiteralPath $destExtension) { Remove-Item -LiteralPath $destExtension -Recurse -Force }
  Copy-Item -LiteralPath (Join-Path $root 'browser-extension') -Destination $destExtension -Recurse -Force
  & (Join-Path $PSScriptRoot 'install-browser-extension.ps1') -NativeHostPath $installedHost -NoOpenBrowser
}
if (-not $NoLaunch) {
  # Launch via the interactive Windows shell, outside the deployment job's process tree.
  Start-Process explorer.exe -ArgumentList ('"' + $expectedExe + '"')
  $ready = $null
  $lastHealth = $null
  for ($i=0; $i -lt 180; $i++) {
    try {
      $lastHealth = Invoke-RestMethod http://127.0.0.1:8787/api/health -TimeoutSec 2
      if ($lastHealth.ok -and $lastHealth.service_version -eq $version -and $lastHealth.config_fingerprint -eq $hash -and $lastHealth.database -eq $targetDb) {
        $ready = $lastHealth
        break
      }
    } catch {}
    Start-Sleep -Seconds 1
  }
  if (-not $ready) {
    $last = if ($lastHealth) { $lastHealth | ConvertTo-Json -Compress -Depth 4 } else { 'no health response' }
    throw "Radar validation failed; last health: $last; backup: $backup"
  }
  $ready | ConvertTo-Json -Depth 4
}
$shortcutName = "AURA $([char]0x684C)$([char]0x9762)$([char]0x63A7)$([char]0x5236)$([char]0x53F0).lnk"
$shortcutPath = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) $shortcutName
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
$shortcut.TargetPath = $expectedExe
$shortcut.WorkingDirectory = $install
$shortcut.Save()
Write-Output "Deployment verified; backup: $backup"
