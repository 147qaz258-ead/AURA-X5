//! Only the paired endpoint can receive desktop context or acknowledge a decision.
use crate::{
    calendar_sync::{CalendarSync, get_challenge},
    execution_gate::ExecutionGate,
};
use aes_gcm::{
    Aes256Gcm, Nonce,
    aead::{Aead, Payload},
};
use rand::{RngCore, rngs::OsRng};
use serde_json::{Value, json};

pub(crate) const PROPOSAL_OPS: &[&str] = &["list", "observe", "edit", "decision", "complete"];

#[tauri::command]
pub async fn paired_proposal(
    state: tauri::State<'_, CalendarSync>,
    gate: tauri::State<'_, ExecutionGate>,
    app: tauri::State<'_, crate::state::AppState>,
    base_url: String,
    op: String,
    args: Value,
) -> Result<Value, &'static str> {
    if !PROPOSAL_OPS.contains(&op.as_str()) {
        return Err("不支持的提案操作");
    }
    if op == "observe"
        && args["source"] == "auto_watch"
        && app
            .recording_paused
            .load(std::sync::atomic::Ordering::SeqCst)
    {
        return Err("已暂停自动观察");
    }
    let (endpoint, cipher) = state.paired_device()?;
    if reqwest::Url::parse(&base_url).ok().as_ref() != Some(&endpoint) {
        return Err("当前设备与日历配对地址不一致");
    }
    let client = state.http_client()?;
    if op == "list" {
        flush_pending_receipts(client, &endpoint, &cipher, &gate).await;
    }
    let result = request(client, &endpoint, &cipher, &op, args.clone()).await;
    match result {
        Ok(mut reply) => {
            gate.decorate_proposal_response(endpoint.as_str(), &op, &mut reply);
            Ok(reply)
        }
        Err(err) => {
            if op == "complete"
                && let (Some(pid), Some(ok)) = (
                    args.get("proposal_id").and_then(Value::as_str),
                    args.get("ok").and_then(Value::as_bool),
                )
            {
                let text = args
                    .get("result_text")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_owned();
                gate.record_pending_receipt(endpoint.as_str(), pid, ok, text);
            }
            Err(err)
        }
    }
}

async fn flush_pending_receipts(
    client: &reqwest::Client,
    endpoint: &reqwest::Url,
    cipher: &Aes256Gcm,
    gate: &ExecutionGate,
) {
    for item in gate.pending_receipts_for(endpoint.as_str()) {
        let payload = json!({
            "proposal_id": item.proposal_id,
            "ok": item.ok,
            "result_text": item.result_text,
        });
        if let Ok(reply) = request(client, endpoint, cipher, "complete", payload).await {
            let terminal = reply.get("ok").and_then(Value::as_bool).unwrap_or(false)
                || matches!(
                    reply.get("error").and_then(Value::as_str),
                    Some("proposal_not_approved" | "proposal_not_found")
                );
            if terminal {
                gate.clear_pending_receipt(endpoint.as_str(), &item.proposal_id);
            }
        }
    }
}

pub(crate) async fn request(
    client: &reqwest::Client,
    endpoint: &reqwest::Url,
    cipher: &Aes256Gcm,
    op: &str,
    args: Value,
) -> Result<Value, &'static str> {
    let (challenge, _) = get_challenge(client, endpoint).await?;
    let url = endpoint
        .join("api/proactive")
        .map_err(|_| "配对地址格式有误")?;
    let payload = serde_json::to_vec(&json!({
        "op": op, "args": args, "challenge": challenge,
        "sent_at": chrono::Utc::now().timestamp_millis()
    }))
    .map_err(|_| "提案格式有误")?;
    if payload.len() + 28 > 65536 {
        return Err("提案内容过长");
    }
    let mut nonce = [0; 12];
    OsRng.fill_bytes(&mut nonce);
    let mut body = nonce.to_vec();
    body.extend(
        cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &payload,
                    aad: b"aura-proposal-request/1",
                },
            )
            .map_err(|_| "提案加密失败")?,
    );
    let response = client
        .post(url)
        .header(reqwest::header::CONTENT_TYPE, "application/octet-stream")
        .body(body)
        .send()
        .await
        .map_err(|_| "配对设备不可达")?
        .error_for_status()
        .map_err(|_| "板端提案接口不可用")?;
    let size = response.content_length().ok_or("缺少回执长度")?;
    if !(40..=2 * 1024 * 1024).contains(&size) {
        return Err("提案回执过大或不完整");
    }
    let reply = response.bytes().await.map_err(|_| "读取提案回执失败")?;
    if reply.len() as u64 != size {
        return Err("提案回执不完整");
    }
    let data = cipher
        .decrypt(
            Nonce::from_slice(&reply[..12]),
            Payload {
                msg: &reply[12..],
                aad: b"aura-proposal-reply/1",
            },
        )
        .map_err(|_| "提案回执校验失败")?;
    let json = data.strip_prefix(&nonce).ok_or("提案回执与请求不匹配")?;
    serde_json::from_slice(json).map_err(|_| "无法读取提案回执")
}

/// Authenticated encrypted RPC over `/api/bridge` (AES-256-GCM with `aura-bridge-request/1` AAD).
pub(crate) async fn bridge_request(
    client: &reqwest::Client,
    endpoint: &reqwest::Url,
    cipher: &Aes256Gcm,
    op: &str,
    payload_obj: Value,
) -> Result<Value, &'static str> {
    let (challenge, _) = get_challenge(client, endpoint).await?;
    let url = endpoint
        .join("api/bridge")
        .map_err(|_| "配对地址格式有误")?;
    let payload = serde_json::to_vec(&json!({
        "op": op,
        "payload": payload_obj,
        "challenge": challenge,
        "sent_at": chrono::Utc::now().timestamp_millis(),
    }))
    .map_err(|_| "桥接数据格式有误")?;
    if payload.len() + 28 > 2 * 1024 * 1024 {
        return Err("桥接数据包超过 2 MiB 上限");
    }
    let mut nonce = [0u8; 12];
    OsRng.fill_bytes(&mut nonce);
    let mut body = nonce.to_vec();
    body.extend(
        cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &payload,
                    aad: b"aura-bridge-request/1",
                },
            )
            .map_err(|_| "桥接加密失败")?,
    );
    let response = client
        .post(url)
        .header(reqwest::header::CONTENT_TYPE, "application/octet-stream")
        .body(body)
        .send()
        .await
        .map_err(|_| "配对设备不可达")?
        .error_for_status()
        .map_err(|_| "板端桥接接口不可用")?;
    let reply = response.bytes().await.map_err(|_| "读取桥接回执失败")?;
    if reply.len() < 40 || reply.len() > 2 * 1024 * 1024 {
        return Err("桥接回执长度异常");
    }
    let data = cipher
        .decrypt(
            Nonce::from_slice(&reply[..12]),
            Payload {
                msg: &reply[12..],
                aad: b"aura-bridge-reply/1",
            },
        )
        .map_err(|_| "桥接回执校验失败")?;
    let json = data.strip_prefix(&nonce).ok_or("桥接回执与请求不匹配")?;
    serde_json::from_slice(json).map_err(|_| "无法读取桥接回执")
}
