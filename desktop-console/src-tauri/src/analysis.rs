use std::{path::PathBuf, sync::atomic::Ordering};

use tauri::{AppHandle, Emitter, Manager};

use crate::{
    calendar_sync::CalendarSync,
    domain::{AnalyzeCapture, AnalyzeRequest},
    error::{AppError, AppResult},
    provider::{HttpVisionProvider, VisionProvider},
    rdk_ocr,
    state::AppState,
};

pub async fn run_once(app: &AppHandle) -> AppResult<usize> {
    let state = app.state::<AppState>();
    let data_guard = state.data_mutation.lock();
    if state.analysis_running.swap(true, Ordering::SeqCst) {
        return Err(AppError::Validation("分析任务正在运行".into()));
    }
    drop(data_guard);
    let result = run_inner(app).await;
    state.analysis_running.store(false, Ordering::SeqCst);
    result
}

async fn run_inner(app: &AppHandle) -> AppResult<usize> {
    let state = app.state::<AppState>();
    let settings = state.database.settings()?;
    if state.recording_paused.load(Ordering::SeqCst) {
        return Err(AppError::Validation(
            "记录已暂停，不会上传待分析截图".into(),
        ));
    }
    if !settings.onboarding_complete {
        return Ok(0);
    }
    let use_rdk_ocr = !settings.provider.has_api_key;
    let (provider_kind, batch_size) = if use_rdk_ocr {
        (rdk_ocr::PROVIDER_KIND, 6)
    } else {
        (
            settings.provider.kind.as_str(),
            settings.provider.capabilities.max_images.min(6),
        )
    };
    let pending = state.database.pending_captures(batch_size, use_rdk_ocr)?;
    if pending.is_empty() {
        return Ok(0);
    }
    let ids = pending
        .iter()
        .map(|item| item.id.clone())
        .collect::<Vec<_>>();
    let Some(job_id) = state.database.begin_analysis_job(&ids, provider_kind)? else {
        return Ok(0);
    };
    let _ = app.emit(
        "analysis-status",
        serde_json::json!({"status":"running","count":ids.len()}),
    );
    let analysis_result = async {
        let captures = pending
            .iter()
            .map(|item| {
                state
                    .crypto
                    .decrypt_file(&PathBuf::from(&item.encrypted_path))
                    .map(|image_bytes| AnalyzeCapture {
                        id: item.id.clone(),
                        captured_at: item.captured_at.clone(),
                        process_name: item.process_name.clone(),
                        window_title: item.window_title.clone(),
                        image_bytes,
                    })
            })
            .collect::<AppResult<Vec<_>>>()?;
        if state.recording_paused.load(Ordering::SeqCst) {
            return Err(AppError::Validation(
                "记录已暂停，本次模型请求已取消".into(),
            ));
        }
        if use_rdk_ocr {
            let (endpoint, cipher) = app
                .state::<CalendarSync>()
                .paired_device()
                .map_err(|error| AppError::Provider(error.into()))?;
            return rdk_ocr::analyze(&endpoint, &cipher, captures).await;
        }
        let api_key = state
            .crypto
            .provider_api_key()?
            .ok_or(AppError::ProviderAuthorization)?;
        let request = AnalyzeRequest {
            schema_version: "1.0".into(),
            locale: "zh-CN".into(),
            timezone: "Asia/Shanghai".into(),
            captures,
        };
        let provider = HttpVisionProvider::new(settings.provider, api_key.to_string())?;
        provider.analyze(&request).await
    }
    .await;
    match analysis_result {
        Ok(result) => {
            update_online_status(app, &state, true);
            crate::proactive_daemon::ingest_analyzed_events(app, &result.events);
            let written = state.database.complete_analysis_job(&job_id, &result)?;
            if written > 0 {
                let _ = app.emit("timeline-updated", serde_json::json!({"events":written}));
            }
            let _ = app.emit(
                "analysis-status",
                serde_json::json!({"status":"complete","written":written}),
            );
            Ok(written)
        }
        Err(error) => {
            let status = match &error {
                AppError::ProviderNetwork(_) => {
                    update_online_status(app, &state, false);
                    "offline"
                }
                AppError::ProviderAuthorization => {
                    update_online_status(app, &state, true);
                    "permission_required"
                }
                AppError::Provider(_) | AppError::Json(_) => {
                    update_online_status(app, &state, true);
                    "retry"
                }
                _ => "retry",
            };
            state
                .database
                .fail_analysis_job(&job_id, &error.to_string())?;
            let _ = app.emit(
                "analysis-status",
                serde_json::json!({"status":status,"message":error.to_string()}),
            );
            Err(error)
        }
    }
}

fn update_online_status(app: &AppHandle, state: &AppState, online: bool) {
    let previous = state.online.swap(online, Ordering::SeqCst);
    if previous != online {
        let _ = app.emit("connectivity-status", serde_json::json!({"online":online}));
    }
}

pub fn spawn_analysis_loop(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        let mut next_delay_secs: u64 = 15;
        loop {
            let sleep_for = next_delay_secs;
            tauri::async_runtime::spawn_blocking(move || {
                std::thread::sleep(std::time::Duration::from_secs(sleep_for))
            })
            .await
            .ok();
            if app
                .state::<AppState>()
                .recording_paused
                .load(Ordering::SeqCst)
            {
                next_delay_secs = 60;
                continue;
            }
            match run_once(&app).await {
                Ok(written) if written > 0 => {
                    log::info!("screen analysis batch completed: written={written}");
                    // Keep steadily draining queued captures without hammering RDK X5.
                    next_delay_secs = 15;
                }
                Ok(_) => {
                    next_delay_secs = 120;
                }
                Err(error) => {
                    log::warn!("scheduled analysis deferred: {error}");
                    next_delay_secs = 90;
                }
            }
        }
    });
}
