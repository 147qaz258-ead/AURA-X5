//! Always-on PC background daemon for paired AURA-X5 encrypted synchronization:
//!   1. Forwards analyzed desktop OCR events via encrypted paired `/api/proactive` (`observe`).
//!   2. Polls paired `/api/proactive` (`list`) every 3.5s, executes board-approved actions locally,
//!      and reports completion receipts via encrypted paired `/api/proactive` (`complete`).
//!   3. Periodically syncs unified memories between PC SQLCipher and RDK X5.

use std::{
    collections::HashSet,
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};

use base64::{Engine as _, engine::general_purpose::STANDARD as BASE64_STANDARD};
use chrono::{DateTime, Local, NaiveDateTime};
use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Emitter, Manager, State};

use crate::{
    calendar_sync::CalendarSync,
    domain::{CandidateEvent, MemoryCreateInput, ScheduleInput},
    state::AppState,
};

const MAX_TRACKED_IDS: usize = 400;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ProactiveDaemonStatus {
    pub enabled: bool,
    pub board_url: String,
    pub online: bool,
    pub ingested_count: u64,
    pub filtered_by_system1_count: u64,
    pub woken_dsh_count: u64,
    pub proposals_triggered: u64,
    pub executed_count: u64,
    pub synced_memories: u64,
    pub last_observe_outcome: String,
    pub last_observe_at: String,
    pub last_action: String,
    pub last_error: String,
    pub last_poll_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct PersistedDaemonState {
    #[serde(default = "default_true")]
    enabled: bool,
    #[serde(default)]
    board_url: String,
    #[serde(default)]
    executed_ids: Vec<String>,
    #[serde(default)]
    synced_memory_ids: Vec<String>,
}

fn default_true() -> bool {
    true
}

impl Default for PersistedDaemonState {
    fn default() -> Self {
        Self {
            enabled: true,
            board_url: String::new(),
            executed_ids: Vec::new(),
            synced_memory_ids: Vec::new(),
        }
    }
}

pub struct ProactiveDaemon {
    state_path: PathBuf,
    enabled: AtomicBool,
    board_url: Mutex<String>,
    executed_ids: Mutex<HashSet<String>>,
    synced_memory_ids: Mutex<HashSet<String>>,
    status: Mutex<ProactiveDaemonStatus>,
}

impl ProactiveDaemon {
    pub fn open(data_dir: &Path) -> Self {
        let state_path = data_dir.join("proactive-daemon-state.json");
        let persisted = std::fs::read(&state_path)
            .ok()
            .and_then(|bytes| serde_json::from_slice::<PersistedDaemonState>(&bytes).ok())
            .unwrap_or_default();

        let fallback_url = std::env::var("AURA_HUB_URL")
            .ok()
            .map(|s| s.trim().trim_end_matches('/').to_owned())
            .filter(|s| !s.is_empty())
            .unwrap_or_default();
        let board_url = if persisted.board_url.trim().is_empty() {
            fallback_url
        } else {
            persisted.board_url.trim().trim_end_matches('/').to_owned()
        };

        let status = ProactiveDaemonStatus {
            enabled: persisted.enabled,
            board_url: board_url.clone(),
            online: false,
            ingested_count: 0,
            filtered_by_system1_count: 0,
            woken_dsh_count: 0,
            proposals_triggered: 0,
            executed_count: 0,
            synced_memories: persisted.synced_memory_ids.len() as u64,
            last_observe_outcome: String::new(),
            last_observe_at: String::new(),
            last_action: "常驻后台守护已就绪".into(),
            last_error: String::new(),
            last_poll_at: String::new(),
        };

        Self {
            state_path,
            enabled: AtomicBool::new(persisted.enabled),
            board_url: Mutex::new(board_url),
            executed_ids: Mutex::new(persisted.executed_ids.into_iter().collect()),
            synced_memory_ids: Mutex::new(persisted.synced_memory_ids.into_iter().collect()),
            status: Mutex::new(status),
        }
    }

    pub fn is_enabled(&self) -> bool {
        self.enabled.load(Ordering::SeqCst)
    }

    pub fn resolve_board_url(&self, app: &AppHandle) -> String {
        if let Some(cal_sync) = app.try_state::<CalendarSync>()
            && let Ok((endpoint, _)) = cal_sync.paired_device()
        {
            return endpoint.as_str().trim_end_matches('/').to_owned();
        }
        self.board_url.lock().clone()
    }

    pub fn snapshot(&self) -> ProactiveDaemonStatus {
        let mut snap = self.status.lock().clone();
        snap.enabled = self.is_enabled();
        snap
    }

    pub fn configure(
        &self,
        enabled: Option<bool>,
        board_url: Option<String>,
    ) -> ProactiveDaemonStatus {
        if let Some(flag) = enabled {
            self.enabled.store(flag, Ordering::SeqCst);
            self.status.lock().enabled = flag;
        }
        if let Some(url) = board_url {
            let trimmed = url.trim().trim_end_matches('/').to_owned();
            if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
                *self.board_url.lock() = trimmed.clone();
                self.status.lock().board_url = trimmed;
            }
        }
        self.persist();
        self.snapshot()
    }

    fn persist(&self) {
        let exec_vec: Vec<String> = self
            .executed_ids
            .lock()
            .iter()
            .take(MAX_TRACKED_IDS)
            .cloned()
            .collect();
        let mem_vec: Vec<String> = self
            .synced_memory_ids
            .lock()
            .iter()
            .take(MAX_TRACKED_IDS)
            .cloned()
            .collect();
        let data = PersistedDaemonState {
            enabled: self.is_enabled(),
            board_url: self.board_url.lock().clone(),
            executed_ids: exec_vec,
            synced_memory_ids: mem_vec,
        };
        if let Ok(bytes) = serde_json::to_vec_pretty(&data) {
            let _ = std::fs::write(&self.state_path, bytes);
        }
    }

    fn mark_executed(&self, proposal_id: &str) -> bool {
        let mut guard = self.executed_ids.lock();
        if guard.contains(proposal_id) {
            return false;
        }
        guard.insert(proposal_id.to_owned());
        drop(guard);
        self.persist();
        true
    }

    fn has_executed(&self, proposal_id: &str) -> bool {
        self.executed_ids.lock().contains(proposal_id)
    }

    fn mark_memory_synced(&self, mem_id: &str) -> bool {
        let mut guard = self.synced_memory_ids.lock();
        if guard.contains(mem_id) {
            return false;
        }
        guard.insert(mem_id.to_owned());
        drop(guard);
        self.persist();
        true
    }
}

#[tauri::command]
pub fn proactive_daemon_status(daemon: State<'_, ProactiveDaemon>) -> ProactiveDaemonStatus {
    daemon.snapshot()
}

#[tauri::command]
pub fn set_proactive_daemon_config(
    daemon: State<'_, ProactiveDaemon>,
    enabled: Option<bool>,
    board_url: Option<String>,
) -> ProactiveDaemonStatus {
    daemon.configure(enabled, board_url)
}

/// Forward freshly analyzed screen OCR events to paired RDK X5 via encrypted `/api/proactive` (`observe`).
pub fn ingest_analyzed_events(app: &AppHandle, events: &[CandidateEvent]) {
    if events.is_empty() {
        return;
    }
    let Some(daemon) = app.try_state::<ProactiveDaemon>() else {
        return;
    };
    if !daemon.is_enabled() {
        return;
    }
    let app_state = app.state::<AppState>();
    if app_state.recording_paused.load(Ordering::SeqCst) {
        return;
    }
    let Some(cal_sync) = app.try_state::<CalendarSync>() else {
        return;
    };
    let Ok((endpoint, cipher)) = cal_sync.paired_device() else {
        return;
    };

    let items: Vec<(String, String)> = events
        .iter()
        .filter(|ev| !ev.summary.trim().is_empty())
        .take(4)
        .map(|ev| (ev.title.clone(), ev.summary.clone()))
        .collect();
    if items.is_empty() {
        return;
    }

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let Ok(client) = reqwest::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(12))
            .build()
        else {
            return;
        };
        for (title, text) in items {
            let args = json!({
                "window_title": title,
                "process_name": "",
                "text_excerpt": text,
                "source": "auto_daemon",
            });
            match crate::proposal_rpc::request(&client, &endpoint, &cipher, "observe", args).await {
                Ok(body) => {
                    let (outcome, message) = classify_observe_response(&body, &title);
                    let now_str = Local::now().format("%H:%M:%S").to_string();
                    let daemon = handle.state::<ProactiveDaemon>();
                    {
                        let mut st = daemon.status.lock();
                        st.online = true;
                        st.ingested_count += 1;
                        st.last_error.clear();
                        st.last_observe_outcome = outcome.to_owned();
                        st.last_observe_at = now_str.clone();
                        st.last_action = message.clone();
                        match outcome {
                            "system1_filtered" => {
                                st.filtered_by_system1_count += 1;
                            }
                            "proposal_created" => {
                                st.proposals_triggered += 1;
                                st.woken_dsh_count += 1;
                            }
                            "dsh_woken" => {
                                st.woken_dsh_count += 1;
                            }
                            _ => {}
                        }
                    }
                    let _ = handle.emit(
                        "proactive-observe-feedback",
                        json!({
                            "outcome": outcome,
                            "title": title,
                            "message": message,
                            "at": now_str,
                        }),
                    );
                }
                Err(err) => {
                    log::debug!("encrypted proactive observe failed: {err}");
                    break;
                }
            }
        }
    });
}

/// Spawn the always-on background loops:
///   - Proposal polling, execution, and memory sync
///   - Encrypted 7-inch companion screen live mirroring (`POST /api/bridge` `host_heartbeat`)
pub fn spawn(app: AppHandle) {
    spawn_mirror_loop(app.clone());
    tauri::async_runtime::spawn(async move {
        let Ok(client) = reqwest::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(6))
            .build()
        else {
            return;
        };
        let mut tick: u64 = 0;
        loop {
            let _ = tauri::async_runtime::spawn_blocking(|| {
                std::thread::sleep(Duration::from_millis(3500))
            })
            .await;
            tick = tick.wrapping_add(1);

            let Some(daemon) = app.try_state::<ProactiveDaemon>() else {
                continue;
            };
            if !daemon.is_enabled() {
                daemon.status.lock().online = false;
                sync_app_online_flag(&app, false);
                continue;
            }
            let board_url = daemon.resolve_board_url(&app);
            if board_url.is_empty() {
                daemon.status.lock().online = false;
                sync_app_online_flag(&app, false);
                continue;
            }
            daemon.status.lock().board_url = board_url.clone();

            // 1. Poll & auto-execute board-approved proposals via encrypted paired RPC
            let is_online = poll_and_execute_approved(&app, &client, &board_url).await;

            // 2. Every ~90s (25 ticks), synchronize unified memories with paired RDK X5
            if is_online && (tick == 2 || tick % 25 == 0) {
                sync_board_memories(&app, &client, &board_url).await;
            }
        }
    });
}

fn build_mirror_heartbeat_payload(
    window_title: Option<&str>,
    jpeg_bytes: Option<&[u8]>,
    privacy_shield: bool,
) -> Value {
    let mut map = serde_json::Map::new();
    map.insert("privacy_shield".into(), json!(privacy_shield));
    if !privacy_shield {
        if let Some(title) = window_title
            && !title.trim().is_empty()
        {
            map.insert("window_title".into(), json!(title));
        }
        if let Some(bytes) = jpeg_bytes
            && !bytes.is_empty()
        {
            map.insert("preview_b64".into(), json!(BASE64_STANDARD.encode(bytes)));
        }
    }
    Value::Object(map)
}

/// Continuously streams encrypted <=960px JPEG desktop previews to the paired RDK X5 7-inch screen
/// over `/api/bridge` (`host_heartbeat`). Only includes `window_title` when the active window
/// changes so the board does not wake resident `dsh` on unchanged frames.
fn spawn_mirror_loop(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        let Ok(client) = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(4))
            .build()
        else {
            return;
        };

        let mut last_endpoint = String::new();
        let mut last_frame_hash: Option<[u8; 32]> = None;
        let mut last_window_title: Option<String> = None;
        let mut last_privacy = false;
        let mut last_sent_at: Option<Instant> = None;
        let mut last_err_log_at: Option<Instant> = None;
        let mut announced_streaming = false;

        loop {
            let _ = tauri::async_runtime::spawn_blocking(|| {
                std::thread::sleep(Duration::from_millis(1400))
            })
            .await;

            let Some(daemon) = app.try_state::<ProactiveDaemon>() else {
                continue;
            };
            if !daemon.is_enabled() {
                continue;
            }
            let Some(cal_sync) = app.try_state::<CalendarSync>() else {
                continue;
            };
            let Ok((endpoint, cipher)) = cal_sync.paired_device() else {
                last_endpoint.clear();
                last_frame_hash = None;
                last_window_title = None;
                last_sent_at = None;
                announced_streaming = false;
                continue;
            };

            let endpoint_str = endpoint.as_str().to_owned();
            if endpoint_str != last_endpoint {
                last_endpoint = endpoint_str;
                last_frame_hash = None;
                last_window_title = None;
                last_privacy = false;
                last_sent_at = None;
                announced_streaming = false;
            }

            let settings = app
                .state::<AppState>()
                .database
                .settings()
                .unwrap_or_default();
            let capture_res = tauri::async_runtime::spawn_blocking(move || {
                crate::capture::capture_preview_jpeg(&settings)
            })
            .await;

            let (fg, jpeg_bytes, excluded) = match capture_res {
                Ok(Ok(val)) => val,
                Ok(Err(err)) => {
                    if last_err_log_at.is_none_or(|t| t.elapsed() >= Duration::from_secs(30)) {
                        log::warn!("mirror preview capture skipped: {err}");
                        last_err_log_at = Some(Instant::now());
                    }
                    continue;
                }
                Err(_) => continue,
            };

            let keepalive_due =
                last_sent_at.is_none_or(|ts| ts.elapsed() >= Duration::from_secs(8));

            if excluded {
                if !last_privacy || keepalive_due {
                    let payload = build_mirror_heartbeat_payload(None, None, true);
                    if crate::proposal_rpc::bridge_request(
                        &client,
                        &endpoint,
                        &cipher,
                        "host_heartbeat",
                        payload,
                    )
                    .await
                    .is_ok()
                    {
                        last_privacy = true;
                        last_frame_hash = None;
                        last_sent_at = Some(Instant::now());
                    }
                }
                continue;
            }

            let digest = Sha256::digest(&jpeg_bytes);
            let mut hash_arr = [0u8; 32];
            hash_arr.copy_from_slice(&digest);

            let frame_changed = last_frame_hash.as_ref() != Some(&hash_arr) || last_privacy;
            let title_changed = last_window_title.as_deref() != Some(fg.title.as_str());

            if !frame_changed && !title_changed && !keepalive_due {
                continue;
            }

            let jpeg_len = jpeg_bytes.len();
            let payload = build_mirror_heartbeat_payload(
                if title_changed {
                    Some(fg.title.as_str())
                } else {
                    None
                },
                if frame_changed || last_sent_at.is_none() {
                    Some(jpeg_bytes.as_slice())
                } else {
                    None
                },
                false,
            );

            match crate::proposal_rpc::bridge_request(
                &client,
                &endpoint,
                &cipher,
                "host_heartbeat",
                payload,
            )
            .await
            {
                Ok(_) => {
                    if !announced_streaming {
                        log::info!(
                            "7-inch mirror streaming active -> {} ({} KB, window={})",
                            endpoint,
                            jpeg_len / 1024,
                            fg.title
                        );
                        announced_streaming = true;
                    }
                    last_frame_hash = Some(hash_arr);
                    last_window_title = Some(fg.title);
                    last_privacy = false;
                    last_sent_at = Some(Instant::now());
                }
                Err(err) => {
                    if last_err_log_at.is_none_or(|t| t.elapsed() >= Duration::from_secs(30)) {
                        log::warn!("mirror bridge host_heartbeat failed ({}): {err}", endpoint);
                        last_err_log_at = Some(Instant::now());
                    }
                    last_frame_hash = None;
                }
            }
        }
    });
}

fn sync_app_online_flag(app: &AppHandle, online: bool) {
    let app_state = app.state::<AppState>();
    let prev = app_state.online.swap(online, Ordering::SeqCst);
    if prev != online {
        let _ = app.emit("connectivity-status", json!({ "online": online }));
    }
}

async fn poll_and_execute_approved(
    app: &AppHandle,
    client: &reqwest::Client,
    board_url: &str,
) -> bool {
    let daemon = app.state::<ProactiveDaemon>();
    // 1. Check real board reachability via /api/status (always available on hardened firmware)
    let status_url = format!("{board_url}/api/status");
    let status_ok = match client.get(&status_url).send().await {
        Ok(r) if r.status().is_success() => true,
        _ => false,
    };
    if !status_ok {
        daemon.status.lock().online = false;
        sync_app_online_flag(app, false);
        return false;
    }

    {
        let mut st = daemon.status.lock();
        st.online = true;
        st.last_error.clear();
        st.last_poll_at = Local::now().format("%H:%M:%S").to_string();
    }
    sync_app_online_flag(app, true);

    // 2. Fetch proposals through the authenticated encrypted channel when paired; fall back cleanly if unpaired.
    let body: Value = if let Some(sync) = app.try_state::<crate::calendar_sync::CalendarSync>()
        && let Ok((endpoint, cipher)) = sync.paired_device()
        && let Ok(reply) =
            crate::proposal_rpc::request(client, &endpoint, &cipher, "list", json!({})).await
    {
        reply
    } else {
        return true;
    };

    let Some(proposals) = body.get("proposals").and_then(Value::as_array) else {
        return true;
    };

    for prop in proposals {
        let status = prop.get("status").and_then(Value::as_str).unwrap_or("");
        if status != "approved" {
            continue;
        }
        let pid = prop.get("id").and_then(Value::as_str).unwrap_or("");
        let action_type = prop
            .get("action_type")
            .and_then(Value::as_str)
            .unwrap_or("");
        if pid.is_empty() || daemon.has_executed(pid) {
            continue;
        }
        if !matches!(
            action_type,
            "create_calendar_event" | "copy_clipboard" | "pc_safe_mouse_demo"
        ) {
            continue;
        }
        // Only auto-execute in background when approved explicitly on board/panel.
        let payload = prop
            .get("action_payload")
            .cloned()
            .unwrap_or_else(|| json!({}));
        let app_state = app.state::<AppState>();

        let exec_res: Result<String, String> = match action_type {
            "create_calendar_event" => match parse_schedule_input(&payload) {
                Ok(input) => match app_state.database.create_proposed_schedule(&input, pid) {
                    Ok(_) => {
                        let _ = app.emit(
                            "timeline-updated",
                            json!({ "events": 1, "source": "proactive_daemon" }),
                        );
                        Ok(format!(
                            "已自动写入桌面日历：{} {} · {}",
                            input.date, input.start, input.title
                        ))
                    }
                    Err(err) => Err(format!("写入桌面日历失败：{err}")),
                },
                Err(err) => Err(err),
            },
            "copy_clipboard" => {
                let text = payload
                    .get("clipboard_text")
                    .and_then(Value::as_str)
                    .or_else(|| prop.get("summary").and_then(Value::as_str))
                    .unwrap_or("")
                    .trim();
                if text.is_empty() {
                    Err("缺少待复制文本".into())
                } else {
                    write_windows_clipboard(text)
                        .map(|_| format!("已自动复制到剪贴板（{} 字）", text.chars().count()))
                }
            }
            "pc_safe_mouse_demo" => {
                crate::run_safe_mouse_demo().map(|_| "已按授权执行安全鼠标轨迹演示".to_owned())
            }
            _ => continue,
        };

        let (ok, result_text) = match exec_res {
            Ok(msg) => {
                daemon.mark_executed(pid);
                (true, msg)
            }
            Err(err) => {
                // Mark failed so we don't spin infinitely on malformed payload
                daemon.mark_executed(pid);
                (false, err)
            }
        };

        if let Some(sync) = app.try_state::<crate::calendar_sync::CalendarSync>()
            && let Ok((endpoint, cipher)) = sync.paired_device()
        {
            let _ = crate::proposal_rpc::request(
                client,
                &endpoint,
                &cipher,
                "complete",
                json!({
                    "proposal_id": pid,
                    "ok": ok,
                    "result_text": result_text,
                }),
            )
            .await;
        }

        {
            let mut st = daemon.status.lock();
            if ok {
                st.executed_count += 1;
                st.last_action = result_text.clone();
            } else {
                st.last_error = result_text.clone();
            }
        }
        let _ = app.emit(
            "proactive-daemon-executed",
            json!({
                "proposalId": pid,
                "actionType": action_type,
                "ok": ok,
                "message": result_text,
            }),
        );
    }
    true
}

async fn sync_board_memories(app: &AppHandle, client: &reqwest::Client, board_url: &str) {
    let daemon = app.state::<ProactiveDaemon>();
    let url = format!("{board_url}/api/memory/search?limit=20");
    let resp = match client.get(&url).send().await {
        Ok(r) if r.status().is_success() => r,
        _ => return,
    };
    let body: Value = match resp.json().await {
        Ok(v) => v,
        Err(_) => return,
    };
    let Some(items) = body.get("memories").and_then(Value::as_array) else {
        return;
    };

    let app_state = app.state::<AppState>();
    let mut added = 0_u64;
    for item in items {
        let Some(mid) = item.get("id").and_then(Value::as_str) else {
            continue;
        };
        if daemon.synced_memory_ids.lock().contains(mid) {
            continue;
        }
        let raw_title = item
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("板端长期记忆")
            .trim();
        let content = item
            .get("anchored_memory")
            .and_then(Value::as_str)
            .or_else(|| item.get("summary").and_then(Value::as_str))
            .unwrap_or("")
            .trim();
        if content.len() < 6 {
            daemon.mark_memory_synced(mid);
            continue;
        }
        let cat = item
            .get("category")
            .and_then(Value::as_str)
            .unwrap_or("general");
        let input = MemoryCreateInput {
            title: format!(
                "[RDK端侧] {}",
                raw_title.chars().take(60).collect::<String>()
            ),
            content: content.to_owned(),
            memory_type: map_board_category_to_memory_type(cat).to_owned(),
            confidence: "medium".to_owned(),
            project_name: Some("RDK X5 端侧记忆".to_owned()),
            source_record_id: None,
            source_item_id: None,
        };
        if app_state.database.create_memory(&input).is_ok() {
            daemon.mark_memory_synced(mid);
            added += 1;
        }
    }
    if added > 0 {
        let mut st = daemon.status.lock();
        st.synced_memories += added;
        st.last_action = format!("已同步 {added} 条板端长期记忆");
        let _ = app.emit(
            "memories-updated",
            json!({ "added": added, "source": "rdk_local_memory" }),
        );
    }

    // Bidirectional unified memory fabric: push confirmed PC memories back to RDK X5 so voice & board agents remember them.
    if let Ok(effective) = app_state.database.list_effective_memories("", None, 40) {
        let payload_items: Vec<Value> = effective
            .into_iter()
            .filter(|m| !m.title.starts_with("[RDK端侧]"))
            .map(|m| {
                json!({
                    "id": m.id,
                    "title": m.title,
                    "content": m.preview,
                    "memory_type": m.memory_type,
                })
            })
            .collect();
        if !payload_items.is_empty() {
            let sync_url = format!("{board_url}/api/memory/sync_from_pc");
            let _ = client
                .post(&sync_url)
                .json(&json!({ "memories": payload_items }))
                .send()
                .await;
        }
    }
}

pub(crate) fn classify_observe_response(body: &Value, window_title: &str) -> (&'static str, String) {
    let reason = body
        .get("reason")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim();
    let s1 = body
        .get("system1_signals")
        .or_else(|| body.get("system1").and_then(|v| v.get("signals")));
    let s1_allow_false = body
        .get("system1")
        .and_then(|v| v.get("allow"))
        .and_then(Value::as_bool)
        == Some(false);
    let s1_reason = s1
        .and_then(|v| v.get("reason"))
        .and_then(Value::as_str)
        .or_else(|| body.get("system1").and_then(|v| v.get("reason")).and_then(Value::as_str))
        .unwrap_or("")
        .trim();
    let s1_decision = s1
        .and_then(|v| v.get("decision"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_lowercase();
    let filtered_by = body
        .get("filtered_by")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_lowercase();
    let delegated = body
        .get("delegated_to")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_lowercase();
    let skipped = body.get("skipped").and_then(Value::as_bool).unwrap_or(false);
    let is_system1_filtered = body
        .get("system1_filtered")
        .and_then(Value::as_bool)
        .unwrap_or(false)
        || s1_allow_false
        || filtered_by.contains("system1")
        || delegated.contains("system1")
        || s1.and_then(|v| v.get("passed")).and_then(Value::as_bool) == Some(false)
        || s1.and_then(|v| v.get("filtered")).and_then(Value::as_bool) == Some(true)
        || matches!(s1_decision.as_str(), "filter" | "drop" | "silent" | "block")
        || (skipped
            && (reason.to_ascii_lowercase().contains("system1")
                || reason.to_ascii_lowercase().contains("filter")));

    if is_system1_filtered {
        let detail = if !s1_reason.is_empty() {
            s1_reason
        } else if !reason.is_empty() {
            reason
        } else {
            window_title
        };
        return (
            "system1_filtered",
            format!("已被 System 1 静默过滤（节省 Token）：{detail}"),
        );
    }

    if let Some(prop) = body.get("proposal").filter(|p| !p.is_null()) {
        let ptitle = prop
            .get("title")
            .and_then(Value::as_str)
            .filter(|s| !s.trim().is_empty())
            .unwrap_or("新主动提案");
        return (
            "proposal_created",
            format!("已唤醒常驻 dsh 并生成建议：{ptitle}"),
        );
    }

    let label = if window_title.trim().is_empty() {
        "当前屏幕上下文"
    } else {
        window_title.trim()
    };
    (
        "dsh_woken",
        format!("已唤醒常驻 dsh 处理：{label}"),
    )
}

pub(crate) fn map_board_category_to_memory_type(category: &str) -> &'static str {
    match category.trim().to_ascii_lowercase().as_str() {
        "schedule" => "schedule",
        "bugfix" | "task" => "task",
        "communication" => "conversation",
        "project" | "research" => "project",
        _ => "device_observation",
    }
}

pub(crate) fn parse_schedule_input(payload: &Value) -> Result<ScheduleInput, String> {
    let title = payload
        .get("title")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("AURA 主动识别日程")
        .chars()
        .take(80)
        .collect::<String>();
    let raw = payload
        .get("start_at")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or("日程缺少明确开始时间")?;
    if let Ok(dt) = DateTime::parse_from_rfc3339(raw) {
        let local = dt.with_timezone(&Local);
        return Ok(ScheduleInput {
            date: local.format("%Y-%m-%d").to_string(),
            start: local.format("%H:%M").to_string(),
            title,
        });
    }
    for fmt in ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"] {
        if let Ok(naive) = NaiveDateTime::parse_from_str(raw, fmt) {
            return Ok(ScheduleInput {
                date: naive.format("%Y-%m-%d").to_string(),
                start: naive.format("%H:%M").to_string(),
                title,
            });
        }
    }
    Err(format!("日程时间格式无效：{raw}"))
}

fn write_windows_clipboard(text: &str) -> Result<(), String> {
    #[cfg(windows)]
    {
        use std::process::Command;
        let mut child = Command::new("cmd")
            .args(["/C", "clip"])
            .stdin(std::process::Stdio::piped())
            .spawn()
            .map_err(|e| format!("clip 启动失败: {e}"))?;
        if let Some(mut stdin) = child.stdin.take() {
            use std::io::Write;
            stdin
                .write_all(text.as_bytes())
                .map_err(|e| format!("写入剪贴板失败: {e}"))?;
        }
        let status = child.wait().map_err(|e| format!("clip 执行失败: {e}"))?;
        if status.success() {
            return Ok(());
        }
        return Err("clip 返回非零退出码".into());
    }
    #[cfg(not(windows))]
    {
        let _ = text;
        Err("仅支持 Windows 桌面端剪贴板".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_schedule_payload_and_maps_board_memory_categories() {
        let sched = parse_schedule_input(&json!({
            "title": "AURA 联调评审",
            "start_at": "2026-12-16T15:00:00+08:00"
        }))
        .unwrap();
        assert_eq!(sched.date, "2026-12-16");
        assert_eq!(sched.start, "15:00");
        assert_eq!(sched.title, "AURA 联调评审");

        assert_eq!(map_board_category_to_memory_type("schedule"), "schedule");
        assert_eq!(map_board_category_to_memory_type("bugfix"), "task");
        assert_eq!(
            map_board_category_to_memory_type("communication"),
            "conversation"
        );
        assert_eq!(
            map_board_category_to_memory_type("general"),
            "device_observation"
        );
    }

    #[test]
    fn persists_executed_and_synced_ids_across_reload() {
        let dir = tempfile::tempdir().unwrap();
        let d1 = ProactiveDaemon::open(dir.path());
        assert!(d1.is_enabled());
        assert!(d1.mark_executed("prop-100"));
        assert!(!d1.mark_executed("prop-100"));
        assert!(d1.mark_memory_synced("mem-200"));
        d1.configure(Some(false), Some("http://192.168.18.219:18080/".into()));

        let d2 = ProactiveDaemon::open(dir.path());
        assert!(!d2.is_enabled());
        assert!(d2.has_executed("prop-100"));
        assert!(d2.synced_memory_ids.lock().contains("mem-200"));
        assert_eq!(d2.snapshot().board_url, "http://192.168.18.219:18080");
    }

    #[test]
    fn classifies_system1_filter_vs_resident_dsh_wake_cleanly() {
        let (o1, m1) = classify_observe_response(
            &json!({
                "ok": true,
                "skipped": true,
                "system1_filtered": true,
                "system1_signals": { "passed": false, "reason": "静态文档无变化" }
            }),
            "VS Code",
        );
        assert_eq!(o1, "system1_filtered");
        assert!(m1.contains("System 1"));
        assert!(m1.contains("静态文档无变化"));

        let (o2, m2) = classify_observe_response(
            &json!({
                "ok": true,
                "delegated_to": "resident_dsh",
                "skipped": false,
                "reason": "delegated_to_resident_dsh"
            }),
            "微信 - 项目群",
        );
        assert_eq!(o2, "dsh_woken");
        assert!(m2.contains("已唤醒常驻 dsh"));
    }

    #[test]
    fn builds_mirror_heartbeat_payload_without_redundant_window_title() {
        let initial = build_mirror_heartbeat_payload(Some("VS Code"), Some(&[0xFF, 0xD8, 0xFF]), false);
        assert_eq!(initial["privacy_shield"], json!(false));
        assert_eq!(initial["window_title"], json!("VS Code"));
        assert_eq!(initial["preview_b64"], json!("/9j/"));

        let steady = build_mirror_heartbeat_payload(None, Some(&[0xFF, 0xD8, 0xFF]), false);
        assert_eq!(steady["privacy_shield"], json!(false));
        assert!(steady.get("window_title").is_none());
        assert_eq!(steady["preview_b64"], json!("/9j/"));

        let shielded = build_mirror_heartbeat_payload(Some("Bank"), Some(&[0xFF, 0xD8]), true);
        assert_eq!(shielded["privacy_shield"], json!(true));
        assert!(shielded.get("window_title").is_none());
        assert!(shielded.get("preview_b64").is_none());
    }
}
