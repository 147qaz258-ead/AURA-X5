import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const sourceRoot = path.resolve(scriptDir, "..");
const toolsetVersion = "14.44.35207";
const sdkVersion = "10.0.26100.0";
const vsRoot = "D:\\app\\VS";
const vcRoot = path.join(vsRoot, "VC");
const toolsetRoot = path.join(vcRoot, "Tools", "MSVC", toolsetVersion);
const toolsetBin = path.join(toolsetRoot, "bin", "Hostx64", "x64");
const sdkRoot = "C:\\Program Files (x86)\\Windows Kits\\10";
const sdkInclude = path.join(sdkRoot, "Include", sdkVersion);
const sdkLib = path.join(sdkRoot, "Lib", sdkVersion);
const sdkBin = path.join(sdkRoot, "Bin", sdkVersion, "x64");
const runtimeRoot = path.join(sourceRoot, ".runtime");
const perlRoot = process.env.PERSONAL_TIMELINE_PERL_ROOT ?? path.join(runtimeRoot, "toolchain", "StrawberryPerl");
const perl = path.join(perlRoot, "perl", "bin", "perl.exe");
const targetDir = process.env.PERSONAL_TIMELINE_TARGET_DIR ?? path.join(runtimeRoot, "build");

const requiredPaths = [
  path.join(toolsetBin, "cl.exe"),
  path.join(toolsetBin, "link.exe"),
  path.join(toolsetBin, "nmake.exe"),
  path.join(toolsetRoot, "include"),
  path.join(toolsetRoot, "lib", "x64"),
  path.join(sdkInclude, "ucrt", "stddef.h"),
  path.join(sdkInclude, "um", "Windows.h"),
  path.join(sdkLib, "um", "x64", "kernel32.lib"),
  path.join(sdkLib, "ucrt", "x64", "ucrt.lib"),
  sdkBin,
  perl,
  path.join(sourceRoot, "node_modules", "vitest", "vitest.mjs"),
  path.join(sourceRoot, "node_modules", "@tauri-apps", "cli", "tauri.js"),
];
for (const required of requiredPaths) {
  if (!fs.existsSync(required)) throw new Error("Missing Windows build dependency: " + required);
}

const read = (relative) => fs.readFileSync(path.join(sourceRoot, relative), "utf8");
const cargoVersion = read("src-tauri/Cargo.toml").match(/^\s*version\s*=\s*"([^"]+)"/m)?.[1];
const packageVersion = JSON.parse(read("package.json")).version;
const appVersion = JSON.parse(read("src-tauri/tauri.conf.json")).version;
const radarVersion = read("radar-engine/pyproject.toml").match(/^\s*version\s*=\s*"([^"]+)"/m)?.[1];
const serviceVersion = read("radar-engine/radar_engine/version.py").match(/^SERVICE_VERSION\s*=\s*"([^"]+)"/m)?.[1];
const desktopVersion = read("src-tauri/src/radar.rs").match(/EXPECTED_SERVICE_VERSION:\s*&str\s*=\s*"([^"]+)"/)?.[1];
const apiContract = read("radar-engine/radar_engine/version.py").match(/^API_CONTRACT_VERSION\s*=\s*(\d+)/m)?.[1];
const desktopContract = read("src-tauri/src/radar.rs").match(/EXPECTED_API_CONTRACT_VERSION:\s*u64\s*=\s*(\d+)/)?.[1];
if (!appVersion || appVersion !== packageVersion || appVersion !== cargoVersion) {
  throw new Error("package.json, Tauri and Cargo app versions must match before building.");
}
if (!radarVersion || radarVersion !== serviceVersion || radarVersion !== desktopVersion ||
    !apiContract || apiContract !== desktopContract) {
  throw new Error("Radar service version/API contract mismatch. Align source versions before building.");
}

const env = {
  ...process.env,
  CARGO_TARGET_DIR: targetDir,
  CARGO_BUILD_JOBS: "1",
  PERL: perl,
  VCToolsInstallDir: toolsetRoot + "\\",
  VCToolsVersion: toolsetVersion,
  VCINSTALLDIR: vcRoot + "\\",
  VSINSTALLDIR: vsRoot + "\\",
  WindowsSdkDir: sdkRoot + "\\",
  WindowsSDKVersion: sdkVersion + "\\",
  UniversalCRTSdkDir: sdkRoot + "\\",
  UCRTVersion: sdkVersion,
  VSCMD_ARG_HOST_ARCH: "x64",
  VSCMD_ARG_TGT_ARCH: "x64",
  VisualStudioVersion: "17.0",
};
env.PATH = [
  toolsetBin,
  sdkBin,
  path.join(perlRoot, "perl", "bin"),
  path.join(perlRoot, "perl", "site", "bin"),
  path.join(perlRoot, "c", "bin"),
  "D:\\node",
  "C:\\Users\\29913\\.cargo\\bin",
  process.env.PATH ?? "",
].join(";");
env.INCLUDE = [
  path.join(toolsetRoot, "include"),
  path.join(toolsetRoot, "ATLMFC", "include"),
  path.join(sdkInclude, "ucrt"),
  path.join(sdkInclude, "shared"),
  path.join(sdkInclude, "um"),
  path.join(sdkInclude, "winrt"),
  path.join(sdkInclude, "cppwinrt"),
].join(";");
env.LIB = [
  path.join(toolsetRoot, "lib", "x64"),
  path.join(toolsetRoot, "ATLMFC", "lib", "x64"),
  path.join(sdkLib, "ucrt", "x64"),
  path.join(sdkLib, "um", "x64"),
].join(";");
env.LIBPATH = [
  path.join(toolsetRoot, "lib", "x64"),
  path.join(toolsetRoot, "ATLMFC", "lib", "x64"),
  path.join(sdkRoot, "UnionMetadata", sdkVersion),
  path.join(sdkRoot, "References", sdkVersion),
].join(";");

function run(label, args) {
  process.stdout.write("\n=== " + label + " ===\n");
  const result = spawnSync(process.execPath, args, {
    cwd: sourceRoot,
    env,
    stdio: "inherit",
    windowsHide: true,
  });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(label + " failed with exit code " + (result.status ?? "unknown"));
  }
}

try {
  run("Frontend tests", [path.join(sourceRoot, "node_modules", "vitest", "vitest.mjs"), "run"]);
  run("Tauri Windows release build", [
    path.join(sourceRoot, "node_modules", "@tauri-apps", "cli", "tauri.js"),
    "build",
    "--features",
    "custom-protocol",
    "--no-bundle",
  ]);
  const executable = path.join(targetDir, "release", "personal-timeline-wallpaper.exe");
  if (!fs.existsSync(executable)) throw new Error("Release executable missing: " + executable);
  process.stdout.write("\nBUILD_SUCCESS " + executable + "\n");
} catch (error) {
  process.stderr.write("\nBUILD_FAILED " + (error instanceof Error ? error.stack ?? error.message : String(error)) + "\n");
  process.exitCode = 1;
}
