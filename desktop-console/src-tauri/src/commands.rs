//! Core desktop bootstrap, official calendar/timeline commands, settings, and lifecycle.
use std::{collections::HashMap, sync::atomic::Ordering};

use base64::{Engine, engine::general_purpose::STANDARD};
use chrono::Local;
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_autostart::ManagerExt;

use crate::{
    analysis,
    domain::{
        AppSettings, BootstrapPayload, DayRecord, EventDetail, ManualNoteInput, MonthRecord,
        ProviderCapabilities, ProviderInput, ScheduleInput, ScreenMemoryProgress, SearchResult,
        TimelineEvent,
    },
    error::{ApiError, AppError},
    provider::{HttpVisionProvider, validate_provider_settings},
    state::AppState,
};

type CommandResult<T> = Result<T, ApiError>;

#[tauri::command]
pub fn bootstrap(state: State<'_, AppState>) -> CommandResult<BootstrapPayload> {
    let settings = state.database.settings().map_err(ApiError::from)?;
    Ok(BootstrapPayload {
        today: Local::now().date_naive().format("%Y-%m-%d").to_string(),
        online: state.online.load(Ordering::SeqCst),
        wallpaper_attached: state.wallpaper_attached.load(Ordering::SeqCst),
        capture_status: if settings.recording_paused {
            "paused".into()
        } else {
            "active".into()
        },
        settings,
    })
}

#[tauri::command]
pub fn screen_memory_progress(state: State<'_, AppState>) -> CommandResult<ScreenMemoryProgress> {
    state
        .database
        .screen_memory_progress()
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn get_month(state: State<'_, AppState>, year: i32, month: u32) -> CommandResult<MonthRecord> {
    state
        .database
        .get_month(year, month)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn get_day(state: State<'_, AppState>, date: String) -> CommandResult<DayRecord> {
    state.database.get_day(&date).map_err(ApiError::from)
}

#[tauri::command]
pub fn get_event(state: State<'_, AppState>, id: String) -> CommandResult<EventDetail> {
    state.database.get_event(&id).map_err(ApiError::from)
}

#[tauri::command]
pub fn get_evidence_image(state: State<'_, AppState>, id: String) -> CommandResult<String> {
    let evidence = state.database.get_evidence(&id).map_err(ApiError::from)?;
    if evidence.evidence_type != "screenshot" || !evidence.available {
        return Err("该证据没有可查看的截图原图".into());
    }
    let path = evidence
        .locator
        .ok_or_else(|| "截图已按保留策略删除".to_string())?;
    let bytes = state
        .crypto
        .decrypt_file(&std::path::PathBuf::from(path))
        .map_err(ApiError::from)?;
    Ok(format!("data:image/webp;base64,{}", STANDARD.encode(bytes)))
}

#[tauri::command]
pub fn search_events(
    state: State<'_, AppState>,
    query: String,
) -> CommandResult<Vec<SearchResult>> {
    state.database.search(&query).map_err(ApiError::from)
}

#[tauri::command]
pub async fn semantic_search(app: AppHandle, query: String) -> CommandResult<Vec<SearchResult>> {
    let state = app.state::<AppState>();
    let mut candidates = state.database.search(&query).map_err(ApiError::from)?;
    candidates.truncate(40);
    if candidates.len() < 40 {
        for candidate in state
            .database
            .semantic_search_candidates(40)
            .map_err(ApiError::from)?
        {
            if candidates
                .iter()
                .all(|existing| existing.event_id != candidate.event_id)
            {
                candidates.push(candidate);
                if candidates.len() == 40 {
                    break;
                }
            }
        }
    }
    if candidates.is_empty() {
        return Ok(Vec::new());
    }
    let settings = state.database.settings().map_err(ApiError::from)?;
    let api_key = state
        .crypto
        .provider_api_key()
        .map_err(ApiError::from)?
        .ok_or_else(|| "尚未配置模型 API Key".to_string())?;
    let provider =
        HttpVisionProvider::new(settings.provider, api_key.to_string()).map_err(ApiError::from)?;
    let ranked = provider.semantic_search(&query, &candidates).await;
    match ranked {
        Ok(ids) => {
            publish_online_status(&app, &state, true);
            let mut candidates = candidates
                .into_iter()
                .map(|candidate| (candidate.event_id.clone(), candidate))
                .collect::<HashMap<_, _>>();
            Ok(ids
                .into_iter()
                .filter_map(|id| candidates.remove(&id))
                .collect())
        }
        Err(error) => {
            match &error {
                AppError::ProviderNetwork(_) => publish_online_status(&app, &state, false),
                AppError::ProviderAuthorization => {
                    publish_online_status(&app, &state, true);
                    let _ = app.emit(
                        "analysis-status",
                        serde_json::json!({"status":"permission_required","message":error.to_string()}),
                    );
                }
                AppError::Provider(_) | AppError::Json(_) => {
                    publish_online_status(&app, &state, true)
                }
                _ => {}
            }
            Err(ApiError::from(error))
        }
    }
}

fn publish_online_status(app: &AppHandle, state: &AppState, online: bool) {
    let previous = state.online.swap(online, Ordering::SeqCst);
    if previous != online {
        let _ = app.emit("connectivity-status", serde_json::json!({"online":online}));
    }
}

#[tauri::command]
pub fn create_manual_note(
    state: State<'_, AppState>,
    input: ManualNoteInput,
) -> CommandResult<TimelineEvent> {
    state
        .database
        .create_manual_note(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn create_schedule(
    state: State<'_, AppState>,
    gate: State<'_, crate::execution_gate::ExecutionGate>,
    input: ScheduleInput,
    proposal_id: Option<String>,
    grant_token: Option<String>,
) -> CommandResult<TimelineEvent> {
    match proposal_id {
        Some(id) => {
            let token = grant_token.as_deref().unwrap_or("");
            gate.consume_schedule_grant(token, &id, &input)
                .map_err(|msg| ApiError::from(crate::error::AppError::Validation(msg.into())))?;
            state.database.create_proposed_schedule(&input, &id)
        }
        None => state.database.create_schedule(&input),
    }
    .map_err(ApiError::from)
}

#[tauri::command]
pub async fn update_event(
    app: AppHandle,
    state: State<'_, AppState>,
    event: TimelineEvent,
) -> CommandResult<TimelineEvent> {
    if let (Some(opportunity_id), Some(kind)) = (
        event.radar_opportunity_id.as_deref(),
        event.radar_event_kind.as_deref(),
    ) {
        crate::radar::ensure_radar_service()
            .await
            .map_err(ApiError::from)?;
        let response = reqwest::Client::new()
            .patch(format!(
                "http://127.0.0.1:8787/api/opportunities/{opportunity_id}/dates"
            ))
            .json(&serde_json::json!({"kind":kind,"date":event.date}))
            .send()
            .await
            .map_err(|error| ApiError::from(AppError::ProviderNetwork(error.to_string())))?;
        response
            .error_for_status()
            .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?;
    }
    let _ = app;
    state.database.update_event(&event).map_err(ApiError::from)
}

#[tauri::command]
pub fn update_event_content(
    state: State<'_, AppState>,
    id: String,
    content: String,
) -> CommandResult<EventDetail> {
    state
        .database
        .update_event_content(&id, &content)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn delete_event(state: State<'_, AppState>, id: String, permanent: bool) -> CommandResult<()> {
    state
        .database
        .delete_event(&id, permanent)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn restore_event(state: State<'_, AppState>, id: String) -> CommandResult<()> {
    state.database.restore_event(&id).map_err(ApiError::from)
}

#[tauri::command]
pub fn list_deleted_events(state: State<'_, AppState>) -> CommandResult<Vec<TimelineEvent>> {
    state.database.deleted_events().map_err(ApiError::from)
}

#[tauri::command]
pub fn delete_day(state: State<'_, AppState>, date: String, permanent: bool) -> CommandResult<()> {
    state
        .database
        .delete_day(&date, permanent)
        .map_err(ApiError::from)
}
#[tauri::command]
pub fn delete_source(state: State<'_, AppState>, source: String) -> CommandResult<()> {
    let _data_guard = state.data_mutation.lock();
    if state.analysis_running.load(Ordering::SeqCst) {
        return Err("分析任务正在使用证据，请稍后重试删除".into());
    }
    let paths = state
        .database
        .capture_paths_for_source(&source)
        .map_err(ApiError::from)?;
    for path in paths {
        if let Err(error) = std::fs::remove_file(&path)
            && error.kind() != std::io::ErrorKind::NotFound
        {
            return Err(ApiError::from(AppError::Io(error)));
        }
    }
    state
        .database
        .delete_source(&source)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn merge_events(state: State<'_, AppState>, ids: Vec<String>) -> CommandResult<TimelineEvent> {
    state.database.merge_events(&ids).map_err(ApiError::from)
}

#[tauri::command]
pub fn split_event(
    state: State<'_, AppState>,
    id: String,
    at_time: String,
) -> CommandResult<Vec<TimelineEvent>> {
    state
        .database
        .split_event(&id, &at_time)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn save_settings(
    app: AppHandle,
    state: State<'_, AppState>,
    settings: AppSettings,
) -> CommandResult<AppSettings> {
    crate::db::validate_settings(&settings).map_err(ApiError::from)?;
    let previous_launch = state
        .database
        .settings()
        .ok()
        .map(|current| current.launch_on_startup);
    state
        .database
        .save_settings(&settings)
        .map_err(ApiError::from)?;
    if previous_launch != Some(settings.launch_on_startup) {
        let autolaunch_result = if settings.launch_on_startup {
            app.autolaunch().enable()
        } else {
            app.autolaunch().disable()
        };
        if let Err(error) = autolaunch_result {
            eprintln!("[settings] Failed to update autolaunch setting: {error}");
        }
    }
    state
        .recording_paused
        .store(settings.recording_paused, Ordering::SeqCst);
    let _ = app.emit_to("widget", "recording-state", settings.recording_paused);
    Ok(settings)
}

#[tauri::command]
pub fn save_provider(state: State<'_, AppState>, input: ProviderInput) -> CommandResult<()> {
    let mut settings = state.database.settings().map_err(ApiError::from)?;
    let capabilities = ProviderCapabilities {
        storage_control: input.kind == "openai_responses",
        ..ProviderCapabilities::default()
    };
    settings.provider.kind = input.kind;
    settings.provider.base_url = input.base_url;
    settings.provider.model = input.model;
    settings.provider.capabilities = capabilities;
    let api_key = input.api_key.filter(|value| !value.trim().is_empty());
    if api_key.is_some() {
        settings.provider.has_api_key = true;
    }
    validate_provider_settings(&settings.provider).map_err(ApiError::from)?;
    if let Some(api_key) = api_key {
        state
            .crypto
            .save_provider_api_key(api_key.trim())
            .map_err(ApiError::from)?;
    }
    state
        .database
        .save_settings(&settings)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn set_recording_paused(
    app: AppHandle,
    state: State<'_, AppState>,
    paused: bool,
) -> CommandResult<()> {
    let previous = state.recording_paused.swap(paused, Ordering::SeqCst);
    let mut settings = match state.database.settings() {
        Ok(settings) => settings,
        Err(error) => {
            state.recording_paused.store(previous, Ordering::SeqCst);
            return Err(ApiError::from(error));
        }
    };
    settings.recording_paused = paused;
    if let Err(error) = state.database.save_settings(&settings) {
        state.recording_paused.store(previous, Ordering::SeqCst);
        return Err(ApiError::from(error));
    }
    let _ = app.emit("recording-state", paused);
    Ok(())
}

#[tauri::command]
pub fn enter_interaction(app: AppHandle) -> CommandResult<()> {
    crate::show_main_window(&app);
    Ok(())
}

#[tauri::command]
pub fn exit_interaction(_app: AppHandle) -> CommandResult<()> {
    Ok(())
}
#[tauri::command]
pub fn quit_app(app: AppHandle) {
    app.exit(0);
}

#[tauri::command]
pub fn activate_widget(app: AppHandle, action: String) -> CommandResult<()> {
    if !matches!(action.as_str(), "timeline" | "capture" | "search") {
        return Err(AppError::Validation("未知的桌面控件操作".into()).into());
    }
    crate::show_main_window(&app);
    let event = match action.as_str() {
        "capture" => "widget-open-capture",
        "search" => "widget-open-search",
        _ => "widget-open-timeline",
    };
    app.emit_to("main", event, ())
        .map_err(|error| error.to_string())?;
    if let Some(widget) = app.get_webview_window("widget") {
        let _ = widget.hide();
    }
    Ok(())
}

#[tauri::command]
pub async fn run_analysis_now(app: AppHandle) -> CommandResult<usize> {
    analysis::run_once(&app).await.map_err(ApiError::from)
}

#[tauri::command]
pub fn delete_all_data(state: State<'_, AppState>) -> CommandResult<()> {
    let _data_guard = state.data_mutation.lock();
    if state.analysis_running.load(Ordering::SeqCst) {
        return Err("分析任务正在使用证据，请稍后重试删除".into());
    }
    for entry in
        std::fs::read_dir(&state.captures_dir).map_err(|error| AppError::Io(error).to_string())?
    {
        let entry = entry.map_err(|error| AppError::Io(error).to_string())?;
        if entry.path().is_file() {
            std::fs::remove_file(entry.path()).map_err(|error| AppError::Io(error).to_string())?;
        }
    }
    state.database.delete_all_data().map_err(ApiError::from)?;
    state
        .crypto
        .delete_provider_api_key()
        .map_err(ApiError::from)?;
    let mut settings = state.database.settings().map_err(ApiError::from)?;
    settings.provider.has_api_key = false;
    state
        .database
        .save_settings(&settings)
        .map_err(ApiError::from)
}
