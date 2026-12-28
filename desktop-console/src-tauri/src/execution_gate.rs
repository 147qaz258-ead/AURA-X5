//! Single-use backend execution grants bound to paired-device approval receipts.
//! Desktop high-risk actions must never trust a frontend boolean `approved` flag.
use std::{
    collections::HashMap,
    path::PathBuf,
    time::{Duration, Instant},
};

use chrono::{DateTime, Local, NaiveDateTime, Utc};
use parking_lot::Mutex;
use rand::{RngCore, rngs::OsRng};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::domain::ScheduleInput;

pub(crate) const PC_GRANT_ACTIONS: &[&str] = &[
    "create_calendar_event",
    "pc_safe_mouse_demo",
    "pc_mouse_click",
    "copy_clipboard",
];

const GRANT_TTL: Duration = Duration::from_secs(300);
const CONSUMED_RETENTION_SECS: i64 = 7 * 24 * 3600;
const MAX_ACTIVE_GRANTS: usize = 256;
const MAX_CONSUMED_KEYS: usize = 512;
const MAX_PENDING_RECEIPTS: usize = 64;

#[derive(Clone, Debug)]
struct GrantRecord {
    endpoint: String,
    proposal_id: String,
    action_type: String,
    fingerprint: String,
    issued_at: Instant,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct ConsumedRecord {
    action_type: String,
    fingerprint: String,
    consumed_at_unix: i64,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct PendingReceipt {
    pub endpoint: String,
    pub proposal_id: String,
    pub ok: bool,
    pub result_text: String,
    pub recorded_at_unix: i64,
}

#[derive(Default, Serialize, Deserialize)]
struct PersistedGateState {
    consumed: HashMap<String, ConsumedRecord>,
    pending_receipts: Vec<PendingReceipt>,
}

#[derive(Default)]
struct GateStore {
    by_token: HashMap<String, GrantRecord>,
    consumed: HashMap<String, ConsumedRecord>,
    pending_receipts: Vec<PendingReceipt>,
}

#[derive(Default)]
pub struct ExecutionGate {
    state_path: Option<PathBuf>,
    store: Mutex<GateStore>,
}

fn consumed_key(endpoint: &str, proposal_id: &str) -> String {
    format!("{endpoint}|{proposal_id}")
}

impl ExecutionGate {
    pub fn open(state_path: PathBuf) -> Self {
        let mut store = GateStore::default();
        if let Ok(raw) = std::fs::read(&state_path)
            && let Ok(persisted) = serde_json::from_slice::<PersistedGateState>(&raw)
        {
            store.consumed = persisted.consumed;
            store.pending_receipts = persisted.pending_receipts;
            purge_expired(&mut store, Instant::now(), Utc::now().timestamp());
        }
        Self {
            state_path: Some(state_path),
            store: Mutex::new(store),
        }
    }

    fn persist_locked(&self, store: &GateStore) {
        let Some(path) = &self.state_path else {
            return;
        };
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let payload = PersistedGateState {
            consumed: store.consumed.clone(),
            pending_receipts: store.pending_receipts.clone(),
        };
        let Ok(bytes) = serde_json::to_vec_pretty(&payload) else {
            return;
        };
        let tmp = path.with_extension("json.tmp");
        if std::fs::write(&tmp, bytes).is_ok() {
            let _ = std::fs::rename(&tmp, path);
        }
    }

    pub fn record_pending_receipt(
        &self,
        endpoint: &str,
        proposal_id: &str,
        ok: bool,
        result_text: String,
    ) {
        let mut store = self.store.lock();
        store
            .pending_receipts
            .retain(|r| !(r.endpoint == endpoint && r.proposal_id == proposal_id));
        if store.pending_receipts.len() >= MAX_PENDING_RECEIPTS {
            store.pending_receipts.remove(0);
        }
        store.pending_receipts.push(PendingReceipt {
            endpoint: endpoint.to_owned(),
            proposal_id: proposal_id.to_owned(),
            ok,
            result_text,
            recorded_at_unix: Utc::now().timestamp(),
        });
        self.persist_locked(&store);
    }

    pub fn pending_receipts_for(&self, endpoint: &str) -> Vec<PendingReceipt> {
        let store = self.store.lock();
        store
            .pending_receipts
            .iter()
            .filter(|r| r.endpoint == endpoint)
            .cloned()
            .collect()
    }

    pub fn clear_pending_receipt(&self, endpoint: &str, proposal_id: &str) {
        let mut store = self.store.lock();
        let before = store.pending_receipts.len();
        store
            .pending_receipts
            .retain(|r| !(r.endpoint == endpoint && r.proposal_id == proposal_id));
        if store.pending_receipts.len() != before {
            self.persist_locked(&store);
        }
    }

    pub fn decorate_proposal_response(&self, endpoint: &str, op: &str, response: &mut Value) {
        if !response.get("ok").and_then(Value::as_bool).unwrap_or(false) {
            return;
        }
        match op {
            "decision" => {
                if let Some(proposal) = response.get_mut("proposal") {
                    self.decorate_one(endpoint, proposal);
                }
            }
            "list" => {
                if let Some(list) = response.get_mut("proposals").and_then(Value::as_array_mut) {
                    for proposal in list {
                        self.decorate_one(endpoint, proposal);
                    }
                }
            }
            "complete" => {
                if let Some(pid) = response
                    .get("proposal")
                    .and_then(|p| p.get("id"))
                    .and_then(Value::as_str)
                {
                    self.revoke(endpoint, pid);
                    self.clear_pending_receipt(endpoint, pid);
                }
            }
            _ => {}
        }
    }

    fn decorate_one(&self, endpoint: &str, proposal: &mut Value) {
        let Some(obj) = proposal.as_object_mut() else {
            return;
        };
        let Some(id) = obj.get("id").and_then(Value::as_str).map(str::to_owned) else {
            return;
        };
        let Some(status) = obj.get("status").and_then(Value::as_str) else {
            return;
        };
        let Some(action_type) = obj
            .get("action_type")
            .and_then(Value::as_str)
            .map(str::to_owned)
        else {
            return;
        };
        if status != "approved" {
            if matches!(status, "executed" | "failed" | "rejected") {
                self.revoke(endpoint, &id);
                self.clear_pending_receipt(endpoint, &id);
            }
            obj.remove("execution_grant");
            return;
        }
        if !PC_GRANT_ACTIONS.contains(&action_type.as_str()) {
            obj.remove("execution_grant");
            return;
        }
        let payload = obj
            .get("action_payload")
            .cloned()
            .unwrap_or_else(|| Value::Object(Default::default()));
        if let Some(token) = self.issue_or_reuse(endpoint, &id, &action_type, &payload) {
            obj.insert("execution_grant".into(), Value::String(token));
        } else {
            obj.remove("execution_grant");
        }
    }

    pub fn issue_or_reuse(
        &self,
        endpoint: &str,
        proposal_id: &str,
        action_type: &str,
        payload: &Value,
    ) -> Option<String> {
        if !PC_GRANT_ACTIONS.contains(&action_type) || proposal_id.trim().is_empty() {
            return None;
        }
        let fingerprint = payload_fingerprint(action_type, payload)?;
        let now = Instant::now();
        let now_unix = Utc::now().timestamp();
        let mut store = self.store.lock();
        purge_expired(&mut store, now, now_unix);
        let key = consumed_key(endpoint, proposal_id);
        if store.consumed.contains_key(&key) {
            return None;
        }
        if let Some((token, _)) = store.by_token.iter().find(|(_, record)| {
            record.endpoint == endpoint
                && record.proposal_id == proposal_id
                && record.action_type == action_type
                && record.fingerprint == fingerprint
        }) {
            return Some(token.clone());
        }
        store.by_token.retain(|_, record| {
            !(record.endpoint == endpoint && record.proposal_id == proposal_id)
        });
        if store.by_token.len() >= MAX_ACTIVE_GRANTS {
            let oldest = store
                .by_token
                .iter()
                .min_by_key(|(_, record)| record.issued_at)
                .map(|(k, _)| k.clone());
            if let Some(k) = oldest {
                store.by_token.remove(&k);
            }
        }
        let mut bytes = [0_u8; 24];
        OsRng.fill_bytes(&mut bytes);
        let token = hex::encode(bytes);
        store.by_token.insert(
            token.clone(),
            GrantRecord {
                endpoint: endpoint.to_owned(),
                proposal_id: proposal_id.to_owned(),
                action_type: action_type.to_owned(),
                fingerprint,
                issued_at: now,
            },
        );
        Some(token)
    }

    pub fn revoke(&self, endpoint: &str, proposal_id: &str) {
        let mut store = self.store.lock();
        store.by_token.retain(|_, record| {
            !(record.endpoint == endpoint && record.proposal_id == proposal_id)
        });
    }

    pub fn consume_grant(
        &self,
        grant_token: &str,
        proposal_id: &str,
        expected_action_type: &str,
        payload: &Value,
    ) -> Result<(), &'static str> {
        let token = grant_token.trim();
        if token.is_empty() {
            return Err("缺少有效的后端执行凭据，请先经配对设备审批");
        }
        let expected_fp =
            payload_fingerprint(expected_action_type, payload).ok_or("执行参数格式无效")?;
        let now = Instant::now();
        let now_unix = Utc::now().timestamp();
        let mut store = self.store.lock();
        purge_expired(&mut store, now, now_unix);
        let Some(record) = store.by_token.get(token).cloned() else {
            return Err("执行凭据无效、已使用或已过期，请重新审批");
        };
        if record.proposal_id != proposal_id || record.action_type != expected_action_type {
            return Err("执行凭据与当前提案不匹配");
        }
        if record.fingerprint != expected_fp {
            return Err("执行参数与已批准提案不一致，已拦截执行");
        }
        store.by_token.remove(token);
        if store.consumed.len() >= MAX_CONSUMED_KEYS {
            if let Some(oldest_key) = store
                .consumed
                .iter()
                .min_by_key(|(_, rec)| rec.consumed_at_unix)
                .map(|(k, _)| k.clone())
            {
                store.consumed.remove(&oldest_key);
            }
        }
        store.consumed.insert(
            consumed_key(&record.endpoint, &record.proposal_id),
            ConsumedRecord {
                action_type: record.action_type,
                fingerprint: record.fingerprint,
                consumed_at_unix: now_unix,
            },
        );
        self.persist_locked(&store);
        Ok(())
    }

    pub fn consume_schedule_grant(
        &self,
        grant_token: &str,
        proposal_id: &str,
        input: &ScheduleInput,
    ) -> Result<(), &'static str> {
        let payload = serde_json::json!({
            "title": input.title.trim(),
            "date": input.date.trim(),
            "start": input.start.trim(),
        });
        self.consume_grant(grant_token, proposal_id, "create_calendar_event", &payload)
    }
}

fn purge_expired(store: &mut GateStore, now: Instant, now_unix: i64) {
    store
        .by_token
        .retain(|_, record| now.saturating_duration_since(record.issued_at) <= GRANT_TTL);
    store
        .consumed
        .retain(|_, rec| now_unix.saturating_sub(rec.consumed_at_unix) <= CONSUMED_RETENTION_SECS);
    store
        .pending_receipts
        .retain(|r| now_unix.saturating_sub(r.recorded_at_unix) <= CONSUMED_RETENTION_SECS);
}

fn hash_canonical(kind: &str, canonical: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(kind.as_bytes());
    hasher.update(b":");
    hasher.update(canonical.as_bytes());
    hex::encode(hasher.finalize())
}

fn parse_calendar_fields(payload: &Value) -> Option<(String, String, String)> {
    let title = payload
        .get("title")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())?;
    if let (Some(date), Some(start)) = (
        payload.get("date").and_then(Value::as_str).map(str::trim),
        payload.get("start").and_then(Value::as_str).map(str::trim),
    ) && !date.is_empty()
        && !start.is_empty()
    {
        return Some((date.to_owned(), start.to_owned(), title.to_owned()));
    }
    let raw = payload
        .get("start_at")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())?;
    if let Ok(dt) = DateTime::parse_from_rfc3339(raw) {
        let local = dt.with_timezone(&Local);
        return Some((
            local.format("%Y-%m-%d").to_string(),
            local.format("%H:%M").to_string(),
            title.to_owned(),
        ));
    }
    for fmt in ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"] {
        if let Ok(naive) = NaiveDateTime::parse_from_str(raw, fmt) {
            return Some((
                naive.format("%Y-%m-%d").to_string(),
                naive.format("%H:%M").to_string(),
                title.to_owned(),
            ));
        }
    }
    None
}

pub(crate) fn payload_fingerprint(action_type: &str, payload: &Value) -> Option<String> {
    match action_type {
        "create_calendar_event" => {
            let (date, start, title) = parse_calendar_fields(payload)?;
            Some(hash_canonical(
                "create_calendar_event",
                &format!("{date}|{start}|{title}"),
            ))
        }
        "pc_mouse_click" => {
            let x = payload.get("x").and_then(Value::as_i64)?;
            let y = payload.get("y").and_then(Value::as_i64)?;
            Some(hash_canonical("pc_mouse_click", &format!("{x},{y}")))
        }
        "pc_safe_mouse_demo" => {
            let reason = payload
                .get("reason")
                .and_then(Value::as_str)
                .map(str::trim)
                .unwrap_or("");
            Some(hash_canonical("pc_safe_mouse_demo", reason))
        }
        "copy_clipboard" => {
            let text = payload
                .get("clipboard_text")
                .and_then(Value::as_str)
                .or_else(|| payload.get("text").and_then(Value::as_str))
                .map(str::trim)
                .filter(|s| !s.is_empty())?;
            Some(hash_canonical("copy_clipboard", text))
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn grants_are_single_use_and_bound_to_exact_parameters() {
        let gate = ExecutionGate::default();
        let endpoint = "http://127.0.0.1:18080/";
        let mut resp = json!({
            "ok": true,
            "proposal": {
                "id": "prop-click-1",
                "status": "approved",
                "action_type": "pc_mouse_click",
                "action_payload": { "x": 320, "y": 480 }
            }
        });
        gate.decorate_proposal_response(endpoint, "decision", &mut resp);
        let token = resp["proposal"]["execution_grant"]
            .as_str()
            .expect("grant issued")
            .to_owned();

        assert!(
            gate.consume_grant(
                &token,
                "prop-click-1",
                "pc_mouse_click",
                &json!({"x": 321, "y": 480})
            )
            .is_err()
        );
        assert!(
            gate.consume_grant(
                &token,
                "prop-click-1",
                "pc_safe_mouse_demo",
                &json!({"reason": ""})
            )
            .is_err()
        );
        assert!(
            gate.consume_grant(
                &token,
                "prop-click-1",
                "pc_mouse_click",
                &json!({"x": 320, "y": 480})
            )
            .is_ok()
        );
        assert!(
            gate.consume_grant(
                &token,
                "prop-click-1",
                "pc_mouse_click",
                &json!({"x": 320, "y": 480})
            )
            .is_err()
        );
        let mut list_resp = json!({
            "ok": true,
            "proposals": [
                {
                    "id": "prop-click-1",
                    "status": "approved",
                    "action_type": "pc_mouse_click",
                    "action_payload": { "x": 320, "y": 480 }
                }
            ]
        });
        gate.decorate_proposal_response(endpoint, "list", &mut list_resp);
        assert!(list_resp["proposals"][0].get("execution_grant").is_none());
    }

    #[test]
    fn calendar_grant_matches_normalized_schedule_input() {
        let gate = ExecutionGate::default();
        let token = gate
            .issue_or_reuse(
                "http://127.0.0.1:18080/",
                "prop-cal-1",
                "create_calendar_event",
                &json!({ "title": "  方案评审  ", "start_at": "2026-12-15T15:30" }),
            )
            .expect("calendar grant");
        let tampered = ScheduleInput {
            date: "2026-12-15".into(),
            start: "16:00".into(),
            title: "方案评审".into(),
        };
        assert!(
            gate.consume_schedule_grant(&token, "prop-cal-1", &tampered)
                .is_err()
        );
        let exact = ScheduleInput {
            date: "2026-12-15".into(),
            start: "15:30".into(),
            title: "方案评审".into(),
        };
        assert!(
            gate.consume_schedule_grant(&token, "prop-cal-1", &exact)
                .is_ok()
        );
    }

    #[test]
    fn persisted_consumed_grants_and_pending_receipts_survive_restart() {
        let dir = tempfile::tempdir().unwrap();
        let state_file = dir.path().join("execution-gate-state.json");
        let endpoint = "http://127.0.0.1:18080/";

        {
            let gate = ExecutionGate::open(state_file.clone());
            let token = gate
                .issue_or_reuse(
                    endpoint,
                    "prop-restart-1",
                    "copy_clipboard",
                    &json!({ "clipboard_text": "git status" }),
                )
                .expect("issued");
            gate.consume_grant(
                &token,
                "prop-restart-1",
                "copy_clipboard",
                &json!({ "clipboard_text": "git status" }),
            )
            .unwrap();
            gate.record_pending_receipt(endpoint, "prop-restart-1", true, "已复制".into());
        }

        let reopened = ExecutionGate::open(state_file);
        assert!(
            reopened
                .issue_or_reuse(
                    endpoint,
                    "prop-restart-1",
                    "copy_clipboard",
                    &json!({ "clipboard_text": "git status" }),
                )
                .is_none()
        );
        let pending = reopened.pending_receipts_for(endpoint);
        assert_eq!(pending.len(), 1);
        assert_eq!(pending[0].proposal_id, "prop-restart-1");
        reopened.clear_pending_receipt(endpoint, "prop-restart-1");
        assert!(reopened.pending_receipts_for(endpoint).is_empty());
    }
}
