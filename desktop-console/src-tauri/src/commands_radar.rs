//! Competition and opportunity radar Tauri commands.
use chrono::Local;
use tauri::State;

use crate::{
    domain::TimelineEvent,
    error::{ApiError, AppError},
    state::AppState,
};

type CommandResult<T> = Result<T, ApiError>;

// Only the backend's evidence-verified dates enter the calendar. Keep the
// original values in the radar listing so unverified candidates remain visible.
fn verified_calendar_payload(opportunity: &serde_json::Value) -> serde_json::Value {
    let mut payload = opportunity.clone();
    for field in ["registration_start", "deadline", "result_date"] {
        let safe = opportunity
            .get("calendar_dates")
            .and_then(|dates| dates.get(field))
            .filter(|value| value.is_string())
            .cloned()
            .unwrap_or(serde_json::Value::Null);
        payload[field] = safe;
    }
    payload
}

fn calendar_opportunity_identity(
    opportunity: &serde_json::Value,
    requested_id: &str,
) -> (String, Vec<String>) {
    let canonical_id = opportunity
        .get("id")
        .and_then(serde_json::Value::as_str)
        .filter(|value| uuid::Uuid::parse_str(value).is_ok())
        .unwrap_or(requested_id)
        .to_owned();
    let mut duplicate_ids = Vec::new();
    if let Some(values) = opportunity
        .get("related_opportunity_ids")
        .and_then(serde_json::Value::as_array)
    {
        for value in values.iter().filter_map(serde_json::Value::as_str) {
            if value != canonical_id
                && uuid::Uuid::parse_str(value).is_ok()
                && !duplicate_ids.iter().any(|existing| existing == value)
            {
                duplicate_ids.push(value.to_owned());
            }
        }
    }
    if requested_id != canonical_id
        && uuid::Uuid::parse_str(requested_id).is_ok()
        && !duplicate_ids
            .iter()
            .any(|existing| existing == requested_id)
    {
        duplicate_ids.push(requested_id.to_owned());
    }
    (canonical_id, duplicate_ids)
}

#[tauri::command]
pub async fn list_radar_opportunities(
    state: State<'_, AppState>,
) -> CommandResult<Vec<serde_json::Value>> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    let client = reqwest::Client::new();
    let mut all_opportunities = Vec::new();
    loop {
        let page = client
            .get("http://127.0.0.1:8787/api/opportunities?include_history=true")
            .query(&[("limit", 500), ("offset", all_opportunities.len())])
            .send()
            .await
            .map_err(|error| ApiError::from(AppError::ProviderNetwork(error.to_string())))?
            .error_for_status()
            .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
            .json::<Vec<serde_json::Value>>()
            .await
            .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?;
        let done = page.len() < 500;
        all_opportunities.extend(page);
        if done {
            break;
        }
    }
    let today = Local::now().date_naive().format("%Y-%m-%d").to_string();
    let mut opportunities = Vec::new();
    let mut inactive_opportunity_ids = Vec::new();
    for mut opportunity in all_opportunities {
        let id = opportunity
            .get("id")
            .and_then(serde_json::Value::as_str)
            .map(str::to_owned);
        let mut related_ids = opportunity
            .get("related_opportunity_ids")
            .and_then(serde_json::Value::as_array)
            .map(|values| {
                values
                    .iter()
                    .filter_map(serde_json::Value::as_str)
                    .map(str::to_owned)
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        if let Some(id) = id.as_ref() {
            if !related_ids.iter().any(|related_id| related_id == id) {
                related_ids.push(id.clone());
            }
        }
        let visibility = opportunity
            .get("visibility_status")
            .and_then(serde_json::Value::as_str);
        if visibility.is_some_and(|status| !matches!(status, "active" | "upcoming")) {
            inactive_opportunity_ids.extend(related_ids);
            continue;
        }
        if let Some(id) = id.as_deref() {
            let mut tracked = false;
            for related_id in &related_ids {
                tracked |= state
                    .database
                    .has_radar_opportunity(related_id)
                    .map_err(ApiError::from)?;
            }
            inactive_opportunity_ids.extend(
                related_ids
                    .iter()
                    .filter(|related_id| related_id.as_str() != id)
                    .cloned(),
            );
            let safe = verified_calendar_payload(&opportunity);
            let field = |key: &str| safe.get(key).and_then(serde_json::Value::as_str);
            let rejected = field("review_status") == Some("rejected")
                || field("application_status") == Some("rejected");
            let actionable = !rejected
                && match field("application_status") {
                    Some("applied_pending" | "accepted") => field("result_date").is_some(),
                    _ => ["deadline", "registration_start"]
                        .iter()
                        .any(|key| field(key).is_some_and(|date| date >= today.as_str())),
                };
            let synced = !rejected && (tracked || actionable);
            if synced {
                state
                    .database
                    .sync_radar_opportunity(&safe)
                    .map_err(ApiError::from)?;
            } else if rejected {
                inactive_opportunity_ids.extend(related_ids);
            }
            opportunity["calendar_synced"] = serde_json::Value::Bool(synced);
        }
        opportunities.push(opportunity);
    }
    inactive_opportunity_ids.sort_unstable();
    inactive_opportunity_ids.dedup();
    state
        .database
        .archive_radar_opportunity_events(&inactive_opportunity_ids)
        .map_err(ApiError::from)?;
    Ok(opportunities)
}

#[tauri::command]
pub async fn get_radar_opportunity(
    state: State<'_, AppState>,
    opportunity_id: String,
) -> CommandResult<serde_json::Value> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    if uuid::Uuid::parse_str(&opportunity_id).is_err() {
        return Err(ApiError::from(AppError::Validation(
            "无效的雷达机会 ID".into(),
        )));
    }
    let mut opportunity = reqwest::get(format!(
        "http://127.0.0.1:8787/api/opportunities/{opportunity_id}"
    ))
    .await
    .map_err(|e| ApiError::from(AppError::ProviderNetwork(e.to_string())))?
    .error_for_status()
    .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?
    .json::<serde_json::Value>()
    .await
    .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?;
    opportunity["calendar_synced"] = serde_json::Value::Bool(
        state
            .database
            .has_radar_opportunity(&opportunity_id)
            .map_err(ApiError::from)?,
    );
    Ok(opportunity)
}

async fn register_radar_follows(ids: &[String]) -> CommandResult<()> {
    if ids.is_empty() {
        return Ok(());
    }
    reqwest::Client::new()
        .post("http://127.0.0.1:8787/api/follows")
        .json(&serde_json::json!({"opportunity_ids": ids}))
        .send()
        .await
        .map_err(|e| ApiError::from(AppError::ProviderNetwork(e.to_string())))?
        .error_for_status()
        .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?;
    Ok(())
}

#[tauri::command]
pub async fn get_radar_diagnostics() -> CommandResult<serde_json::Value> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    reqwest::get("http://127.0.0.1:8787/api/diagnostics")
        .await
        .map_err(|error| ApiError::from(AppError::ProviderNetwork(error.to_string())))?
        .error_for_status()
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
        .json::<serde_json::Value>()
        .await
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))
}

#[tauri::command]
pub async fn list_radar_catalog_leads() -> CommandResult<Vec<serde_json::Value>> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    reqwest::get("http://127.0.0.1:8787/api/catalog-leads?limit=200")
        .await
        .map_err(|error| ApiError::from(AppError::ProviderNetwork(error.to_string())))?
        .error_for_status()
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
        .json::<Vec<serde_json::Value>>()
        .await
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))
}

#[tauri::command]
pub async fn start_radar_scan() -> CommandResult<serde_json::Value> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    let response = reqwest::Client::new()
        .post("http://127.0.0.1:8787/api/scans")
        .send()
        .await
        .map_err(|error| ApiError::from(AppError::ProviderNetwork(error.to_string())))?
        .error_for_status()
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?;
    response
        .json::<serde_json::Value>()
        .await
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))
}

#[tauri::command]
pub async fn sync_radar_opportunity(
    state: State<'_, AppState>,
    opportunity: serde_json::Value,
) -> CommandResult<Vec<TimelineEvent>> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    let id = opportunity
        .get("id")
        .and_then(serde_json::Value::as_str)
        .filter(|id| uuid::Uuid::parse_str(id).is_ok())
        .ok_or_else(|| ApiError::from(AppError::Validation("无效的雷达机会 ID".into())))?;
    let current = reqwest::get(format!("http://127.0.0.1:8787/api/opportunities/{id}"))
        .await
        .map_err(|e| ApiError::from(AppError::ProviderNetwork(e.to_string())))?
        .error_for_status()
        .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?
        .json::<serde_json::Value>()
        .await
        .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?;
    let (canonical_id, duplicate_ids) = calendar_opportunity_identity(&current, id);
    let current_status = current
        .get("visibility_status")
        .and_then(serde_json::Value::as_str);
    let rejected = current
        .get("review_status")
        .and_then(serde_json::Value::as_str)
        == Some("rejected")
        || current
            .get("application_status")
            .and_then(serde_json::Value::as_str)
            == Some("rejected");
    if current_status.is_some_and(|status| !matches!(status, "active" | "upcoming")) || rejected {
        return Err(ApiError::from(AppError::Validation(
            "活动已结束、已拒绝或参与状态待核实，暂不能加入日历".into(),
        )));
    }
    state
        .database
        .archive_radar_opportunity_events(&duplicate_ids)
        .map_err(ApiError::from)?;
    let events = state
        .database
        .sync_radar_opportunity(&verified_calendar_payload(&current))
        .map_err(ApiError::from)?;
    register_radar_follows(&[canonical_id.to_string()]).await?;
    Ok(events)
}

#[tauri::command]
pub async fn update_radar_application_status(
    state: State<'_, AppState>,
    opportunity_id: String,
    status: String,
    note: String,
) -> CommandResult<Vec<TimelineEvent>> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    let response = reqwest::Client::new()
        .patch(format!(
            "http://127.0.0.1:8787/api/opportunities/{opportunity_id}/application"
        ))
        .json(&serde_json::json!({"status":status,"note":note}))
        .send()
        .await
        .map_err(|error| ApiError::from(AppError::ProviderNetwork(error.to_string())))?
        .error_for_status()
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?;
    let opportunity = response
        .json::<serde_json::Value>()
        .await
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?;
    let events = state
        .database
        .sync_radar_opportunity(&verified_calendar_payload(&opportunity))
        .map_err(ApiError::from)?;
    if status != "rejected" {
        register_radar_follows(&[opportunity_id]).await?;
    }
    Ok(events)
}

#[tauri::command]
pub async fn update_radar_opportunity_date(
    state: State<'_, AppState>,
    opportunity_id: String,
    kind: String,
    date: Option<String>,
) -> CommandResult<Vec<TimelineEvent>> {
    crate::radar::ensure_radar_service()
        .await
        .map_err(ApiError::from)?;
    if uuid::Uuid::parse_str(&opportunity_id).is_err()
        || !matches!(
            kind.as_str(),
            "registration_start" | "deadline" | "result_date"
        )
    {
        return Err(ApiError::from(AppError::Validation(
            "无效的活动或日期类型".into(),
        )));
    }
    let opportunity = reqwest::Client::new()
        .patch(format!(
            "http://127.0.0.1:8787/api/opportunities/{opportunity_id}/dates"
        ))
        .json(&serde_json::json!({"kind": kind, "date": date}))
        .send()
        .await
        .map_err(|e| ApiError::from(AppError::ProviderNetwork(e.to_string())))?
        .error_for_status()
        .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?
        .json::<serde_json::Value>()
        .await
        .map_err(|e| ApiError::from(AppError::Provider(e.to_string())))?;
    state
        .database
        .sync_radar_opportunity(&verified_calendar_payload(&opportunity))
        .map_err(ApiError::from)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calendar_identity_uses_primary_and_collects_each_duplicate_once() {
        let canonical = "00000000-0000-4000-8000-000000000001";
        let duplicate = "00000000-0000-4000-8000-000000000002";
        let requested_duplicate = "00000000-0000-4000-8000-000000000003";
        let opportunity = serde_json::json!({
            "id": canonical,
            "related_opportunity_ids": [canonical, duplicate, duplicate, "not-a-uuid"]
        });

        let (selected, duplicates) =
            calendar_opportunity_identity(&opportunity, requested_duplicate);

        assert_eq!(selected, canonical);
        assert_eq!(duplicates, vec![duplicate, requested_duplicate]);
    }

    #[test]
    fn calendar_identity_falls_back_to_valid_requested_id() {
        let requested = "00000000-0000-4000-8000-000000000004";
        let opportunity = serde_json::json!({ "id": "invalid", "related_opportunity_ids": [] });

        let (selected, duplicates) = calendar_opportunity_identity(&opportunity, requested);

        assert_eq!(selected, requested);
        assert!(duplicates.is_empty());
    }
}
