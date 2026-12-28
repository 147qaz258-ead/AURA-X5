use std::{
    env,
    fs::{self, OpenOptions},
    io::{Read, Write},
    net::{SocketAddr, TcpStream},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{Mutex, OnceLock},
    thread,
    time::Duration,
};

use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Manager};

const RADAR_HOST: &str = "127.0.0.1";
const RADAR_PORT: u16 = 8787;
const EXPECTED_SERVICE_VERSION: &str = "0.3.0";
const EXPECTED_API_CONTRACT_VERSION: u64 = 1;
static START_LOCK: Mutex<()> = Mutex::new(());
static ENGINE_DIR_OVERRIDE: OnceLock<PathBuf> = OnceLock::new();
static RADAR_DATA_DIR: OnceLock<PathBuf> = OnceLock::new();

/// Resolve packaged radar code separately from writable user data.
pub fn configure_runtime_paths(app: &AppHandle, data_dir: PathBuf) -> std::io::Result<()> {
    let radar_data_dir = data_dir.join("radar");
    fs::create_dir_all(&radar_data_dir)?;
    if let Ok(resource_dir) = app.path().resource_dir() {
        let mut candidates = vec![resource_dir.join("radar-engine")];
        if let Some(parent) = resource_dir.parent() {
            candidates.push(parent.join("radar-engine"));
        }
        if let Some(candidate) = candidates.into_iter().find(|path| {
            path.join("radar_engine").is_dir() && path.join("pyproject.toml").is_file()
        }) {
            let _ = ENGINE_DIR_OVERRIDE.set(candidate);
        }
    }
    let _ = RADAR_DATA_DIR.set(radar_data_dir);
    Ok(())
}

pub fn spawn_service_startup() {
    thread::spawn(|| {
        if let Err(error) = ensure_radar_service_blocking() {
            log::warn!("机会雷达后台服务自动启动失败：{error}");
        }
    });
}

#[tauri::command]
pub async fn ensure_radar_service() -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(ensure_radar_service_blocking)
        .await
        .map_err(|error| format!("雷达启动任务失败：{error}"))?
}

#[derive(Debug)]
enum RadarProbeError {
    Unavailable,
    Incompatible(String),
}

struct ExpectedServiceIdentity {
    config_fingerprint: String,
    source_count: usize,
    enabled_source_count: usize,
}

fn expected_service_identity(engine_dir: &Path) -> Result<ExpectedServiceIdentity, String> {
    let config_path = engine_dir.join("config").join("sources.json");
    let config_bytes = fs::read(&config_path)
        .map_err(|error| format!("无法读取雷达来源配置 {}：{error}", config_path.display()))?;
    let value: Value = serde_json::from_slice(&config_bytes)
        .map_err(|error| format!("雷达来源配置不是有效 JSON：{error}"))?;
    let sources = value
        .as_array()
        .ok_or_else(|| "雷达来源配置必须是 JSON 数组".to_string())?;

    let source_count = sources.len();
    let enabled_source_count = sources
        .iter()
        .filter(|source| {
            source
                .get("enabled")
                .and_then(Value::as_bool)
                .unwrap_or(true)
        })
        .count();

    Ok(ExpectedServiceIdentity {
        config_fingerprint: hex::encode(Sha256::digest(&config_bytes)),
        source_count,
        enabled_source_count,
    })
}

fn validate_service_identity(
    payload: &Value,
    expected: &ExpectedServiceIdentity,
) -> Result<(), String> {
    if payload.get("ok").and_then(Value::as_bool) != Some(true) {
        return Err("后台健康接口没有返回 ok=true".into());
    }

    let actual_version = payload
        .get("service_version")
        .and_then(Value::as_str)
        .unwrap_or("未提供");
    let actual_contract = payload.get("api_contract_version").and_then(Value::as_u64);
    let actual_fingerprint = payload
        .get("config_fingerprint")
        .and_then(Value::as_str)
        .unwrap_or("未提供");
    let actual_source_count = payload.get("source_count").and_then(Value::as_u64);
    let actual_enabled_count = payload.get("enabled_source_count").and_then(Value::as_u64);
    let process_id = payload
        .get("process_id")
        .and_then(Value::as_u64)
        .map(|value| value.to_string())
        .unwrap_or_else(|| "未知".into());

    let mut mismatches = Vec::new();
    if actual_version != EXPECTED_SERVICE_VERSION {
        mismatches.push(format!(
            "服务版本 {actual_version}，桌面端要求 {EXPECTED_SERVICE_VERSION}"
        ));
    }
    if actual_contract != Some(EXPECTED_API_CONTRACT_VERSION) {
        mismatches.push(format!(
            "API 合约版本 {:?}，桌面端要求 {}",
            actual_contract, EXPECTED_API_CONTRACT_VERSION
        ));
    }
    if actual_fingerprint != expected.config_fingerprint {
        mismatches.push("来源配置指纹不一致".to_string());
    }
    if actual_source_count != Some(expected.source_count as u64) {
        mismatches.push(format!(
            "来源总数 {:?}，当前配置要求 {}",
            actual_source_count, expected.source_count
        ));
    }
    if actual_enabled_count != Some(expected.enabled_source_count as u64) {
        mismatches.push(format!(
            "启用来源数 {:?}，当前配置要求 {}",
            actual_enabled_count, expected.enabled_source_count
        ));
    }

    if mismatches.is_empty() {
        Ok(())
    } else {
        Err(format!(
            "后台 PID {process_id} 与当前桌面端不兼容：{}",
            mismatches.join("；")
        ))
    }
}

fn probe_radar_service(expected: &ExpectedServiceIdentity) -> Result<(), RadarProbeError> {
    let address: SocketAddr = format!("{RADAR_HOST}:{RADAR_PORT}")
        .parse()
        .map_err(|error| RadarProbeError::Incompatible(format!("雷达地址无效：{error}")))?;
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(500))
        .map_err(|_| RadarProbeError::Unavailable)?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));

    stream
        .write_all(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .map_err(|error| RadarProbeError::Incompatible(format!("读取后台健康接口失败：{error}")))?;

    let mut response = String::new();
    stream
        .read_to_string(&mut response)
        .map_err(|error| RadarProbeError::Incompatible(format!("读取后台健康响应失败：{error}")))?;

    let (headers, body) = response
        .split_once("\r\n\r\n")
        .ok_or_else(|| RadarProbeError::Incompatible("后台返回了不完整的 HTTP 响应".into()))?;
    let status_line = headers.lines().next().unwrap_or_default();
    if !(status_line.starts_with("HTTP/1.1 200") || status_line.starts_with("HTTP/1.0 200")) {
        return Err(RadarProbeError::Incompatible(format!(
            "健康接口返回非 200 状态：{status_line}"
        )));
    }

    let payload: Value = serde_json::from_str(body.trim())
        .map_err(|error| RadarProbeError::Incompatible(format!("健康接口 JSON 无效：{error}")))?;
    validate_service_identity(&payload, expected).map_err(RadarProbeError::Incompatible)
}

fn incompatible_service_message(detail: &str) -> String {
    format!(
        "检测到端口 {RADAR_PORT} 上运行的是旧版或配置不一致的雷达后台：{detail}。为避免误杀其他程序，应用没有自动结束未知进程。请先退出旧版 Personal Timeline，确认旧后台已关闭后再重新启动。"
    )
}

fn ensure_radar_service_blocking() -> Result<String, String> {
    let _guard = START_LOCK
        .lock()
        .map_err(|_| "雷达启动锁不可用".to_string())?;

    let engine_dir = resolve_engine_dir()?;
    let data_dir = RADAR_DATA_DIR.get().cloned().unwrap_or_else(|| {
        env::var_os("PERSONAL_TIMELINE_DATA_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| engine_dir.join("data"))
    });
    fs::create_dir_all(&data_dir).map_err(|error| format!("无法创建雷达用户数据目录：{error}"))?;
    let expected = expected_service_identity(&engine_dir)?;

    match probe_radar_service(&expected) {
        Ok(()) => return Ok("机会雷达服务已就绪（版本与来源配置均匹配）".into()),
        Err(RadarProbeError::Incompatible(detail)) => {
            return Err(incompatible_service_message(&detail));
        }
        Err(RadarProbeError::Unavailable) => {}
    }

    let python = resolve_python()?;
    let log_path = data_dir.join("radar-service.log");
    let database_path = data_dir.join("radar_dev.sqlite3");
    let log_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .map_err(|error| format!("无法打开雷达日志：{error}"))?;
    let stdout = log_file
        .try_clone()
        .map_err(|error| format!("无法准备雷达日志输出：{error}"))?;

    let mut command = Command::new(&python);
    let port = RADAR_PORT.to_string();
    command
        .args([
            "-m",
            "radar_engine.cli",
            "serve",
            "--host",
            RADAR_HOST,
            "--port",
            port.as_str(),
        ])
        .current_dir(&engine_dir)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .env("RADAR_DB_PATH", &database_path)
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(log_file));

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(DETACHED_PROCESS | CREATE_NO_WINDOW);
    }

    let child = command
        .spawn()
        .map_err(|error| format!("无法启动雷达 Python 服务：{error}"))?;
    let process_id = child.id();
    drop(child);

    for _ in 0..60 {
        match probe_radar_service(&expected) {
            Ok(()) => {
                return Ok(format!(
                    "机会雷达已自动启动（PID {process_id}，版本与配置匹配）"
                ));
            }
            Err(RadarProbeError::Incompatible(detail)) => {
                return Err(incompatible_service_message(&detail));
            }
            Err(RadarProbeError::Unavailable) => thread::sleep(Duration::from_millis(250)),
        }
    }

    let log_tail = fs::read_to_string(&log_path)
        .unwrap_or_default()
        .lines()
        .rev()
        .take(12)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect::<Vec<_>>()
        .join("\n");

    Err(format!(
        "机会雷达启动后未能通过版本健康检查。日志位置：{}\n{}",
        log_path.display(),
        log_tail
    ))
}

fn resolve_engine_dir() -> Result<PathBuf, String> {
    let mut candidates = Vec::new();

    if let Some(path) = env::var_os("PERSONAL_TIMELINE_RADAR_DIR") {
        candidates.push(PathBuf::from(path));
    }
    if let Some(path) = ENGINE_DIR_OVERRIDE.get() {
        candidates.push(path.clone());
    }
    if let Some(project_root) = PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent() {
        candidates.push(project_root.join("radar-engine"));
    }

    candidates
        .into_iter()
        .find(|path| path.join("radar_engine").is_dir() && path.join("pyproject.toml").is_file())
        .ok_or_else(|| {
            "找不到 radar-engine。请设置 PERSONAL_TIMELINE_RADAR_DIR 指向雷达引擎目录。".into()
        })
}

fn resolve_python() -> Result<PathBuf, String> {
    if let Some(path) = env::var_os("RADAR_PYTHON") {
        let path = PathBuf::from(path);
        if path.is_file() {
            return Ok(path);
        }
        return Err(format!(
            "RADAR_PYTHON 指向的解释器不存在：{}",
            path.display()
        ));
    }

    let candidates = [
        PathBuf::from(r"D:\app\anaconda\python.exe"),
        PathBuf::from(r"D:\app\Anaconda\python.exe"),
    ];
    if let Some(path) = candidates.into_iter().find(|path| path.is_file()) {
        return Ok(path);
    }

    Ok(PathBuf::from("python.exe"))
}

fn radar_api_json(method: &str, path: &str, payload: Option<Value>) -> Result<Value, String> {
    let address: SocketAddr = format!("{RADAR_HOST}:{RADAR_PORT}")
        .parse()
        .map_err(|error| format!("雷达地址无效：{error}"))?;
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_secs(2))
        .map_err(|error| format!("连接雷达提醒接口失败：{error}"))?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));
    let body = payload
        .map(|value| serde_json::to_vec(&value).unwrap_or_default())
        .unwrap_or_default();
    let mut request = format!(
        "{method} {path} HTTP/1.1\r\nHost: {RADAR_HOST}\r\nConnection: close\r\nAccept: application/json\r\n"
    );
    if !body.is_empty() {
        request.push_str(&format!(
            "Content-Type: application/json\r\nContent-Length: {}\r\n",
            body.len()
        ));
    }
    request.push_str("\r\n");
    let mut bytes = request.into_bytes();
    bytes.extend_from_slice(&body);
    stream
        .write_all(&bytes)
        .map_err(|error| format!("发送雷达提醒请求失败：{error}"))?;
    let mut response = Vec::new();
    stream
        .read_to_end(&mut response)
        .map_err(|error| format!("读取雷达提醒响应失败：{error}"))?;
    let response = String::from_utf8_lossy(&response);
    let (headers, body) = response
        .split_once("\r\n\r\n")
        .ok_or_else(|| "雷达提醒接口返回不完整响应".to_string())?;
    let status = headers.lines().next().unwrap_or_default();
    if !(status.contains(" 200 ") || status.contains(" 201 ")) {
        return Err(format!("雷达提醒接口返回：{status}"));
    }
    if body.trim().is_empty() {
        return Ok(json!({}));
    }
    serde_json::from_str(body.trim()).map_err(|error| format!("雷达提醒 JSON 无效：{error}"))
}

pub fn spawn_reminder_notifications(app: AppHandle) {
    thread::spawn(move || {
        loop {
            if let Err(error) = ensure_radar_service_blocking() {
                log::debug!("报名提醒暂不可用：{error}");
            } else {
                match radar_api_json("GET", "/api/reminders/pending-notifications", None) {
                    Ok(payload) => {
                        if let Some(rows) = payload.as_array() {
                            for row in rows.iter().take(5) {
                                let key = row
                                    .get("notification_key")
                                    .and_then(Value::as_str)
                                    .unwrap_or_default();
                                if key.is_empty() {
                                    continue;
                                }
                                let title = row
                                    .get("title")
                                    .and_then(Value::as_str)
                                    .unwrap_or("关注的活动");
                                let deadline =
                                    row.get("deadline").and_then(Value::as_str).unwrap_or("");
                                let days = row
                                    .get("days_remaining")
                                    .and_then(Value::as_i64)
                                    .unwrap_or(0);
                                let threshold =
                                    row.get("threshold").and_then(Value::as_i64).unwrap_or(0);
                                use tauri::plugin::PermissionState;
                                use tauri_plugin_notification::NotificationExt;
                                let notification = app.notification();
                                let permission = match notification.permission_state() {
                                    Ok(PermissionState::Granted) => PermissionState::Granted,
                                    Ok(PermissionState::Prompt) => {
                                        match notification.request_permission() {
                                            Ok(state) => state,
                                            Err(error) => {
                                                log::warn!("报名提醒权限请求失败：{error}");
                                                continue;
                                            }
                                        }
                                    }
                                    Ok(state) => state,
                                    Err(error) => {
                                        log::warn!("无法读取报名提醒权限：{error}");
                                        continue;
                                    }
                                };
                                if permission != PermissionState::Granted {
                                    continue;
                                }
                                let body = if days == 0 {
                                    format!("{title}：今天报名截止（{deadline}）")
                                } else {
                                    format!(
                                        "{title}：报名截止还有 {days} 天（{deadline}，{threshold} 天提醒）"
                                    )
                                };
                                match notification
                                    .builder()
                                    .title("机会雷达 · 报名截止提醒")
                                    .body(body)
                                    .show()
                                {
                                    Ok(()) => {
                                        let ack = json!({"notification_keys":[key]});
                                        if let Err(error) = radar_api_json(
                                            "POST",
                                            "/api/reminders/acknowledge",
                                            Some(ack),
                                        ) {
                                            log::warn!(
                                                "报名提醒已发送，但记录去重状态失败：{error}"
                                            );
                                        }
                                    }
                                    Err(error) => log::warn!("Windows 系统通知发送失败：{error}"),
                                }
                            }
                        }
                    }
                    Err(error) => log::debug!("读取待发送报名提醒失败：{error}"),
                }
            }
            thread::sleep(Duration::from_secs(300));
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn expected() -> ExpectedServiceIdentity {
        ExpectedServiceIdentity {
            config_fingerprint: "abc123".into(),
            source_count: 54,
            enabled_source_count: 48,
        }
    }

    fn matching_payload() -> Value {
        json!({
            "ok": true,
            "service_version": EXPECTED_SERVICE_VERSION,
            "api_contract_version": EXPECTED_API_CONTRACT_VERSION,
            "config_fingerprint": "abc123",
            "source_count": 54,
            "enabled_source_count": 48,
            "process_id": 1234
        })
    }

    #[test]
    fn accepts_matching_backend_version_and_registry() {
        assert!(validate_service_identity(&matching_payload(), &expected()).is_ok());
    }

    #[test]
    fn rejects_old_backend_without_version_metadata() {
        let payload = json!({"ok": true});
        let error = validate_service_identity(&payload, &expected()).unwrap_err();
        assert!(error.contains("未提供"));
        assert!(error.contains("API 合约版本"));
    }

    #[test]
    fn rejects_backend_with_stale_source_fingerprint() {
        let mut payload = matching_payload();
        payload["config_fingerprint"] = json!("stale");
        let error = validate_service_identity(&payload, &expected()).unwrap_err();
        assert!(error.contains("来源配置指纹不一致"));
    }

    #[test]
    fn rejects_backend_with_wrong_source_counts() {
        let mut payload = matching_payload();
        payload["source_count"] = json!(47);
        payload["enabled_source_count"] = json!(41);
        let error = validate_service_identity(&payload, &expected()).unwrap_err();
        assert!(error.contains("来源总数"));
        assert!(error.contains("启用来源数"));
    }

    #[test]
    fn expected_identity_reads_registry_and_hashes_exact_bytes() {
        let directory = tempfile::tempdir().unwrap();
        let config_dir = directory.path().join("config");
        fs::create_dir_all(&config_dir).unwrap();
        let bytes = br#"[{"id":"one","name":"One","url":"https://example.com","enabled":true},{"id":"two","name":"Two","url":"https://example.org","enabled":false}]"#;
        fs::write(config_dir.join("sources.json"), bytes).unwrap();

        let identity = expected_service_identity(directory.path()).unwrap();

        assert_eq!(
            identity.config_fingerprint,
            hex::encode(Sha256::digest(bytes))
        );
        assert_eq!(identity.source_count, 2);
        assert_eq!(identity.enabled_source_count, 1);
    }
}
