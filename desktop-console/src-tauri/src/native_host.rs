use std::{
    io::{self, Read, Write},
    path::{Path, PathBuf},
};

use serde::Deserialize;
use serde_json::{Value, json};

use crate::{crypto::CryptoStore, db::Database, domain::SourceRecordCaptureInput};

const MAX_MESSAGE_BYTES: usize = 900_000;
const NATIVE_CONFIG_FILE: &str = "desktop-console-native-host.json";

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum NativeHostRequest {
    Ping,
    SyncJob {
        job: Value,
    },
    AssetChunk {
        request: Value,
    },
    ArchiveBatch {
        capture: SourceRecordCaptureInput,
        account: String,
        meta: Value,
    },
    CaptureConversation {
        capture: SourceRecordCaptureInput,
    },
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct NativeHostConfig {
    database_path: PathBuf,
}

pub fn write_runtime_config(data_dir: &Path) -> Result<(), String> {
    let root = std::env::var_os("LOCALAPPDATA")
        .or_else(|| std::env::var_os("APPDATA"))
        .map(PathBuf::from)
        .ok_or_else(|| "无法定位 Windows 用户数据目录".to_string())?;
    let directory = root.join("AURA");
    std::fs::create_dir_all(&directory).map_err(|error| error.to_string())?;

    let config_path = directory.join(NATIVE_CONFIG_FILE);
    let temporary_path = directory.join(format!("{NATIVE_CONFIG_FILE}.tmp"));
    let payload = json!({
        "databasePath": data_dir.join("timeline.db"),
        "schemaVersion": 1
    });
    let bytes = serde_json::to_vec_pretty(&payload).map_err(|error| error.to_string())?;
    std::fs::write(&temporary_path, bytes).map_err(|error| error.to_string())?;
    if config_path.exists() {
        std::fs::remove_file(&config_path).map_err(|error| error.to_string())?;
    }
    std::fs::rename(&temporary_path, &config_path).map_err(|error| error.to_string())?;
    Ok(())
}

fn resolve_database_path() -> Result<PathBuf, String> {
    if let Some(directory) = std::env::var_os("PERSONAL_TIMELINE_DATA_DIR") {
        return Ok(PathBuf::from(directory).join("timeline.db"));
    }

    let root = std::env::var_os("LOCALAPPDATA")
        .or_else(|| std::env::var_os("APPDATA"))
        .map(PathBuf::from)
        .ok_or_else(|| "找不到 AURA 本地数据目录；请先启动一次 AURA 桌面控制台".to_string())?;
    let config_path = root.join("AURA").join(NATIVE_CONFIG_FILE);
    let raw = std::fs::read(&config_path)
        .map_err(|_| "AURA 尚未初始化浏览器接入配置；请先启动一次 AURA 桌面控制台".to_string())?;
    let config: NativeHostConfig = serde_json::from_slice(&raw)
        .map_err(|error| format!("AURA 浏览器接入配置无效：{error}"))?;
    if !config.database_path.is_absolute() {
        return Err("AURA 数据库路径必须是绝对路径".into());
    }
    Ok(config.database_path)
}

struct Host {
    database: Database,
    crypto: CryptoStore,
}

impl Host {
    fn open() -> Result<Self, String> {
        let path = resolve_database_path()?;
        let crypto = CryptoStore::load_or_create().map_err(|e| e.to_string())?;
        let database =
            Database::open(&path, &crypto.database_key_hex()).map_err(|e| e.to_string())?;
        Ok(Self { database, crypto })
    }
}

fn response_for(payload: &[u8], host: &mut Option<Host>) -> Value {
    let request_value: Value = match serde_json::from_slice(payload) {
        Ok(value) => value,
        Err(error) => {
            return json!({
                "ok": false,
                "error": { "code": "invalid_json", "message": error.to_string() }
            });
        }
    };
    let request_id = request_value
        .get("requestId")
        .cloned()
        .unwrap_or(Value::Null);

    let request: NativeHostRequest = match serde_json::from_value(request_value) {
        Ok(value) => value,
        Err(error) => {
            return json!({
                "requestId": request_id,
                "ok": false,
                "error": { "code": "invalid_request", "message": error.to_string() }
            });
        }
    };

    if host.is_none() {
        match Host::open() {
            Ok(opened) => *host = Some(opened),
            Err(error) => return reply(request_id, Err(error)),
        }
    }
    let Some(host) = host else {
        return reply(request_id, Err("本地归档未就绪".into()));
    };
    let db = &host.database;
    let result = match request {
        NativeHostRequest::Ping => {
            return json!({"ok":true,"requestId":request_id,"host":"com.aura.desktop","protocolVersion":2});
        }
        NativeHostRequest::SyncJob { job } => db.sync_job(&job),
        NativeHostRequest::AssetChunk { request } => {
            db.asset_request(&host.crypto, &request, false)
        }
        NativeHostRequest::ArchiveBatch {
            capture,
            account,
            meta,
        } => {
            if capture.complete || capture.complete_source_verified {
                return reply(request_id, Err("网页不能声明完整导出".into()));
            }
            db.capture_scoped(&capture, &account, &meta)
                .map(|record| json!({"record":record}))
        }
        NativeHostRequest::CaptureConversation { capture } => {
            if capture.complete || capture.complete_source_verified {
                return reply(request_id, Err("网页不能声明完整导出".into()));
            }
            return match db.capture_source_record(&capture) {
                Ok(record) => json!({"requestId":request_id,"ok":true,"record":record}),
                Err(error) => reply(request_id, Err(error.to_string())),
            };
        }
    };
    reply(request_id, result.map_err(|error| error.to_string()))
}

fn reply(request_id: Value, result: Result<Value, String>) -> Value {
    match result {
        Ok(data) => json!({"ok":true,"requestId":request_id,"data":data}),
        Err(message) => {
            json!({"ok":false,"requestId":request_id,"error":{"code":"archive_failed","message":message}})
        }
    }
}

pub fn run() -> Result<(), String> {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut input = stdin.lock();
    let mut output = stdout.lock();

    let mut host = None;
    loop {
        let mut header = [0_u8; 4];
        match input.read_exact(&mut header) {
            Ok(()) => {}
            Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => return Ok(()),
            Err(error) => return Err(format!("读取 Native Messaging 消息头失败：{error}")),
        }

        let length = u32::from_le_bytes(header) as usize;
        if length == 0 || length > MAX_MESSAGE_BYTES {
            return Err(format!("Native Messaging 消息长度无效：{length}"));
        }

        let mut payload = vec![0_u8; length];
        input
            .read_exact(&mut payload)
            .map_err(|error| format!("读取 Native Messaging 消息体失败：{error}"))?;

        let response = response_for(&payload, &mut host);
        let response_bytes =
            serde_json::to_vec(&response).map_err(|error| format!("序列化响应失败：{error}"))?;
        if response_bytes.len() > MAX_MESSAGE_BYTES {
            return Err("Native Messaging 响应超过允许长度".into());
        }
        output
            .write_all(&(response_bytes.len() as u32).to_le_bytes())
            .and_then(|_| output.write_all(&response_bytes))
            .and_then(|_| output.flush())
            .map_err(|error| format!("写入 Native Messaging 响应失败：{error}"))?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archive_v2_wire_roundtrip() {
        let fixture = crate::test_support::TestDatabase::new();
        let mut host = Some(Host {
            database: fixture.database,
            crypto: CryptoStore::ephemeral_for_test(),
        });
        let send = |host: &mut Option<Host>, req: Value| {
            response_for(&serde_json::to_vec(&req).unwrap(), host)
        };
        assert_eq!(
            send(&mut host, json!({"type":"ping"}))["protocolVersion"],
            2
        );
        let batch = json!({"type":"archive_batch","requestId":"v2","account":"sample","capture":{
          "provider":"chatgpt","externalId":"abc","url":"https://chatgpt.com/c/abc","title":"Test","parserVersion":"chatgpt-dom-v2",
          "generation":uuid::Uuid::new_v4().to_string(),"expectedMessageCount":1,"capturedAt":"2026-12-01T12:00:00Z",
          "complete":false,"commitPartial":true,"messages":[{"externalId":"a","role":"assistant","content":"[image]","ordinal":0}]},
          "meta":{"nodes":{"a":{"active":true,"assets":[{"key":"pic","kind":"image","name":"test.png"}]}}}});
        let result = send(&mut host, batch);
        let id = &result["data"]["record"]["id"];
        assert_eq!(result["requestId"], "v2");
        assert!(id.is_string(), "{result}");
        let saved = send(
            &mut host,
            json!({"type":"asset_chunk","requestId":"write","request":{"record":id,"key":"pic","message":"a","transfer":uuid::Uuid::new_v4().to_string(),"op":"write","index":0,"size":3,"data":"YWJj","last":true}}),
        );
        assert_eq!(saved["data"]["saved"], true, "{saved}");
    }

    #[test]
    fn rejects_invalid_json_without_panicking() {
        let response = response_for(b"{", &mut None);
        assert_eq!(response["ok"], false);
        assert_eq!(response["error"]["code"], "invalid_json");
    }

    #[test]
    fn rejects_unknown_message_types() {
        let response = response_for(br#"{"type":"run_shell","requestId":"r1"}"#, &mut None);
        assert_eq!(response["requestId"], "r1");
        assert_eq!(response["ok"], false);
        assert_eq!(response["error"]["code"], "invalid_request");
    }
}
