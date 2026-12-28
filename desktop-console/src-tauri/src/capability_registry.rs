//! Unified Desktop Capability Registry & Execution Pipeline.
//! Mirrors `packages/aura-capability-core` and `aura_x5/firmware/capability_registry.py`
//! so every PC-side proposal action flows through one registry, ExecutionGate, and audit log.
use std::collections::HashMap;

use chrono::{DateTime, Local, NaiveDateTime, Utc};
use parking_lot::Mutex;
use serde::Serialize;
use serde_json::{Value, json};
use tauri::State;

use crate::{domain::ScheduleInput, execution_gate::ExecutionGate, state::AppState};

const MAX_AUDIT_ENTRIES: usize = 256;

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopCapabilityMeta {
    pub id: &'static str,
    pub action_type: &'static str,
    pub name: &'static str,
    pub category: &'static str,
    pub risk_level: &'static str,
    pub description: &'static str,
    pub requires_grant: bool,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CapabilityAuditEntry {
    pub ts_unix: i64,
    pub proposal_id: String,
    pub capability_id: String,
    pub action_type: String,
    pub stage: String,
    pub ok: bool,
    pub message: String,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CapabilityExecutionResult {
    pub ok: bool,
    pub capability_id: String,
    pub action_type: String,
    pub message: String,
    pub data: Value,
}

pub struct DesktopCapabilityRegistry {
    metas: Vec<DesktopCapabilityMeta>,
    by_action: HashMap<&'static str, usize>,
    audit: Mutex<Vec<CapabilityAuditEntry>>,
}

impl Default for DesktopCapabilityRegistry {
    fn default() -> Self {
        Self::new()
    }
}

impl DesktopCapabilityRegistry {
    pub fn new() -> Self {
        let metas = vec![
            DesktopCapabilityMeta {
                id: "cap.calendar.create",
                action_type: "create_calendar_event",
                name: "写入正式日历",
                category: "calendar",
                risk_level: "write_local",
                description: "经后端审批凭据校验后将日程写入桌面 SQLCipher 正式日历",
                requires_grant: true,
            },
            DesktopCapabilityMeta {
                id: "cap.desktop.mouse_demo",
                action_type: "pc_safe_mouse_demo",
                name: "受控鼠标安全演示",
                category: "desktop",
                risk_level: "hardware_control",
                description: "执行无点击平滑鼠标轨迹演示并自动复位",
                requires_grant: true,
            },
            DesktopCapabilityMeta {
                id: "cap.desktop.mouse_click",
                action_type: "pc_mouse_click",
                name: "受控鼠标点击",
                category: "desktop",
                risk_level: "hardware_control",
                description: "在已批准坐标执行一次受边界保护的桌面鼠标左键点击",
                requires_grant: true,
            },
            DesktopCapabilityMeta {
                id: "cap.desktop.clipboard",
                action_type: "copy_clipboard",
                name: "复制到剪贴板",
                category: "desktop",
                risk_level: "write_local",
                description: "将已批准文本复制到本机剪贴板",
                requires_grant: true,
            },
        ];
        let by_action = metas
            .iter()
            .enumerate()
            .map(|(idx, meta)| (meta.action_type, idx))
            .collect();
        Self {
            metas,
            by_action,
            audit: Mutex::new(Vec::new()),
        }
    }

    pub fn list(&self) -> Vec<DesktopCapabilityMeta> {
        self.metas.clone()
    }

    pub fn recent_audit(&self, limit: usize) -> Vec<CapabilityAuditEntry> {
        let entries = self.audit.lock();
        let take = limit.clamp(1, MAX_AUDIT_ENTRIES);
        entries
            .iter()
            .rev()
            .take(take)
            .cloned()
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect()
    }

    fn record(
        &self,
        proposal_id: &str,
        capability_id: &str,
        action_type: &str,
        stage: &str,
        ok: bool,
        message: impl Into<String>,
    ) {
        let mut entries = self.audit.lock();
        entries.push(CapabilityAuditEntry {
            ts_unix: Utc::now().timestamp(),
            proposal_id: proposal_id.to_owned(),
            capability_id: capability_id.to_owned(),
            action_type: action_type.to_owned(),
            stage: stage.to_owned(),
            ok,
            message: message.into(),
        });
        if entries.len() > MAX_AUDIT_ENTRIES {
            let drop_count = entries.len() - MAX_AUDIT_ENTRIES;
            entries.drain(0..drop_count);
        }
    }

    pub fn lookup(&self, action_type: &str) -> Option<&DesktopCapabilityMeta> {
        self.by_action.get(action_type).map(|idx| &self.metas[*idx])
    }

    pub fn execute(
        &self,
        app_state: &AppState,
        gate: &ExecutionGate,
        proposal_id: &str,
        action_type: &str,
        payload: &Value,
        grant_token: &str,
    ) -> Result<CapabilityExecutionResult, String> {
        let Some(meta) = self.lookup(action_type) else {
            self.record(
                proposal_id,
                "unregistered",
                action_type,
                "blocked",
                false,
                "未注册的桌面能力",
            );
            return Err(format!("未注册的桌面能力: {action_type}"));
        };

        if let Err(err) = gate.consume_grant(grant_token, proposal_id, action_type, payload) {
            self.record(proposal_id, meta.id, action_type, "blocked", false, err);
            return Err(err.to_owned());
        }

        self.record(
            proposal_id,
            meta.id,
            action_type,
            "executing",
            true,
            meta.name,
        );

        let outcome = match action_type {
            "create_calendar_event" => execute_create_calendar(app_state, proposal_id, payload),
            "pc_safe_mouse_demo" => execute_safe_mouse_demo(),
            "pc_mouse_click" => execute_mouse_click(payload),
            "copy_clipboard" => execute_copy_clipboard(payload),
            _ => Err("未实现的桌面能力".into()),
        };

        match outcome {
            Ok((message, data)) => {
                self.record(
                    proposal_id,
                    meta.id,
                    action_type,
                    "verified",
                    true,
                    &message,
                );
                Ok(CapabilityExecutionResult {
                    ok: true,
                    capability_id: meta.id.to_owned(),
                    action_type: action_type.to_owned(),
                    message,
                    data,
                })
            }
            Err(err) => {
                self.record(proposal_id, meta.id, action_type, "failed", false, &err);
                Err(err)
            }
        }
    }
}

fn parse_schedule_input(payload: &Value) -> Result<ScheduleInput, String> {
    let title = payload
        .get("title")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or("缺少有效的日程标题")?
        .to_owned();
    if let (Some(date), Some(start)) = (
        payload.get("date").and_then(Value::as_str).map(str::trim),
        payload.get("start").and_then(Value::as_str).map(str::trim),
    ) && !date.is_empty()
        && !start.is_empty()
    {
        return Ok(ScheduleInput {
            date: date.to_owned(),
            start: start.to_owned(),
            title,
        });
    }
    let raw = payload
        .get("start_at")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or("缺少有效的日程日期或时间")?;
    if let Ok(dt) = DateTime::parse_from_rfc3339(raw) {
        let local = dt.with_timezone(&Local);
        return Ok(ScheduleInput {
            date: local.format("%Y-%m-%d").to_string(),
            start: local.format("%H:%M").to_string(),
            title,
        });
    }
    for fmt in ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"] {
        if let Ok(naive) = NaiveDateTime::parse_from_str(raw, fmt) {
            return Ok(ScheduleInput {
                date: naive.format("%Y-%m-%d").to_string(),
                start: naive.format("%H:%M").to_string(),
                title,
            });
        }
    }
    Err("日程时间格式无效".into())
}

fn execute_create_calendar(
    app_state: &AppState,
    proposal_id: &str,
    payload: &Value,
) -> Result<(String, Value), String> {
    let input = parse_schedule_input(payload)?;
    let event = app_state
        .database
        .create_proposed_schedule(&input, proposal_id)
        .map_err(|e| e.to_string())?;
    let msg = format!(
        "日程已保存，{} {} · {}",
        input.date, input.start, input.title
    );
    Ok((
        msg,
        json!({ "event_id": event.id, "date": input.date, "start": input.start }),
    ))
}

fn execute_safe_mouse_demo() -> Result<(String, Value), String> {
    let data = crate::run_safe_mouse_demo()?;
    let msg = data
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or("原生鼠标演示成功")
        .to_owned();
    Ok((msg, data))
}

fn execute_mouse_click(payload: &Value) -> Result<(String, Value), String> {
    let x = payload
        .get("x")
        .and_then(Value::as_i64)
        .and_then(|v| i32::try_from(v).ok())
        .ok_or("缺少有效点击横坐标 x")?;
    let y = payload
        .get("y")
        .and_then(Value::as_i64)
        .and_then(|v| i32::try_from(v).ok())
        .ok_or("缺少有效点击纵坐标 y")?;
    let data = crate::run_mouse_click_at(x, y)?;
    Ok((format!("已执行点击 ({x}, {y})"), data))
}

fn execute_copy_clipboard(payload: &Value) -> Result<(String, Value), String> {
    let text = payload
        .get("clipboard_text")
        .and_then(Value::as_str)
        .or_else(|| payload.get("text").and_then(Value::as_str))
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or("缺少待复制的剪贴板内容")?;
    let msg = format!("已授权复制 {} 字到剪贴板", text.chars().count());
    Ok((msg, json!({ "clipboard_text": text })))
}

#[tauri::command]
pub fn list_registered_capabilities(
    registry: State<'_, DesktopCapabilityRegistry>,
) -> Vec<DesktopCapabilityMeta> {
    registry.list()
}

#[tauri::command]
pub fn list_capability_audit_log(
    registry: State<'_, DesktopCapabilityRegistry>,
    limit: Option<usize>,
) -> Vec<CapabilityAuditEntry> {
    registry.recent_audit(limit.unwrap_or(30))
}

#[tauri::command]
pub fn execute_registered_capability(
    registry: State<'_, DesktopCapabilityRegistry>,
    app_state: State<'_, AppState>,
    gate: State<'_, ExecutionGate>,
    proposal_id: String,
    action_type: String,
    payload: Value,
    grant_token: String,
) -> Result<CapabilityExecutionResult, String> {
    registry.execute(
        &app_state,
        &gate,
        &proposal_id,
        &action_type,
        &payload,
        &grant_token,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{crypto::CryptoStore, test_support::TestDatabase};

    #[test]
    fn desktop_registry_enforces_grants_writes_calendar_and_records_audit() {
        let fixture = TestDatabase::new();
        let db = crate::db::Database::open(
            &fixture.directory.path().join("timeline-test.db"),
            &"11".repeat(32),
        )
        .unwrap();
        let state = AppState::new(
            db,
            CryptoStore::ephemeral_for_test(),
            fixture.directory.path().to_path_buf(),
        );
        let gate = ExecutionGate::default();
        let registry = DesktopCapabilityRegistry::new();

        assert_eq!(registry.list().len(), 4);

        let payload = json!({
            "title": "能力注册中心验收",
            "start_at": "2026-12-16T15:30"
        });
        // Missing grant is blocked and audited
        assert!(
            registry
                .execute(
                    &state,
                    &gate,
                    "prop-reg-1",
                    "create_calendar_event",
                    &payload,
                    ""
                )
                .is_err()
        );
        // Valid grant succeeds once and writes official SQLCipher schedule
        let token = gate
            .issue_or_reuse(
                "http://127.0.0.1:18080/",
                "prop-reg-1",
                "create_calendar_event",
                &payload,
            )
            .unwrap();
        let res = registry
            .execute(
                &state,
                &gate,
                "prop-reg-1",
                "create_calendar_event",
                &payload,
                &token,
            )
            .unwrap();
        assert!(res.ok);
        assert_eq!(res.capability_id, "cap.calendar.create");

        // Replay is blocked
        assert!(
            registry
                .execute(
                    &state,
                    &gate,
                    "prop-reg-1",
                    "create_calendar_event",
                    &payload,
                    &token,
                )
                .is_err()
        );

        let audit = registry.recent_audit(10);
        assert!(audit.iter().any(|e| e.stage == "blocked"));
        assert!(audit.iter().any(|e| e.stage == "executing"));
        assert!(audit.iter().any(|e| e.stage == "verified"));
    }
}
