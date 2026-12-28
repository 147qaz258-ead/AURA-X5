param(
  [string]$PerlRoot = '',
  [string]$TargetDir = '',
  [switch]$Deploy,
  [switch]$EnvironmentOnly,
  [switch]$NoBundle
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$buildSettingsPath = Join-Path $RepoRoot '.runtime\build-settings.json'
$configuredOpenSsl = ''
if (Test-Path -LiteralPath $buildSettingsPath) {
  $buildSettings = Get-Content -LiteralPath $buildSettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
  if (-not $PerlRoot -and $buildSettings.perlRoot) { $PerlRoot = $buildSettings.perlRoot }
  if ($buildSettings.opensslDir) {
    $configuredOpenSsl = if ([System.IO.Path]::IsPathRooted($buildSettings.opensslDir)) {
      $buildSettings.opensslDir
    } else {
      Join-Path $RepoRoot $buildSettings.opensslDir
    }
  }
}
if (-not $env:OPENSSL_DIR -and -not $configuredOpenSsl) {
  $localSsl = Get-ChildItem -LiteralPath (Join-Path $RepoRoot '.runtime\toolchain') -Directory -Filter 'openssl-*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
  if ($localSsl) { $configuredOpenSsl = $localSsl.FullName }
}
if (-not $env:OPENSSL_DIR -and $configuredOpenSsl -and (Test-Path -LiteralPath $configuredOpenSsl)) {
  $openSslHeader = Join-Path $configuredOpenSsl 'include\openssl\opensslv.h'
  $lockfile = Get-Content -LiteralPath (Join-Path $RepoRoot 'src-tauri\Cargo.lock') -Raw
  $expectedSsl = [regex]::Match($lockfile, 'name = "openssl-src"\s+version = "[^"]+\+([^"]+)"').Groups[1].Value
  $actualSsl = [regex]::Match((Get-Content -LiteralPath $openSslHeader -Raw), 'OPENSSL_VERSION_STR\s+"([^"]+)"').Groups[1].Value
  if (-not $expectedSsl -or $expectedSsl -ne $actualSsl) { throw 'Configured OpenSSL version differs from Cargo.lock.' }
  $effectiveOpenSsl = $configuredOpenSsl
  # openssl-sys parses MSVC preprocessor #line paths as strict UTF-8; non-ASCII paths fail under GBK OEM code pages.
  if ($effectiveOpenSsl -match '[^\x00-\x7F]' -and $env:LOCALAPPDATA) {
    $asciiMirror = Join-Path $env:LOCALAPPDATA ("aura-toolchain\openssl-" + $actualSsl)
    if (-not (Test-Path -LiteralPath (Join-Path $asciiMirror 'include\openssl\opensslv.h'))) {
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $asciiMirror) | Out-Null
      Copy-Item -Recurse -Force $effectiveOpenSsl $asciiMirror
    }
    $effectiveOpenSsl = $asciiMirror
  }
  $env:OPENSSL_DIR = $effectiveOpenSsl
  $env:OPENSSL_NO_VENDOR = '1'
  $env:OPENSSL_STATIC = '1'
}
if (-not $PerlRoot) { $PerlRoot = $env:AURA_WINDOWS_PERL_ROOT }
if (-not $PerlRoot) { $PerlRoot = Join-Path $RepoRoot '.runtime\toolchain\StrawberryPerl' }
if (-not $TargetDir) { $TargetDir = Join-Path $RepoRoot '.runtime\build' }

# Discover Visual Studio / MSVC / Windows SDK portably before falling back to machine defaults.
$VsRoot = $env:AURA_VS_ROOT
if (-not $VsRoot) {
  $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
  if (Test-Path -LiteralPath $vswhere) {
    $detected = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath 2>$null
    if ($detected) { $VsRoot = $detected.Trim() }
  }
}
if (-not $VsRoot) { $VsRoot = 'D:\app\VS' }
$VcRoot = Join-Path $VsRoot 'VC'
$msvcDir = Join-Path $VcRoot 'Tools\MSVC'
$ToolsetVersion = $env:AURA_MSVC_VERSION
if (-not $ToolsetVersion -and (Test-Path -LiteralPath $msvcDir)) {
  $latestToolset = Get-ChildItem -LiteralPath $msvcDir -Directory | Sort-Object Name -Descending | Select-Object -First 1
  if ($latestToolset) { $ToolsetVersion = $latestToolset.Name }
}
if (-not $ToolsetVersion) { $ToolsetVersion = '14.44.35207' }
$ToolsetRoot = Join-Path $VcRoot "Tools\MSVC\$ToolsetVersion"
$ToolsetBin = Join-Path $ToolsetRoot 'bin\Hostx64\x64'

$SdkRoot = if ($env:AURA_WIN_SDK_ROOT) { $env:AURA_WIN_SDK_ROOT } else { 'C:\Program Files (x86)\Windows Kits\10' }
$SdkVersion = $env:AURA_WIN_SDK_VERSION
if (-not $SdkVersion -and (Test-Path -LiteralPath (Join-Path $SdkRoot 'Include'))) {
  $latestSdk = Get-ChildItem -LiteralPath (Join-Path $SdkRoot 'Include') -Directory | Where-Object { $_.Name -match '^10\.0\.' } | Sort-Object Name -Descending | Select-Object -First 1
  if ($latestSdk) { $SdkVersion = $latestSdk.Name }
}
if (-not $SdkVersion) { $SdkVersion = '10.0.26100.0' }
$SdkInclude = Join-Path $SdkRoot "Include\$SdkVersion"
$SdkLib = Join-Path $SdkRoot "Lib\$SdkVersion"
$SdkBin = Join-Path $SdkRoot "Bin\$SdkVersion\x64"
$Perl = Join-Path $PerlRoot 'perl\bin\perl.exe'

# This machine's Visual Studio directory contains Chinese characters. Build
# tools are launched as native Unicode processes; do not round-trip this path
# through cmd.exe/vcvars, whose command parser uses the active OEM code page.
$requiredPaths = @(
  (Join-Path $ToolsetBin 'cl.exe'),
  (Join-Path $ToolsetBin 'link.exe'),
  (Join-Path $ToolsetBin 'nmake.exe'),
  (Join-Path $ToolsetRoot 'include'),
  (Join-Path $ToolsetRoot 'lib\x64'),
  (Join-Path $SdkInclude 'ucrt\stddef.h'),
  (Join-Path $SdkInclude 'um\Windows.h'),
  (Join-Path $SdkLib 'um\x64\kernel32.lib'),
  (Join-Path $SdkLib 'ucrt\x64\ucrt.lib'),
  $SdkBin
)
if ($env:OPENSSL_NO_VENDOR -ne '1') {
  $requiredPaths += $Perl
}
foreach ($path in $requiredPaths) {
  if (-not (Test-Path -LiteralPath $path)) { throw "Required Windows build component missing: $path" }
}

# Fail before building if the desktop and Python service identities disagree.
$pyproject = Get-Content (Join-Path $RepoRoot 'radar-engine\pyproject.toml') -Raw
$versionPy = Get-Content (Join-Path $RepoRoot 'radar-engine\radar_engine\version.py') -Raw
$radarRs = Get-Content (Join-Path $RepoRoot 'src-tauri\src\radar.rs') -Raw
$version = [regex]::Match($pyproject, '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
$pyVersion = [regex]::Match($versionPy, '(?m)^SERVICE_VERSION\s*=\s*"([^"]+)"').Groups[1].Value
$desktopVersion = [regex]::Match($radarRs, 'EXPECTED_SERVICE_VERSION:\s*&str\s*=\s*"([^"]+)"').Groups[1].Value
$pyContract = [regex]::Match($versionPy, '(?m)^API_CONTRACT_VERSION\s*=\s*(\d+)').Groups[1].Value
$desktopContract = [regex]::Match($radarRs, 'EXPECTED_API_CONTRACT_VERSION:\s*u64\s*=\s*(\d+)').Groups[1].Value
if (-not $version -or $version -ne $pyVersion -or $version -ne $desktopVersion -or
    -not $pyContract -or $pyContract -ne $desktopContract) {
  throw 'Radar service version/API contract mismatch. Align the source versions before building.'
}

$extraPaths = @($ToolsetBin, $SdkBin)
if (Test-Path -LiteralPath $Perl) {
  $extraPaths += @(
    (Join-Path $PerlRoot 'perl\bin'),
    (Join-Path $PerlRoot 'perl\site\bin'),
    (Join-Path $PerlRoot 'c\bin')
  )
}
if (-not (Get-Command node -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath 'D:\node')) {
  $extraPaths += 'D:\node'
}
$env:PATH = ($extraPaths + @($env:PATH)) -join ';'
$env:INCLUDE = @(
  (Join-Path $ToolsetRoot 'include'),
  (Join-Path $ToolsetRoot 'ATLMFC\include'),
  (Join-Path $SdkInclude 'ucrt'),
  (Join-Path $SdkInclude 'shared'),
  (Join-Path $SdkInclude 'um'),
  (Join-Path $SdkInclude 'winrt'),
  (Join-Path $SdkInclude 'cppwinrt')
) -join ';'
$env:LIB = @(
  (Join-Path $ToolsetRoot 'lib\x64'),
  (Join-Path $ToolsetRoot 'ATLMFC\lib\x64'),
  (Join-Path $SdkLib 'ucrt\x64'),
  (Join-Path $SdkLib 'um\x64')
) -join ';'
$env:LIBPATH = @(
  (Join-Path $ToolsetRoot 'lib\x64'),
  (Join-Path $ToolsetRoot 'ATLMFC\lib\x64'),
  (Join-Path $SdkRoot "UnionMetadata\$SdkVersion"),
  (Join-Path $SdkRoot "References\$SdkVersion")
) -join ';'
$env:VCToolsInstallDir = "$ToolsetRoot\"
$env:VCToolsVersion = $ToolsetVersion
$env:VCINSTALLDIR = "$VcRoot\"
$env:VSINSTALLDIR = "$VsRoot\"
$env:WindowsSdkDir = "$SdkRoot\"
$env:WindowsSDKVersion = "$SdkVersion\"
$env:UniversalCRTSdkDir = "$SdkRoot\"
$env:UCRTVersion = $SdkVersion
$env:VSCMD_ARG_HOST_ARCH = 'x64'
$env:VSCMD_ARG_TGT_ARCH = 'x64'
$env:VisualStudioVersion = '17.0'
$env:CARGO_TARGET_DIR = $TargetDir
$env:CARGO_BUILD_JOBS = '1'

$requiredTools = @('cl.exe', 'link.exe', 'nmake.exe', 'cargo.exe', 'node.exe', 'npm.cmd')
if ($env:OPENSSL_NO_VENDOR -ne '1') {
  $env:PERL = $Perl
  & $Perl -e 'exit 0'
  if ($LASTEXITCODE -ne 0) { throw 'Strawberry Perl cannot execute.' }
  $requiredTools += 'perl.exe'
}
foreach ($tool in $requiredTools) {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "Build tool not found after environment setup: $tool" }
}

Write-Host "MSVC: $ToolsetVersion"
Write-Host "Windows SDK: $SdkVersion"
if ($env:OPENSSL_DIR) { Write-Host "OpenSSL: $env:OPENSSL_DIR" } else { Write-Host "Perl: $Perl" }
Write-Host "Cargo target: $env:CARGO_TARGET_DIR"
if ($EnvironmentOnly) { return }


Push-Location $RepoRoot
try {
  & npm.cmd test
  if ($LASTEXITCODE -ne 0) { throw "Frontend tests failed: $LASTEXITCODE" }
  $tauriArgs = @('build', '--features', 'custom-protocol')
  if ($NoBundle) { $tauriArgs += '--no-bundle' }
  & npm.cmd run tauri -- @tauriArgs
  if ($LASTEXITCODE -ne 0) { throw "Release build failed: $LASTEXITCODE" }

  $exe = Join-Path $TargetDir 'release\aura-desktop-console.exe'
  if (-not (Test-Path -LiteralPath $exe)) { throw "Release executable missing: $exe" }
  $directories = @('src', 'src-tauri/src', 'src-tauri/capabilities', 'src-tauri/resources', 'src-tauri/icons', 'radar-engine/radar_engine', 'radar-engine/config', 'radar-engine/tests', 'radar-engine/web', 'scripts', 'browser-extension')
  $rootFiles = @('package.json', 'package-lock.json', 'index.html', 'tsconfig.json', 'tsconfig.app.json', 'tsconfig.node.json', 'vite.config.ts', 'src-tauri/Cargo.toml', 'src-tauri/Cargo.lock', 'src-tauri/tauri.conf.json', 'src-tauri/build.rs', 'radar-engine/pyproject.toml', 'radar-engine/requirements.txt')
  $excluded = @('.git', 'node_modules', 'target', 'dist', '__pycache__', '.pytest_cache', '.mypy_cache')
  $relativeFiles = [System.Collections.Generic.List[string]]::new()
  foreach ($relativeDirectory in $directories) {
    $directory = Join-Path $RepoRoot $relativeDirectory
    if (-not (Test-Path -LiteralPath $directory -PathType Container)) { continue }
    foreach ($item in Get-ChildItem -LiteralPath $directory -File -Recurse -Force) {
      if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
      $relative = $item.FullName.Substring($RepoRoot.Length).TrimStart('\', '/').Replace('\', '/')
      if ($relative.Split('/') | Where-Object { $excluded -contains $_ }) { continue }
      $relativeFiles.Add($relative)
    }
  }
  foreach ($relative in $rootFiles) { if (Test-Path -LiteralPath (Join-Path $RepoRoot $relative) -PathType Leaf) { $relativeFiles.Add($relative) } }
  $files = [ordered]@{}
  foreach ($relative in ($relativeFiles | Sort-Object -Unique)) { $files[$relative] = (Get-FileHash -LiteralPath (Join-Path $RepoRoot $relative) -Algorithm SHA256).Hash.ToLowerInvariant() }
  $radarVersion = [regex]::Match((Get-Content (Join-Path $RepoRoot 'radar-engine\pyproject.toml') -Raw), '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
  $appVersion = [regex]::Match((Get-Content (Join-Path $RepoRoot 'src-tauri\tauri.conf.json') -Raw), '(?m)"version"\s*:\s*"([^"]+)"').Groups[1].Value
  if (-not $appVersion) { throw 'Missing desktop app version for build manifest.' }
  $manifest = [ordered]@{ schemaVersion = 1; appVersion = $appVersion; radarServiceVersion = $radarVersion; sourceRoot = $RepoRoot; builtAt = (Get-Date).ToUniversalTime().ToString('o'); files = $files }
  $manifestPath = Join-Path $TargetDir 'release\build-manifest.json'
  [System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 12), [System.Text.UTF8Encoding]::new($false))
  Write-Host "Release manifest: $manifestPath"
  Write-Host "Release executable: $exe"
  if ($Deploy) { & (Join-Path $PSScriptRoot 'deploy-windows.ps1') -ReleaseDir (Join-Path $TargetDir 'release') }} finally {
  Pop-Location
}
