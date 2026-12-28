use std::{
    path::{Path, PathBuf},
    sync::Arc,
    time::{Duration, Instant},
};

use aes_gcm::{
    Aes256Gcm, Nonce,
    aead::{Aead, KeyInit, Payload},
};
use parking_lot::Mutex;
use rand::{RngCore, rngs::OsRng};
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, State};
use zeroize::Zeroizing;

use crate::{
    calendar::{CalendarEntry, CalendarProjection},
    state::AppState,
};

const SNAPSHOT_AAD: &[u8] = b"aura-calendar-snapshot/1";
const ACK_AAD: &[u8] = b"aura-calendar-ack/1";

const FULL_INTERVAL: Duration = Duration::from_secs(300);
const MAX_ENVELOPE: usize = 2 * 1024 * 1024;

struct ConfirmedSnapshot {
    challenge: String,
    nonce: String,
    confirmed_at: Instant,
}

#[derive(Default)]
struct SyncSession {
    projection: CalendarProjection,
    confirmed: Option<ConfirmedSnapshot>,
}

#[derive(Deserialize)]
struct Pairing {
    endpoint: String,
    key: String,
}

#[derive(Serialize, Clone, Default)]
#[serde(rename_all = "camelCase")]
pub struct CalendarSyncStatus {
    configured: bool,
    online: bool,
    last_synced: Option<String>,
    error: Option<&'static str>,
}

pub struct CalendarSync {
    status: Arc<Mutex<CalendarSyncStatus>>,
    config_path: PathBuf,
    http_client: Option<reqwest::Client>,
}

impl CalendarSync {
    pub fn paired_device(&self) -> Result<(reqwest::Url, Aes256Gcm), &'static str> {
        let config = std::fs::read(&self.config_path).map_err(|_| "请先配对 RDK X5")?;
        decode_pairing(Zeroizing::new(config))
    }

    pub(crate) fn http_client(&self) -> Result<&reqwest::Client, &'static str> {
        self.http_client.as_ref().ok_or("无法连接配对设备")
    }

    pub(crate) fn config_path(&self) -> &Path {
        &self.config_path
    }
}

#[tauri::command]
pub fn calendar_sync_status(state: State<'_, CalendarSync>) -> CalendarSyncStatus {
    state.status.lock().clone()
}

pub fn start(app: AppHandle, data_dir: &Path) -> CalendarSync {
    let status = Arc::new(Mutex::new(CalendarSyncStatus::default()));
    let config_path = data_dir.join("calendar-pairing.json");
    let worker_config = config_path.clone();
    let worker_status = status.clone();
    let http_client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(3))
        .build()
        .ok();
    std::thread::spawn(move || run(app, worker_config, worker_status));
    CalendarSync {
        status,
        config_path,
        http_client,
    }
}

fn run(app: AppHandle, config_path: PathBuf, status: Arc<Mutex<CalendarSyncStatus>>) {
    let Ok(client) = reqwest::Client::builder()
        .timeout(Duration::from_secs(3))
        .redirect(reqwest::redirect::Policy::none())
        .no_proxy()
        .build()
    else {
        return;
    };
    let mut last_synced = None;
    let mut session = SyncSession::default();
    loop {
        let result = match std::fs::read(&config_path) {
            Ok(config) => sync_from_config(
                &app.state::<AppState>().database,
                &client,
                Zeroizing::new(config),
                &mut session,
            )
            .map(Some),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(_) => Err("无法读取配对配置"),
        };
        if let Ok(Some(timestamp)) = &result {
            last_synced = Some(timestamp.clone());
        } else {
            // A missing ACK cannot establish which snapshot the peer holds.
            session = SyncSession::default();
            if result.is_ok() {
                last_synced = None;
            }
        }
        *status.lock() = CalendarSyncStatus {
            configured: !matches!(result, Ok(None)),
            online: matches!(result, Ok(Some(_))),
            last_synced: last_synced.clone(),
            error: result.err(),
        };
        std::thread::sleep(Duration::from_secs(5));
    }
}

fn sync_from_config(
    db: &crate::db::Database,
    client: &reqwest::Client,
    config: Zeroizing<Vec<u8>>,
    session: &mut SyncSession,
) -> Result<String, &'static str> {
    let (endpoint, cipher) = decode_pairing(config)?;
    let force = session
        .confirmed
        .as_ref()
        .is_none_or(|base| base.confirmed_at.elapsed() >= FULL_INTERVAL);
    let changed = session
        .projection
        .refresh(db, force)
        .map_err(|_| "读取日程失败")?;
    if changed || force {
        session.confirmed = None;
    }
    tauri::async_runtime::block_on(push(client, &endpoint, &cipher, session))
}

fn decode_pairing(config: Zeroizing<Vec<u8>>) -> Result<(reqwest::Url, Aes256Gcm), &'static str> {
    let pairing: Pairing = serde_json::from_slice(&config).map_err(|_| "配对配置格式有误")?;
    let key = Zeroizing::new(pairing.key);
    let bytes = Zeroizing::new(hex::decode(&*key).map_err(|_| "配对密钥格式有误")?);
    let cipher = Aes256Gcm::new_from_slice(&bytes).map_err(|_| "配对密钥格式有误")?;
    let endpoint = reqwest::Url::parse(&pairing.endpoint).map_err(|_| "配对地址格式有误")?;
    if !matches!(endpoint.scheme(), "http" | "https")
        || endpoint.host().is_none()
        || !endpoint.username().is_empty()
        || endpoint.password().is_some()
        || endpoint.path() != "/"
        || endpoint.query().is_some()
        || endpoint.fragment().is_some()
    {
        return Err("配对地址格式有误");
    }
    Ok((endpoint, cipher))
}

pub(crate) async fn get_challenge(
    client: &reqwest::Client,
    endpoint: &reqwest::Url,
) -> Result<(String, bool), &'static str> {
    let url = endpoint
        .join("api/timeline")
        .map_err(|_| "配对地址格式有误")?;
    let challenge = client
        .get(url)
        .query(&[("challenge", "1")])
        .send()
        .await
        .map_err(|_| "触屏暂不可达")?
        .error_for_status()
        .map_err(|_| "触屏日历服务不可用")?;
    let supports_heartbeat = challenge
        .headers()
        .get("x-aura-calendar-heartbeat")
        .is_some_and(|v| v == "1");
    let challenge = challenge.text().await.map_err(|_| "触屏日历服务不可用")?;
    if challenge.len() != 32 || !challenge.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err("触屏配对未就绪");
    }
    Ok((challenge, supports_heartbeat))
}

async fn push(
    client: &reqwest::Client,
    endpoint: &reqwest::Url,
    cipher: &Aes256Gcm,
    session: &mut SyncSession,
) -> Result<String, &'static str> {
    let (challenge, supports_heartbeat) = get_challenge(client, endpoint).await?;
    let url = endpoint
        .join("api/timeline")
        .map_err(|_| "配对地址格式有误")?;
    let now = chrono::Utc::now();
    let base = session
        .confirmed
        .as_ref()
        .filter(|base| supports_heartbeat && base.challenge == challenge);
    let payload = encode_payload(
        &challenge,
        now.timestamp_millis(),
        &session.projection.entries,
        base,
    )?;
    let mut nonce = [0_u8; 12];
    OsRng.fill_bytes(&mut nonce);
    let encrypted = cipher
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: &payload,
                aad: SNAPSHOT_AAD,
            },
        )
        .map_err(|_| "日程加密失败")?;
    let mut body = nonce.to_vec();
    body.extend(encrypted);
    let reply = client
        .post(url)
        .header(reqwest::header::CONTENT_TYPE, "application/octet-stream")
        .body(body)
        .send()
        .await
        .map_err(|_| "触屏暂不可达")?
        .error_for_status()
        .map_err(|_| "触屏未接收日程，请检查配对或设备时间")?
        .bytes()
        .await
        .map_err(|_| "读取触屏回执失败")?;
    if reply.len() != 40 {
        return Err("触屏回执无效");
    }
    let received = cipher
        .decrypt(
            Nonce::from_slice(&reply[..12]),
            Payload {
                msg: &reply[12..],
                aad: ACK_AAD,
            },
        )
        .map_err(|_| "触屏回执无效")?;
    if received != nonce {
        return Err("触屏回执与本次同步不一致");
    }
    if base.is_none() {
        session.confirmed = Some(ConfirmedSnapshot {
            challenge,
            nonce: hex::encode(nonce),
            confirmed_at: Instant::now(),
        });
    }
    Ok(now.to_rfc3339())
}

#[derive(Serialize)]
#[serde(untagged)]
enum Update<'a> {
    Snapshot { events: &'a [CalendarEntry] },
    Heartbeat { base: &'a str },
}

#[derive(Serialize)]
struct Envelope<'a> {
    challenge: &'a str,
    sent_at: i64,
    #[serde(flatten)]
    update: Update<'a>,
}

fn encode_payload(
    challenge: &str,
    sent_at: i64,
    events: &[CalendarEntry],
    base: Option<&ConfirmedSnapshot>,
) -> Result<Vec<u8>, &'static str> {
    let update = match base {
        Some(base) => Update::Heartbeat { base: &base.nonce },
        None => Update::Snapshot { events },
    };
    let payload = serde_json::to_vec(&Envelope {
        challenge,
        sent_at,
        update,
    })
    .map_err(|_| "日程序列化失败")?;
    if payload.len() + 28 > MAX_ENVELOPE {
        return Err("日程快照超过触屏 2 MiB 上限");
    }
    Ok(payload)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{domain::ScheduleInput, test_support::TestDatabase};
    use std::{
        io::{BufRead, BufReader},
        process::{Command, Stdio},
    };

    #[test]
    #[ignore = "needs Python with cryptography and the AURA firmware checkout"]
    fn calendar_python_interop() {
        let fixture = TestDatabase::new();
        let db = &fixture.database;
        let mut event = db
            .create_schedule(&ScheduleInput {
                title: "项目评审".into(),
                date: "2026-12-14".into(),
                start: "15:00".into(),
            })
            .unwrap();
        let key = hex::encode(rand::random::<[u8; 32]>());
        std::fs::write(fixture.directory.path().join("calendar.key"), &key).unwrap();
        let mut server = Command::new("python")
            .current_dir(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../aura_x5"))
            .args(["-u", "-m", "verification.calendar_peer"])
            .arg(fixture.directory.path())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut output = BufReader::new(server.stdout.take().unwrap()).lines();
        let port: u16 = output.next().unwrap().unwrap().parse().unwrap();
        let config = serde_json::to_vec(&serde_json::json!({
            "endpoint": format!("http://127.0.0.1:{port}/"), "key": key
        }))
        .unwrap();
        let client = reqwest::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(3))
            .build()
            .unwrap();
        let mut session = SyncSession::default();
        let mut send = || {
            sync_from_config(db, &client, Zeroizing::new(config.clone()), &mut session).unwrap();
            let line = output.next().unwrap().unwrap();
            serde_json::from_str::<serde_json::Value>(&line).unwrap()
        };
        let initial = send();
        assert_eq!(initial["events"][0]["id"], event.id);
        assert_eq!(initial["events"][0]["title"], event.title);
        let heartbeat = send();
        assert_eq!(heartbeat["kind"], "heartbeat");
        assert_eq!(heartbeat["events"], initial["events"]);
        event.start = "16:00".into();
        db.update_event(&event).unwrap();
        assert_eq!(send()["events"][0]["start_time"], "16:00");
        db.delete_event(&event.id, false).unwrap();
        assert_eq!(send()["events"], serde_json::json!([]));
        let (url, cipher) = decode_pairing(Zeroizing::new(config.clone())).unwrap();
        let request = |op, args| {
            tauri::async_runtime::block_on(crate::proposal_rpc::request(
                &client, &url, &cipher, op, args,
            ))
            .unwrap()
        };
        let created = request(
            "observe",
            serde_json::json!({
                "window_title": "工程群", "text_excerpt": "2026-12-15 14:30 方案答辩"
            }),
        );
        let proposal = &created["proposal"];
        assert_eq!(
            proposal["action_payload"]["start_at"],
            "2026-12-15T14:30:00+08:00"
        );
        let pid = proposal["id"].as_str().unwrap();
        let decision = serde_json::json!({"decision":"approve","proposal_id":pid});
        let mut approved = request("decision", decision.clone());
        assert_eq!(approved["ok"], true);
        let gate = crate::execution_gate::ExecutionGate::default();
        gate.decorate_proposal_response(url.as_str(), "decision", &mut approved);
        let grant = approved["proposal"]["execution_grant"]
            .as_str()
            .expect("execution grant")
            .to_owned();
        assert_eq!(request("decision", decision)["ok"], false);
        let schedule_input = ScheduleInput {
            title: proposal["action_payload"]["title"].as_str().unwrap().into(),
            date: "2026-12-15".into(),
            start: "14:30".into(),
        };
        gate.consume_schedule_grant(&grant, pid, &schedule_input)
            .unwrap();
        assert!(
            gate.consume_schedule_grant(&grant, pid, &schedule_input)
                .is_err()
        );
        db.create_proposed_schedule(&schedule_input, pid).unwrap();
        assert_eq!(
            request(
                "complete",
                serde_json::json!({"proposal_id":pid, "ok":true})
            )["ok"],
            true
        );
        assert_eq!(
            request("list", serde_json::json!({}))["proposals"][0]["status"],
            "executed"
        );
        // Incomplete schedule requires in-place edit before approval
        let missing = request(
            "observe",
            serde_json::json!({
                "window_title": "群聊", "text_excerpt": "明天答辩评审"
            }),
        );
        let missing_id = missing["proposal"]["id"].as_str().unwrap();
        assert_eq!(
            request(
                "decision",
                serde_json::json!({"decision":"approve","proposal_id":missing_id})
            )["ok"],
            false
        );
        let edited = request(
            "edit",
            serde_json::json!({
                "proposal_id": missing_id,
                "action_payload": {
                    "title": "答辩评审",
                    "start_at": "2026-12-16T10:00:00+08:00"
                }
            }),
        );
        assert_eq!(edited["ok"], true);
        assert_eq!(
            request(
                "decision",
                serde_json::json!({"decision":"approve","proposal_id":missing_id})
            )["ok"],
            true
        );
        assert_eq!(send()["events"][0]["start_time"], "14:30");
        assert!(server.wait().unwrap().success());
    }
}
