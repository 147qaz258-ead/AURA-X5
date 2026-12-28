//! Desktop-side real AI model chat command (invoked when AURA-X5 hardware is offline
//! and the user has explicitly configured a real model API key in Settings -> AI Model).
use std::time::Instant;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};

use crate::{error::ApiError, provider::HttpVisionProvider, state::AppState};

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopChatHistoryItem {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopChatTodayEvent {
    pub start_time: String,
    pub title: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopAgentChatInput {
    pub message: String,
    #[serde(default)]
    pub history: Vec<DesktopChatHistoryItem>,
    #[serde(default)]
    pub today_events: Vec<DesktopChatTodayEvent>,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopAgentChatResult {
    pub reply: String,
    pub model: String,
    pub latency_ms: u64,
}

#[tauri::command]
pub async fn desktop_agent_chat(
    app: AppHandle,
    input: DesktopAgentChatInput,
) -> Result<DesktopAgentChatResult, ApiError> {
    let state = app.state::<AppState>();
    let settings = state.database.settings().map_err(ApiError::from)?;
    let api_key = state
        .crypto
        .provider_api_key()
        .map_err(ApiError::from)?
        .ok_or_else(|| {
            ApiError::from(
                "当前未连接 AURA-X5 硬件，且尚未在「设置 → AI 模型」中配置访问密钥。请先配置模型密钥或连接硬件设备。"
                    .to_string(),
            )
        })?;
    let model = settings.provider.model.clone();
    let provider =
        HttpVisionProvider::new(settings.provider, api_key.to_string()).map_err(ApiError::from)?;

    let history_pairs: Vec<(String, String)> = input
        .history
        .into_iter()
        .map(|item| (item.role, item.content))
        .collect();
    let schedule_summary = input
        .today_events
        .into_iter()
        .map(|ev| format!("- {} {}", ev.start_time, ev.title))
        .collect::<Vec<_>>()
        .join("\n");

    let started = Instant::now();
    let reply = provider
        .chat_reply(&input.message, &history_pairs, &schedule_summary)
        .await
        .map_err(ApiError::from)?;

    Ok(DesktopAgentChatResult {
        reply,
        model,
        latency_ms: started.elapsed().as_millis().max(1) as u64,
    })
}
