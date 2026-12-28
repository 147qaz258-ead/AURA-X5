use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        OnceLock,
        atomic::{AtomicBool, Ordering},
    },
    thread,
    time::Duration,
};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tauri::AppHandle;

const MANIFEST_FILE: &str = "build-manifest.json";

const SOURCE_DIRECTORIES: &[&str] = &[
    "src",
    "src-tauri/src",
    "src-tauri/capabilities",
    "src-tauri/resources",
    "src-tauri/icons",
    "radar-engine/radar_engine",
    "radar-engine/config",
    "radar-engine/tests",
    "radar-engine/web",
    "scripts",
];
const SOURCE_FILES: &[&str] = &[
    "package.json",
    "package-lock.json",
    "index.html",
    "tsconfig.json",
    "tsconfig.app.json",
    "tsconfig.node.json",
    "vite.config.ts",
    "src-tauri/Cargo.toml",
    "src-tauri/Cargo.lock",
    "src-tauri/tauri.conf.json",
    "src-tauri/build.rs",
    "radar-engine/pyproject.toml",
    "radar-engine/requirements.txt",
];
const EXCLUDED_DIRECTORIES: &[&str] = &[
    ".git",
    "node_modules",
    "target",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
];

static DATA_DIR: OnceLock<PathBuf> = OnceLock::new();
static UPDATE_STARTING: AtomicBool = AtomicBool::new(false);

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct BuildManifest {
    schema_version: u32,
    app_version: String,
    radar_service_version: String,
    source_root: String,
    built_at: String,
    files: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateState {
    pub status: String,
    pub phase: String,
    pub message: String,
    pub target_version: Option<String>,
    pub updated_at: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateStatus {
    pub current_version: String,
    pub installed_version: Option<String>,
    pub source_root: String,
    pub source_available: bool,
    pub manifest_available: bool,
    pub update_available: bool,
    pub changed_file_count: usize,
    pub changed_files: Vec<String>,
    pub update_state: Option<UpdateState>,
    pub message: String,
}

pub fn configure_runtime_paths(data_dir: PathBuf) {
    let _ = DATA_DIR.set(data_dir);
}

fn data_dir() -> PathBuf {
    DATA_DIR
        .get()
        .cloned()
        .or_else(|| std::env::var_os("PERSONAL_TIMELINE_DATA_DIR").map(PathBuf::from))
        .unwrap_or_else(|| PathBuf::from(".runtime/data"))
}

fn read_build_manifest(path: &Path) -> Option<BuildManifest> {
    serde_json::from_slice(&fs::read(path).ok()?).ok()
}

fn read_update_state(root: &Path) -> Option<UpdateState> {
    serde_json::from_slice(&fs::read(root.join("update").join("update-state.json")).ok()?).ok()
}

fn source_root(manifest: Option<&BuildManifest>) -> PathBuf {
    manifest
        .map(|value| PathBuf::from(&value.source_root))
        .or_else(|| std::env::var_os("PERSONAL_TIMELINE_SOURCE_DIR").map(PathBuf::from))
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(".."))
}

fn add_source_directory(
    root: &Path,
    relative_dir: &str,
    files: &mut BTreeMap<String, String>,
) -> Result<(), String> {
    let directory = root.join(relative_dir);
    if !directory.exists() {
        return Ok(());
    }
    let mut entries = fs::read_dir(&directory)
        .map_err(|error| format!("无法读取源码目录 {}：{error}", directory.display()))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(|error| format!("无法枚举源码目录 {}：{error}", directory.display()))?;
    entries.sort_by_key(|entry| entry.file_name());

    for entry in entries {
        let kind = entry.file_type().map_err(|error| error.to_string())?;
        if kind.is_symlink() {
            continue;
        }
        let path = entry.path();
        if kind.is_dir() {
            let name = entry.file_name();
            if name
                .to_str()
                .is_some_and(|value| EXCLUDED_DIRECTORIES.contains(&value))
            {
                continue;
            }
            let child = path
                .strip_prefix(root)
                .map_err(|error| error.to_string())?
                .to_string_lossy()
                .replace('\\', "/");
            add_source_directory(root, &child, files)?;
        } else if kind.is_file() {
            let relative = path
                .strip_prefix(root)
                .map_err(|error| error.to_string())?
                .to_string_lossy()
                .replace('\\', "/");
            let bytes = fs::read(&path)
                .map_err(|error| format!("无法读取源码文件 {}：{error}", path.display()))?;
            files.insert(relative, hex::encode(Sha256::digest(bytes)));
        }
    }
    Ok(())
}

fn collect_source_files(root: &Path) -> Result<BTreeMap<String, String>, String> {
    let mut files = BTreeMap::new();
    for directory in SOURCE_DIRECTORIES {
        add_source_directory(root, directory, &mut files)?;
    }
    for relative in SOURCE_FILES {
        let path = root.join(relative);
        if path.is_file() {
            let bytes = fs::read(&path)
                .map_err(|error| format!("无法读取源码文件 {}：{error}", path.display()))?;
            files.insert((*relative).to_string(), hex::encode(Sha256::digest(bytes)));
        }
    }
    Ok(files)
}

fn changed_files(
    current: &BTreeMap<String, String>,
    installed: Option<&BuildManifest>,
) -> Vec<String> {
    let Some(installed) = installed else {
        return current.keys().cloned().collect();
    };
    let mut changed = BTreeSet::new();
    for (path, hash) in current {
        if installed.files.get(path) != Some(hash) {
            changed.insert(path.clone());
        }
    }
    for path in installed.files.keys() {
        if !current.contains_key(path) {
            changed.insert(path.clone());
        }
    }
    changed.into_iter().collect()
}

fn build_update_status() -> Result<UpdateStatus, String> {
    let executable = std::env::current_exe().map_err(|error| error.to_string())?;
    let install_dir = executable.parent().ok_or("无法确定应用安装目录")?;
    let manifest = read_build_manifest(&install_dir.join(MANIFEST_FILE));
    let data_dir = data_dir();
    let state = read_update_state(&data_dir);
    let root = source_root(manifest.as_ref());
    let source_available = root.is_dir()
        && root.join("package.json").is_file()
        && root.join("src-tauri/Cargo.toml").is_file()
        && root.join("scripts/update-windows.ps1").is_file();
    let running = state
        .as_ref()
        .is_some_and(|value| value.status == "running");
    let changed = if source_available && !running {
        changed_files(&collect_source_files(&root)?, manifest.as_ref())
    } else {
        Vec::new()
    };
    let manifest_available = manifest.is_some();
    let update_available =
        source_available && !running && (!manifest_available || !changed.is_empty());
    let message = if running {
        state
            .as_ref()
            .map(|value| value.message.clone())
            .unwrap_or_else(|| "更新任务正在运行".into())
    } else if !source_available {
        "当前运行的是独立安装包版本，暂无可自动安装的本地更新。".into()
    } else if !manifest_available {
        "尚未建立已安装版本的更新基线，可执行一次更新以完成初始化。".into()
    } else if !changed.is_empty() {
        format!("检测到 {} 项可更新内容，可以立即安装更新。", changed.len())
    } else {
        "当前已是最新版本。".into()
    };
    Ok(UpdateStatus {
        current_version: env!("CARGO_PKG_VERSION").to_string(),
        installed_version: manifest.map(|value| value.app_version),
        source_root: root.display().to_string(),
        source_available,
        manifest_available,
        update_available,
        changed_file_count: changed.len(),
        changed_files: changed.into_iter().take(12).collect(),
        update_state: state,
        message,
    })
}

#[tauri::command]
pub fn get_update_status() -> Result<UpdateStatus, String> {
    build_update_status()
}

#[tauri::command]
pub fn start_update(app: AppHandle) -> Result<String, String> {
    if UPDATE_STARTING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err("更新任务已经启动，请勿重复点击".into());
    }
    let result = start_update_process(app);
    if result.is_err() {
        UPDATE_STARTING.store(false, Ordering::SeqCst);
    }
    result
}

fn start_update_process(app: AppHandle) -> Result<String, String> {
    let status = build_update_status()?;
    if !status.source_available {
        return Err(status.message);
    }
    if !status.update_available {
        return Err("当前源码没有需要安装的变化".into());
    }

    let root = PathBuf::from(&status.source_root)
        .canonicalize()
        .map_err(|error| format!("无法定位项目源码目录：{error}"))?;
    let script = root.join("scripts/update-windows.ps1");
    if !script.is_file() {
        return Err(format!("更新脚本不存在：{}", script.display()));
    }
    let executable = std::env::current_exe().map_err(|error| error.to_string())?;
    let install_dir = executable
        .parent()
        .ok_or("无法确定应用安装目录")?
        .to_path_buf();
    let data_dir = data_dir();
    let update_dir = data_dir.join("update");
    fs::create_dir_all(&update_dir).map_err(|error| error.to_string())?;
    let lock_path = update_dir.join("update.lock");
    let mut lock = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&lock_path)
        .map_err(|error| {
            if error.kind() == std::io::ErrorKind::AlreadyExists {
                "检测到已有更新锁文件；请等待正在运行的更新任务结束".to_string()
            } else {
                format!("无法创建更新锁：{error}")
            }
        })?;
    writeln!(lock, "{}", std::process::id()).map_err(|error| error.to_string())?;
    drop(lock);

    let state_path = update_dir.join("update-state.json");
    let _ = fs::remove_file(&state_path);
    let log_dir = data_dir.join("logs");
    if let Err(error) = fs::create_dir_all(&log_dir) {
        let _ = fs::remove_file(&lock_path);
        return Err(error.to_string());
    }
    let log = match OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_dir.join("update.log"))
    {
        Ok(file) => file,
        Err(error) => {
            let _ = fs::remove_file(&lock_path);
            return Err(error.to_string());
        }
    };
    let stderr = match log.try_clone() {
        Ok(file) => file,
        Err(error) => {
            let _ = fs::remove_file(&lock_path);
            return Err(error.to_string());
        }
    };
    let target_dir = std::env::var_os("PERSONAL_TIMELINE_TARGET_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| root.join(".runtime/build"));

    let mut command = Command::new("powershell.exe");
    command
        .arg("-NoProfile")
        .arg("-NonInteractive")
        .arg("-ExecutionPolicy")
        .arg("Bypass")
        .arg("-WindowStyle")
        .arg("Hidden")
        .arg("-File")
        .arg(&script)
        .arg("-SourceRoot")
        .arg(&root)
        .arg("-InstallDir")
        .arg(&install_dir)
        .arg("-DataDir")
        .arg(&data_dir)
        .arg("-TargetDir")
        .arg(&target_dir)
        .arg("-ParentProcessId")
        .arg(std::process::id().to_string())
        .arg("-LockFile")
        .arg(&lock_path)
        .current_dir(&root)
        .env("PERSONAL_TIMELINE_DATA_DIR", &data_dir)
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(stderr));

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0000_0008 | 0x0000_0200);
    }
    #[cfg(not(windows))]
    {
        let _ = fs::remove_file(&lock_path);
        return Err("本机源码更新目前只支持 Windows 桌面版".into());
    }

    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(error) => {
            let _ = fs::remove_file(&lock_path);
            return Err(format!("无法启动更新进程：{error}"));
        }
    };

    let app_for_monitor = app.clone();
    thread::spawn(move || {
        loop {
            if let Ok(bytes) = fs::read(&state_path) {
                if let Ok(state) = serde_json::from_slice::<UpdateState>(&bytes) {
                    if state.phase == "ready_to_apply" {
                        thread::sleep(Duration::from_millis(500));
                        app_for_monitor.exit(0);
                        break;
                    }
                    if state.status == "failed" || state.status == "success" {
                        UPDATE_STARTING.store(false, Ordering::SeqCst);
                        break;
                    }
                }
            }
            match child.try_wait() {
                Ok(Some(_)) => {
                    UPDATE_STARTING.store(false, Ordering::SeqCst);
                    let _ = fs::remove_file(&lock_path);
                    break;
                }
                Err(_) => {
                    UPDATE_STARTING.store(false, Ordering::SeqCst);
                    break;
                }
                Ok(None) => {}
            }
            thread::sleep(Duration::from_millis(500));
        }
    });

    Ok("更新任务已启动：应用会在构建完成后自动关闭、替换并重新启动".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn source_fingerprint_detects_added_changed_and_removed_files() {
        let directory = tempfile::tempdir().expect("temporary source directory");
        let source = directory.path();
        fs::create_dir_all(source.join("src")).expect("create src");
        fs::create_dir_all(source.join("scripts")).expect("create scripts");
        fs::write(source.join("src/App.tsx"), "first").expect("write source");
        fs::write(source.join("scripts/update-windows.ps1"), "script").expect("write script");
        let baseline = collect_source_files(source).expect("baseline fingerprint");
        assert_eq!(baseline.len(), 2);
        fs::write(source.join("src/App.tsx"), "changed").expect("change source");
        fs::write(source.join("src/New.tsx"), "new").expect("add source");
        fs::remove_file(source.join("scripts/update-windows.ps1")).expect("remove script");
        let changed = changed_files(
            &collect_source_files(source).expect("current fingerprint"),
            Some(&BuildManifest {
                schema_version: 1,
                app_version: "0.1.0".into(),
                radar_service_version: "0.3.0".into(),
                source_root: source.display().to_string(),
                built_at: String::new(),
                files: baseline,
            }),
        );
        assert_eq!(changed.len(), 3);
        assert!(changed.contains(&"src/App.tsx".to_string()));
        assert!(changed.contains(&"src/New.tsx".to_string()));
        assert!(changed.contains(&"scripts/update-windows.ps1".to_string()));
    }

    #[test]
    fn source_fingerprint_ignores_build_and_python_cache_directories() {
        let directory = tempfile::tempdir().expect("temporary source directory");
        let source = directory.path();
        fs::create_dir_all(source.join("src")).expect("create src");
        fs::create_dir_all(source.join("src/__pycache__")).expect("create cache");
        fs::write(source.join("src/App.tsx"), "source").expect("write source");
        fs::write(source.join("src/__pycache__/ignored.pyc"), "cache").expect("write cache");
        let files = collect_source_files(source).expect("fingerprint");
        assert_eq!(files.len(), 1);
        assert!(files.contains_key("src/App.tsx"));
    }
}
