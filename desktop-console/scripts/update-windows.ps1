param(
  [Parameter(Mandatory = $true)][string]$SourceRoot,
  [string]$InstallDir = '',
  [string]$DataDir = '',
  [string]$TargetDir = '',
  [Parameter(Mandatory = $true)][int]$ParentProcessId,
  [Parameter(Mandatory = $true)][string]$LockFile
)

$ErrorActionPreference = 'Stop'
$SourceRoot = (Resolve-Path -LiteralPath $SourceRoot).Path
if (-not $InstallDir) { $InstallDir = Join-Path $SourceRoot '.runtime\app' }
if (-not $DataDir) { $DataDir = Join-Path $env:APPDATA 'com.aura.x5.desktop' }
if (-not $TargetDir) { $TargetDir = Join-Path $SourceRoot '.runtime\build' }
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
$DataDir = [System.IO.Path]::GetFullPath($DataDir)
$TargetDir = [System.IO.Path]::GetFullPath($TargetDir)
$UpdateDir = Join-Path $DataDir 'update'
$StatePath = Join-Path $UpdateDir 'update-state.json'
$ExeName = 'aura-desktop-console.exe'
$ExpectedExe = Join-Path $InstallDir $ExeName
$StageRoot = Join-Path $InstallDir '.update-staging'
$StageDir = Join-Path $StageRoot ([guid]::NewGuid().ToString('N'))
$BackupDir = $null
$SwapStarted = $false
$OldExeMoved = $false
$OldEngineMoved = $false
$OldDllMoved = $false
$OldManifestMoved = $false
$NewExeInstalled = $false
$NewEngineInstalled = $false
$NewDllInstalled = $false
$NewManifestInstalled = $false
$NewAppProcessId = $null
$Success = $false
$TargetVersion = $null
$ReleaseExeHash = $null

function Set-UpdateState([string]$Status, [string]$Phase, [string]$Message, [string]$Version = $TargetVersion) {
  New-Item -ItemType Directory -Path $UpdateDir -Force | Out-Null
  $payload = [ordered]@{
    status = $Status
    phase = $Phase
    message = $Message
    targetVersion = $Version
    updatedAt = (Get-Date).ToUniversalTime().ToString('o')
  }
  $temporary = "$StatePath.tmp"
  [System.IO.File]::WriteAllText($temporary, ($payload | ConvertTo-Json -Depth 5), [System.Text.UTF8Encoding]::new($false))
  if (Test-Path -LiteralPath $StatePath) {
    try { [System.IO.File]::Replace($temporary, $StatePath, $null) }
    catch { Move-Item -LiteralPath $temporary -Destination $StatePath -Force }
  } else {
    [System.IO.File]::Move($temporary, $StatePath)
  }
}

function Get-SourceManifest {
  $directories = @(
    'src', 'src-tauri/src', 'src-tauri/capabilities', 'src-tauri/resources',
    'src-tauri/icons', 'radar-engine/radar_engine', 'radar-engine/config',
    'radar-engine/tests', 'radar-engine/web', 'scripts'
  )
  $rootFiles = @(
    'package.json', 'package-lock.json', 'index.html', 'tsconfig.json',
    'tsconfig.app.json', 'tsconfig.node.json', 'vite.config.ts',
    'src-tauri/Cargo.toml', 'src-tauri/Cargo.lock', 'src-tauri/tauri.conf.json',
    'src-tauri/build.rs', 'radar-engine/pyproject.toml', 'radar-engine/requirements.txt'
  )
  $excluded = @('.git', 'node_modules', 'target', 'dist', '__pycache__', '.pytest_cache', '.mypy_cache')
  $relativeFiles = [System.Collections.Generic.List[string]]::new()

  foreach ($relativeDirectory in $directories) {
    $directory = Join-Path $SourceRoot $relativeDirectory
    if (-not (Test-Path -LiteralPath $directory -PathType Container)) { continue }
    foreach ($item in Get-ChildItem -LiteralPath $directory -File -Recurse -Force) {
      if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
      $relative = $item.FullName.Substring($SourceRoot.Length).TrimStart('\', '/').Replace('\', '/')
      $segments = $relative.Split('/')
      if ($segments | Where-Object { $excluded -contains $_ }) { continue }
      $relativeFiles.Add($relative)
    }
  }

  foreach ($relative in $rootFiles) {
    $path = Join-Path $SourceRoot ($relative.Replace('/', '\'))
    if (Test-Path -LiteralPath $path -PathType Leaf) { $relativeFiles.Add($relative) }
  }

  $files = [ordered]@{}
  foreach ($relative in ($relativeFiles | Sort-Object -Unique)) {
    $path = Join-Path $SourceRoot ($relative.Replace('/', '\'))
    $files[$relative] = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
  }
  return $files
}

function Get-RadarListener {
  return @(Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique)
}

function Stop-OwnedRadar([int[]]$AllowedParentIds) {
  $listeners = @(Get-RadarListener)
  if ($listeners.Count -eq 0) { return }
  if ($listeners.Count -ne 1) { throw '雷达端口存在多个监听进程，拒绝停止未知进程。' }

  $health = Invoke-RestMethod 'http://127.0.0.1:8787/api/health' -TimeoutSec 5
  $radarPid = [int]$health.process_id
  $process = Get-CimInstance Win32_Process -Filter "ProcessId=$radarPid"
  $expectedDatabase = Join-Path $DataDir 'radar\radar_dev.sqlite3'
  if ($radarPid -ne [int]$listeners[0] -or
      $health.service_name -ne 'personal-timeline-opportunity-radar' -or
      $health.database -ine $expectedDatabase -or
      $process.ParentProcessId -notin $AllowedParentIds -or
      $process.CommandLine -notmatch ' -m radar_engine\.cli serve --host 127\.0\.0\.1 --port 8787') {
    throw '无法证明雷达服务属于本次更新的应用实例，拒绝停止。'
  }

  Stop-Process -Id $radarPid -ErrorAction Stop
  Wait-Process -Id $radarPid -Timeout 15 -ErrorAction SilentlyContinue
  for ($i = 0; $i -lt 20; $i++) {
    if (@(Get-RadarListener).Count -eq 0) { return }
    Start-Sleep -Milliseconds 250
  }
  throw '雷达服务端口仍被占用。'
}

function Stop-TimelineApp {
  $processes = @(Get-CimInstance Win32_Process -Filter "Name='$ExeName'")
  foreach ($process in $processes) {
    if ($process.ExecutablePath -ine $ExpectedExe) { throw "发现另一个同名应用实例：$($process.ExecutablePath)" }
    Stop-Process -Id $process.ProcessId -ErrorAction Stop
    Wait-Process -Id $process.ProcessId -Timeout 15 -ErrorAction SilentlyContinue
  }
  return @($processes | Select-Object -ExpandProperty ProcessId)
}

function Restore-PreviousVersion {
  $runningIds = @(Stop-TimelineApp)
  $allowedIds = @($ParentProcessId)
  if ($NewAppProcessId) { $allowedIds += [int]$NewAppProcessId }
  $allowedIds += $runningIds
  Stop-OwnedRadar -AllowedParentIds $allowedIds

  $destEngine = Join-Path $InstallDir 'radar-engine'
  $destDll = Join-Path $InstallDir 'libcrypto-3-x64.dll'
  $destManifest = Join-Path $InstallDir 'build-manifest.json'
  if ($NewExeInstalled -and (Test-Path -LiteralPath $ExpectedExe)) { Remove-Item -LiteralPath $ExpectedExe -Force }
  if ($NewEngineInstalled -and (Test-Path -LiteralPath $destEngine)) { Remove-Item -LiteralPath $destEngine -Recurse -Force }
  if ($NewDllInstalled -and (Test-Path -LiteralPath $destDll)) { Remove-Item -LiteralPath $destDll -Force }
  if ($NewManifestInstalled -and (Test-Path -LiteralPath $destManifest)) { Remove-Item -LiteralPath $destManifest -Force }

  if ($BackupDir) {
    if ($OldExeMoved -and (Test-Path -LiteralPath (Join-Path $BackupDir 'previous.exe'))) {
      Move-Item -LiteralPath (Join-Path $BackupDir 'previous.exe') -Destination $ExpectedExe
    }
    if ($OldEngineMoved -and (Test-Path -LiteralPath (Join-Path $BackupDir 'previous-engine'))) {
      Move-Item -LiteralPath (Join-Path $BackupDir 'previous-engine') -Destination $destEngine
    }
    if ($OldDllMoved -and (Test-Path -LiteralPath (Join-Path $BackupDir 'previous-libcrypto-3-x64.dll'))) {
      Move-Item -LiteralPath (Join-Path $BackupDir 'previous-libcrypto-3-x64.dll') -Destination $destDll
    }
    if ($OldManifestMoved -and (Test-Path -LiteralPath (Join-Path $BackupDir 'previous-build-manifest.json'))) {
      Move-Item -LiteralPath (Join-Path $BackupDir 'previous-build-manifest.json') -Destination $destManifest
    }
  }

  if (Test-Path -LiteralPath $ExpectedExe) {
    Start-Process -FilePath $ExpectedExe -WorkingDirectory $InstallDir | Out-Null
  }
}

try {
  if (-not (Test-Path -LiteralPath (Join-Path $SourceRoot 'package.json'))) { throw '项目源码目录无效。' }
  if (-not (Test-Path -LiteralPath $InstallDir -PathType Container)) { throw "应用安装目录不存在：$InstallDir" }
  if (-not (Test-Path -LiteralPath $DataDir -PathType Container)) { throw "用户数据目录不存在：$DataDir" }
  New-Item -ItemType Directory -Path $UpdateDir -Force | Out-Null
  New-Item -ItemType Directory -Path $StageRoot -Force | Out-Null
  [System.IO.File]::WriteAllText($LockFile, "$PID" + [Environment]::NewLine + "$ParentProcessId", [System.Text.UTF8Encoding]::new($false))
  Set-UpdateState 'running' 'building' '正在运行测试并增量构建桌面程序。'

  $tauriConfig = Get-Content (Join-Path $SourceRoot 'src-tauri\tauri.conf.json') -Raw | ConvertFrom-Json
  $package = Get-Content (Join-Path $SourceRoot 'package.json') -Raw | ConvertFrom-Json
  $cargoToml = Get-Content (Join-Path $SourceRoot 'src-tauri\Cargo.toml') -Raw
  $cargoVersion = [regex]::Match($cargoToml, '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
  $TargetVersion = [string]$tauriConfig.version
  if (-not $TargetVersion -or $TargetVersion -ne $package.version -or $TargetVersion -ne $cargoVersion) {
    throw 'package.json、Tauri 与 Cargo 的桌面版本号不一致。'
  }

  $manifestBefore = Get-SourceManifest
  $buildScript = Join-Path $SourceRoot 'scripts\build-windows.ps1'
  if (-not (Test-Path -LiteralPath $buildScript)) { throw 'Windows 构建脚本不存在。' }
  & $buildScript -TargetDir $TargetDir
  if ($LASTEXITCODE -ne 0) { throw "Windows 构建失败，退出码：$LASTEXITCODE" }

  Set-UpdateState 'running' 'validating' '构建完成，正在校验资源、版本与源码一致性。' $TargetVersion
  $manifestAfter = Get-SourceManifest
  if ((ConvertTo-Json -InputObject $manifestBefore -Compress -Depth 10) -ne
      (ConvertTo-Json -InputObject $manifestAfter -Compress -Depth 10)) {
    throw '构建期间源码发生变化；本次结果作废，请重新检查后更新。'
  }

  $release = Join-Path $TargetDir 'release'
  $releaseExe = Join-Path $release $ExeName
  $releaseDll = Join-Path $release 'libcrypto-3-x64.dll'
  $releaseEngine = Join-Path $release 'radar-engine'
  $releaseConfig = Join-Path $releaseEngine 'config\sources.json'
  $sourceConfig = Join-Path $SourceRoot 'radar-engine\config\sources.json'
  foreach ($required in @($releaseExe, $releaseConfig, (Join-Path $releaseEngine 'pyproject.toml'))) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "构建产物缺失：$required" }
  }
  $ReleaseExeHash = (Get-FileHash -LiteralPath $releaseExe).Hash
  if ((Get-FileHash -LiteralPath $releaseConfig).Hash -ne (Get-FileHash -LiteralPath $sourceConfig).Hash) {
    throw '打包的雷达来源配置与源码不一致。'
  }
  foreach ($file in Get-ChildItem (Join-Path $SourceRoot 'radar-engine\radar_engine') -Recurse -File -Filter '*.py') {
    $relative = $file.FullName.Substring((Join-Path $SourceRoot 'radar-engine').Length + 1)
    $packed = Join-Path $releaseEngine $relative
    if (-not (Test-Path -LiteralPath $packed) -or
        (Get-FileHash -LiteralPath $packed).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
      throw "打包的雷达代码与源码不一致：$relative"
    }
  }

  $radarToml = Get-Content (Join-Path $SourceRoot 'radar-engine\pyproject.toml') -Raw
  $radarVersion = [regex]::Match($radarToml, '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
  if (-not $radarVersion) { throw '无法读取雷达服务版本号。' }
  $manifest = [ordered]@{
    schemaVersion = 1
    appVersion = $TargetVersion
    radarServiceVersion = $radarVersion
    sourceRoot = $SourceRoot
    builtAt = (Get-Date).ToUniversalTime().ToString('o')
    files = $manifestAfter
  }
  $manifestPath = Join-Path $release 'build-manifest.json'
  [System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 12), [System.Text.UTF8Encoding]::new($false))

  Copy-Item -LiteralPath $releaseExe -Destination $StageDir -Force
  Copy-Item -LiteralPath $releaseEngine -Destination $StageDir -Recurse -Force
  Copy-Item -LiteralPath $manifestPath -Destination $StageDir -Force
  $stagedFiles = @($ExeName, 'build-manifest.json')
  if (Test-Path -LiteralPath $releaseDll) {
    Copy-Item -LiteralPath $releaseDll -Destination $StageDir -Force
    $stagedFiles += 'libcrypto-3-x64.dll'
  }
  foreach ($name in $stagedFiles) {
    if ((Get-FileHash -LiteralPath (Join-Path $StageDir $name)).Hash -ne
        (Get-FileHash -LiteralPath (Join-Path $release $name)).Hash) { throw "暂存文件校验失败：$name" }
  }
  if ((Get-FileHash -LiteralPath (Join-Path $StageDir 'radar-engine\config\sources.json')).Hash -ne
      (Get-FileHash -LiteralPath $sourceConfig).Hash) { throw '暂存雷达配置校验失败。' }

  Set-UpdateState 'running' 'ready_to_apply' '构建与校验通过，应用即将关闭并替换。' $TargetVersion
  $deadline = (Get-Date).AddSeconds(90)
  while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
    if ((Get-Date) -gt $deadline) { throw '等待应用安全退出超时；当前安装版本未被修改。' }
    Start-Sleep -Milliseconds 250
  }

  $otherApps = @(Get-CimInstance Win32_Process -Filter "Name='$ExeName'")
  foreach ($process in $otherApps) {
    if ($process.ExecutablePath -ine $ExpectedExe) { throw "发现同名但路径不同的应用：$($process.ExecutablePath)" }
    throw '应用仍在运行，拒绝覆盖正在使用的程序文件。'
  }
  Stop-OwnedRadar -AllowedParentIds @($ParentProcessId)

  $BackupRoot = Join-Path $InstallDir 'backup'
  New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
  $BackupDir = Join-Path $BackupRoot ('update-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6))
  New-Item -ItemType Directory -Path $BackupDir | Out-Null
  $destEngine = Join-Path $InstallDir 'radar-engine'
  $destDll = Join-Path $InstallDir 'libcrypto-3-x64.dll'
  $destManifest = Join-Path $InstallDir 'build-manifest.json'

  $SwapStarted = $true
  if (Test-Path -LiteralPath $ExpectedExe) {
    Move-Item -LiteralPath $ExpectedExe -Destination (Join-Path $BackupDir 'previous.exe')
    $OldExeMoved = $true
  }
  if (Test-Path -LiteralPath $destEngine) {
    Move-Item -LiteralPath $destEngine -Destination (Join-Path $BackupDir 'previous-engine')
    $OldEngineMoved = $true
  }
  if (Test-Path -LiteralPath $destDll) {
    Move-Item -LiteralPath $destDll -Destination (Join-Path $BackupDir 'previous-libcrypto-3-x64.dll')
    $OldDllMoved = $true
  }
  if (Test-Path -LiteralPath $destManifest) {
    Move-Item -LiteralPath $destManifest -Destination (Join-Path $BackupDir 'previous-build-manifest.json')
    $OldManifestMoved = $true
  }

  Move-Item -LiteralPath (Join-Path $StageDir $ExeName) -Destination $ExpectedExe
  $NewExeInstalled = $true
  Move-Item -LiteralPath (Join-Path $StageDir 'radar-engine') -Destination $destEngine
  $NewEngineInstalled = $true
  if ('libcrypto-3-x64.dll' -in $stagedFiles) {
    Move-Item -LiteralPath (Join-Path $StageDir 'libcrypto-3-x64.dll') -Destination $destDll
    $NewDllInstalled = $true
  }
  Move-Item -LiteralPath (Join-Path $StageDir 'build-manifest.json') -Destination $destManifest
  $NewManifestInstalled = $true
  if ((Get-FileHash -LiteralPath $ExpectedExe).Hash -ne $ReleaseExeHash) { throw '安装后的程序校验失败。' }

  Set-UpdateState 'running' 'applying' '新版本已替换，正在启动并验证雷达服务。' $TargetVersion
  $startedApp = Start-Process -FilePath $ExpectedExe -WorkingDirectory $InstallDir -PassThru
  $NewAppProcessId = $startedApp.Id
  $ready = $null
  for ($i = 0; $i -lt 60; $i++) {
    try {
      $candidate = Invoke-RestMethod 'http://127.0.0.1:8787/api/health' -TimeoutSec 2
      if ($candidate.ok) { $ready = $candidate; break }
    } catch {}
    Start-Sleep -Seconds 1
  }
  $expectedDatabase = Join-Path $DataDir 'radar\radar_dev.sqlite3'
  $expectedConfigHash = $manifestAfter['radar-engine/config/sources.json']
  if (-not $ready -or
      $ready.service_name -ne 'personal-timeline-opportunity-radar' -or
      $ready.service_version -ne $radarVersion -or
      $ready.config_fingerprint -ne $expectedConfigHash -or
      $ready.database -ine $expectedDatabase) {
    throw '新版本启动验证失败，正在恢复上一个可运行版本。'
  }

  $Success = $true
  Set-UpdateState 'success' 'complete' "更新成功，已安装桌面版本 $TargetVersion / 雷达版本 $radarVersion。" $TargetVersion
  Write-Output "UPDATE_SUCCESS app=$TargetVersion radar=$radarVersion backup=$BackupDir"
} catch {
  $failure = $_.Exception.Message
  if ($SwapStarted) {
    try { Restore-PreviousVersion }
    catch { $failure += "；自动回滚也遇到错误：$($_.Exception.Message)" }
  } elseif (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) -and
            (Test-Path -LiteralPath $ExpectedExe)) {
    try { Start-Process -FilePath $ExpectedExe -WorkingDirectory $InstallDir | Out-Null } catch {}
  }
  Set-UpdateState 'failed' 'failed' $failure $TargetVersion
  Write-Error "UPDATE_FAILED: $failure"
  exit 1
} finally {
  if (Test-Path -LiteralPath $StageDir) { Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue }
  if (Test-Path -LiteralPath $LockFile) { Remove-Item -LiteralPath $LockFile -Force -ErrorAction SilentlyContinue }
}
