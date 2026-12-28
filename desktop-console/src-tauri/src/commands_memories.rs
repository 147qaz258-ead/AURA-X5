//! Source archive, personal memory library, project graph, connectors, and Obsidian Tauri commands.
use tauri::{AppHandle, Emitter, State};

use crate::{
    domain::{
        ConnectorRecord, MemoryConflictDetail, MemoryConflictResolveInput, MemoryCounts,
        MemoryCreateInput, MemoryDetail, MemoryExtractionReport, MemoryReviewInput,
        MemorySourceLinkInput, MemorySummary, MemoryUpdateInput, ObsidianAppendInput,
        ObsidianNoteDetail, ObsidianNoteSummary, ObsidianSyncReport, ObsidianVaultConfigInput,
        OfficialExportImportInput, OfficialExportImportReport, ProjectCreateInput,
        ProjectEntityInput, ProjectGraphDetail, ProjectLinkInput, ProjectSummary,
        ProjectUpdateInput, SourceRecordDetail, SourceRecordSummary,
    },
    error::{ApiError, AppError},
    state::AppState,
};

type CommandResult<T> = Result<T, ApiError>;

#[tauri::command]
pub fn search_source_records(
    state: State<'_, AppState>,
    query: String,
    provider: Option<String>,
    offset: Option<usize>,
) -> CommandResult<Vec<SourceRecordSummary>> {
    state
        .database
        .search_source_page(&query, provider.as_deref(), 100, offset.unwrap_or(0))
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn get_source_record(
    state: State<'_, AppState>,
    id: String,
) -> CommandResult<SourceRecordDetail> {
    state
        .database
        .get_source_record(&id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn delete_source_record(state: State<'_, AppState>, id: String) -> CommandResult<()> {
    state
        .database
        .delete_source_record(&id)
        .map_err(ApiError::from)
}
#[tauri::command]
pub fn list_memories(
    state: State<'_, AppState>,
    query: String,
    memory_type: Option<String>,
    status: Option<String>,
) -> CommandResult<Vec<MemorySummary>> {
    state
        .database
        .list_memories(&query, memory_type.as_deref(), status.as_deref(), 100)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn list_effective_memories(
    state: State<'_, AppState>,
    query: String,
    memory_type: Option<String>,
) -> CommandResult<Vec<MemorySummary>> {
    state
        .database
        .list_effective_memories(&query, memory_type.as_deref(), 100)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn memory_counts(state: State<'_, AppState>) -> CommandResult<MemoryCounts> {
    state.database.memory_counts().map_err(ApiError::from)
}

#[tauri::command]
pub fn get_memory(state: State<'_, AppState>, id: String) -> CommandResult<MemoryDetail> {
    state.database.get_memory(&id).map_err(ApiError::from)
}

#[tauri::command]
pub fn create_memory(
    state: State<'_, AppState>,
    input: MemoryCreateInput,
) -> CommandResult<MemoryDetail> {
    state.database.create_memory(&input).map_err(ApiError::from)
}

#[tauri::command]
pub fn update_memory(
    state: State<'_, AppState>,
    input: MemoryUpdateInput,
) -> CommandResult<MemoryDetail> {
    state.database.update_memory(&input).map_err(ApiError::from)
}

#[tauri::command]
pub fn delete_memory(state: State<'_, AppState>, id: String) -> CommandResult<()> {
    state.database.delete_memory(&id).map_err(ApiError::from)
}

#[tauri::command]
pub fn link_memory_source(
    state: State<'_, AppState>,
    input: MemorySourceLinkInput,
) -> CommandResult<MemoryDetail> {
    state
        .database
        .link_memory_source(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn unlink_memory_source(
    state: State<'_, AppState>,
    memory_id: String,
    source_id: String,
) -> CommandResult<MemoryDetail> {
    state
        .database
        .unlink_memory_source(&memory_id, &source_id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn extract_memory_candidates(
    state: State<'_, AppState>,
    source_record_id: String,
) -> CommandResult<MemoryExtractionReport> {
    state
        .database
        .extract_memory_candidates(&source_record_id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn review_memory_candidate(
    state: State<'_, AppState>,
    input: MemoryReviewInput,
) -> CommandResult<MemoryDetail> {
    state
        .database
        .review_memory_candidate(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn list_projects(
    state: State<'_, AppState>,
    status: Option<String>,
) -> CommandResult<Vec<ProjectSummary>> {
    state
        .database
        .list_projects(status.as_deref())
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn create_project(
    state: State<'_, AppState>,
    input: ProjectCreateInput,
) -> CommandResult<ProjectGraphDetail> {
    state
        .database
        .create_project(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn update_project(
    state: State<'_, AppState>,
    input: ProjectUpdateInput,
) -> CommandResult<ProjectGraphDetail> {
    state
        .database
        .update_project(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn delete_project(state: State<'_, AppState>, id: String) -> CommandResult<()> {
    state.database.delete_project(&id).map_err(ApiError::from)
}

#[tauri::command]
pub fn get_project_graph(
    state: State<'_, AppState>,
    project_id: String,
) -> CommandResult<ProjectGraphDetail> {
    state
        .database
        .get_project_graph(&project_id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn link_project_item(
    state: State<'_, AppState>,
    input: ProjectLinkInput,
) -> CommandResult<ProjectGraphDetail> {
    state
        .database
        .link_project_item(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn unlink_project_item(
    state: State<'_, AppState>,
    project_id: String,
    target_type: String,
    target_id: String,
) -> CommandResult<ProjectGraphDetail> {
    state
        .database
        .unlink_project_item(&project_id, &target_type, &target_id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn upsert_project_entity(
    state: State<'_, AppState>,
    input: ProjectEntityInput,
) -> CommandResult<ProjectGraphDetail> {
    state
        .database
        .upsert_project_entity(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn detect_project_conflicts(
    state: State<'_, AppState>,
    project_id: Option<String>,
) -> CommandResult<Vec<MemoryConflictDetail>> {
    state
        .database
        .detect_project_conflicts(project_id.as_deref())
        .map_err(ApiError::from)
}

#[tauri::command]
pub fn resolve_memory_conflict(
    state: State<'_, AppState>,
    input: MemoryConflictResolveInput,
) -> CommandResult<MemoryConflictDetail> {
    state
        .database
        .resolve_memory_conflict(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn list_connectors(state: State<'_, AppState>) -> CommandResult<Vec<ConnectorRecord>> {
    state.database.list_connectors().map_err(ApiError::from)
}

#[tauri::command]
pub async fn set_connector_status(
    state: State<'_, AppState>,
    connector_id: String,
    status: String,
) -> CommandResult<ConnectorRecord> {
    state
        .database
        .set_connector_status(&connector_id, &status)
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn delete_connector(
    state: State<'_, AppState>,
    connector_id: String,
) -> CommandResult<()> {
    state
        .database
        .delete_connector(&connector_id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn import_official_ai_export(
    state: State<'_, AppState>,
    input: OfficialExportImportInput,
    account: Option<String>,
) -> CommandResult<OfficialExportImportReport> {
    let database = state.database.clone();
    let crypto = state.crypto.clone();
    tauri::async_runtime::spawn_blocking(move || {
        database.import_archive(&input, account.as_deref().unwrap_or("legacy"), &crypto)
    })
    .await
    .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
    .map_err(ApiError::from)
}

#[tauri::command]
pub async fn configure_obsidian_vault(
    state: State<'_, AppState>,
    input: ObsidianVaultConfigInput,
) -> CommandResult<ConnectorRecord> {
    state
        .database
        .configure_obsidian_vault(&input)
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn sync_obsidian_vault(
    app: AppHandle,
    state: State<'_, AppState>,
    connector_id: String,
    force_rebuild: bool,
) -> CommandResult<ObsidianSyncReport> {
    let database = state.database.clone();
    let emitter = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        // 进度节流：scan/finalize 阶段切换各发一次；index 阶段约每 25 个文件发一次。
        let mut last_phase: Option<&'static str> = None;
        let mut last_emitted: u64 = 0;
        database.sync_obsidian_vault_with_progress(
            &connector_id,
            force_rebuild,
            |phase, processed, total| {
                let phase_changed = last_phase != Some(phase);
                if phase_changed {
                    last_phase = Some(phase);
                } else if phase != "index" {
                    return;
                } else if processed.saturating_sub(last_emitted) < 25 {
                    return;
                }
                last_emitted = processed;
                let _ = emitter.emit(
                    "connector_sync_progress",
                    ConnectorSyncProgress {
                        connector_id: connector_id.clone(),
                        phase,
                        processed,
                        total,
                    },
                );
            },
        )
    })
    .await
    .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
    .map_err(ApiError::from)
}

#[tauri::command]
pub async fn search_obsidian_notes(
    state: State<'_, AppState>,
    query: String,
    connector_id: Option<String>,
    tag: Option<String>,
) -> CommandResult<Vec<ObsidianNoteSummary>> {
    state
        .database
        .search_obsidian_notes(&query, connector_id.as_deref(), tag.as_deref(), 100)
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn get_obsidian_note(
    state: State<'_, AppState>,
    note_id: String,
) -> CommandResult<ObsidianNoteDetail> {
    state
        .database
        .get_obsidian_note(&note_id)
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn append_obsidian_note(
    state: State<'_, AppState>,
    input: ObsidianAppendInput,
) -> CommandResult<ObsidianNoteDetail> {
    let database = state.database.clone();
    tauri::async_runtime::spawn_blocking(move || database.append_obsidian_note(&input))
        .await
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
        .map_err(ApiError::from)
}

#[tauri::command]
pub async fn open_obsidian_note_in_os(
    state: State<'_, AppState>,
    note_id: String,
) -> CommandResult<()> {
    let database = state.database.clone();
    tauri::async_runtime::spawn_blocking(move || database.open_obsidian_note_in_os(&note_id))
        .await
        .map_err(|error| ApiError::from(AppError::Provider(error.to_string())))?
        .map_err(ApiError::from)
}

/// `connector_sync_progress` 事件载荷（camelCase，与前端约定一致）。
#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct ConnectorSyncProgress {
    connector_id: String,
    phase: &'static str,
    processed: u64,
    total: Option<u64>,
}
