use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Confidence {
    High,
    Medium,
    Low,
}

impl Confidence {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::High => "high",
            Self::Medium => "medium",
            Self::Low => "low",
        }
    }
}

impl From<&str> for Confidence {
    fn from(value: &str) -> Self {
        match value {
            "high" => Self::High,
            "low" => Self::Low,
            _ => Self::Medium,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Evidence {
    pub id: String,
    pub event_id: String,
    #[serde(rename = "type")]
    pub evidence_type: String,
    pub source: String,
    pub timestamp: String,
    #[serde(skip_serializing)]
    pub locator: Option<String>,
    pub snippet: Option<String>,
    pub available: bool,
    pub expires_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TimelineEvent {
    pub id: String,
    pub date: String,
    pub title: String,
    pub summary: String,
    pub start: String,
    pub end: Option<String>,
    pub start_at_utc: Option<String>,
    pub end_at_utc: Option<String>,
    pub confidence: Confidence,
    pub importance: i64,
    pub project: Option<String>,
    pub anchor: Option<String>,
    pub manual: bool,
    pub evidence_count: i64,
    pub evidence_types: Vec<String>,
    pub deleted_at: Option<String>,
    pub radar_opportunity_id: Option<String>,
    pub radar_event_kind: Option<String>,
    pub delivery_format: Option<String>,
    pub application_status: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DayRecord {
    pub date: String,
    pub summary: String,
    pub density: i64,
    pub highlights: Vec<String>,
    pub events: Vec<TimelineEvent>,
    pub pending_count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MonthRecord {
    pub year: i32,
    pub month: u32,
    pub days: Vec<DayRecord>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SearchResult {
    pub id: String,
    pub event_id: String,
    pub date: String,
    pub title: String,
    pub snippet: String,
    pub badge: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderCapabilities {
    pub image_input: bool,
    pub structured_output: bool,
    pub storage_control: bool,
    pub max_images: usize,
    pub max_bytes: usize,
    pub timeout_seconds: u64,
}

impl Default for ProviderCapabilities {
    fn default() -> Self {
        Self {
            image_input: true,
            structured_output: true,
            storage_control: true,
            max_images: 6,
            max_bytes: 20 * 1024 * 1024,
            timeout_seconds: 90,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderSettings {
    pub kind: String,
    pub base_url: String,
    pub model: String,
    pub has_api_key: bool,
    pub capabilities: ProviderCapabilities,
}

impl Default for ProviderSettings {
    fn default() -> Self {
        Self {
            kind: "openai_compatible".into(),
            base_url: String::new(),
            model: String::new(),
            has_api_key: false,
            capabilities: ProviderCapabilities::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PrivacyRule {
    pub id: String,
    pub kind: String,
    pub pattern: String,
    pub enabled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AppSettings {
    pub onboarding_complete: bool,
    pub recording_paused: bool,
    pub capture_interval_seconds: u64,
    pub screenshot_retention_days: u64,
    pub capture_all_monitors: bool,
    pub icon_safe_area: String,
    pub reduced_motion: bool,
    pub launch_on_startup: bool,
    #[serde(default = "default_activation_shortcut")]
    pub activation_shortcut: String,
    pub provider: ProviderSettings,
    pub privacy_rules: Vec<PrivacyRule>,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            onboarding_complete: false,
            recording_paused: false,
            capture_interval_seconds: 60,
            screenshot_retention_days: 7,
            capture_all_monitors: false,
            icon_safe_area: "left".into(),
            reduced_motion: false,
            launch_on_startup: false,
            activation_shortcut: default_activation_shortcut(),
            provider: ProviderSettings::default(),
            privacy_rules: vec![
                PrivacyRule {
                    id: "password".into(),
                    kind: "process".into(),
                    pattern: "1Password|KeePass|Bitwarden".into(),
                    enabled: true,
                },
                PrivacyRule {
                    id: "payment".into(),
                    kind: "title".into(),
                    pattern: "银行|支付|bank|payment".into(),
                    enabled: true,
                },
                PrivacyRule {
                    id: "private".into(),
                    kind: "title".into(),
                    pattern: "无痕|InPrivate|Incognito".into(),
                    enabled: true,
                },
            ],
        }
    }
}

fn default_activation_shortcut() -> String {
    "Ctrl+Shift+T".into()
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BootstrapPayload {
    pub settings: AppSettings,
    pub today: String,
    pub online: bool,
    pub wallpaper_attached: bool,
    pub capture_status: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenMemoryProgress {
    pub last_capture_at: Option<String>,
    pub pending_count: i64,
    pub last_write_at: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ManualNoteInput {
    pub date: String,
    pub content: String,
    pub is_anchor: bool,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScheduleInput {
    pub date: String,
    pub title: String,
    pub start: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderInput {
    pub kind: String,
    pub base_url: String,
    pub model: String,
    pub api_key: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EventDetail {
    pub event: TimelineEvent,
    pub evidence: Vec<Evidence>,
    pub content: String,
}

#[derive(Debug, Clone)]
pub struct CaptureRecord {
    pub id: String,
    pub captured_at: String,
    pub process_name: String,
    pub window_title: String,
    pub monitor_id: String,
    pub encrypted_path: String,
    pub content_hash: String,
    pub perceptual_hash: String,
    pub expires_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AnalyzeCapture {
    pub id: String,
    pub captured_at: String,
    pub process_name: String,
    pub window_title: String,
    #[serde(skip_serializing, skip_deserializing)]
    pub image_bytes: Vec<u8>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AnalyzeRequest {
    pub schema_version: String,
    pub locale: String,
    pub timezone: String,
    pub captures: Vec<AnalyzeCapture>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VisionObservation {
    pub screenshot_id: String,
    pub activity_label: String,
    pub visible_text: Vec<String>,
    pub entities: Vec<String>,
    pub project: Option<String>,
    pub confidence: Confidence,
    pub sensitive: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CandidateEvent {
    pub title: String,
    pub summary: String,
    pub start_at: String,
    pub end_at: String,
    pub confidence: Confidence,
    pub importance: i64,
    pub project: Option<String>,
    pub anchor: Option<String>,
    pub evidence_ids: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AnalyzeResult {
    pub schema_version: String,
    pub observations: Vec<VisionObservation>,
    pub events: Vec<CandidateEvent>,
    pub day_summary: Option<String>,
    pub input_tokens: Option<u64>,
    pub output_tokens: Option<u64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceRecordCaptureInput {
    pub provider: String,
    pub external_id: String,
    pub url: String,
    pub title: String,
    pub parser_version: String,
    pub generation: String,
    pub expected_message_count: i64,
    pub captured_at: String,
    pub complete: bool,
    #[serde(default)]
    pub complete_source_verified: bool,
    #[serde(default)]
    pub commit_partial: bool,
    pub messages: Vec<SourceRecordItemInput>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceRecordItemInput {
    pub external_id: String,
    pub role: String,
    pub ordinal: i64,
    pub content: String,
    pub source_timestamp: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceRecordSummary {
    pub account_id: String,
    pub id: String,
    pub source_type: String,
    pub provider: String,
    pub external_id: String,
    pub url: String,
    pub title: String,
    pub parser_version: String,
    pub captured_at: String,
    pub status: String,
    pub item_count: i64,
    pub preview: String,
    pub content_hash: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceRecordItem {
    pub id: String,
    pub external_id: String,
    pub item_type: String,
    pub role: String,
    pub ordinal: i64,
    pub content: String,
    pub source_timestamp: Option<String>,
    pub captured_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceEvidence {
    pub id: String,
    pub item_id: String,
    pub evidence_type: String,
    pub locator: String,
    pub snippet: String,
    pub content_hash: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceRecordDetail {
    pub archive: serde_json::Value,
    pub record: SourceRecordSummary,
    pub items: Vec<SourceRecordItem>,
    pub evidence: Vec<SourceEvidence>,
}
#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryCreateInput {
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub confidence: String,
    pub project_name: Option<String>,
    pub source_record_id: Option<String>,
    pub source_item_id: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryUpdateInput {
    pub id: String,
    pub expected_revision: i64,
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub status: String,
    pub confidence: String,
    pub project_name: Option<String>,
    pub change_reason: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MemorySourceLinkInput {
    pub memory_id: String,
    pub source_record_id: String,
    pub source_item_id: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemorySummary {
    pub id: String,
    pub title: String,
    pub memory_type: String,
    pub status: String,
    pub review_status: String,
    pub confidence: String,
    pub project_name: Option<String>,
    pub extraction_method: String,
    pub extraction_model: Option<String>,
    pub prompt_version: Option<String>,
    pub revision: i64,
    pub created_at: String,
    pub updated_at: String,
    pub source_count: i64,
    pub preview: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryRecord {
    pub id: String,
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub status: String,
    pub review_status: String,
    pub confidence: String,
    pub project_name: Option<String>,
    pub extraction_method: String,
    pub extraction_model: Option<String>,
    pub prompt_version: Option<String>,
    pub revision: i64,
    pub created_at: String,
    pub updated_at: String,
    pub source_count: i64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemorySource {
    pub id: String,
    pub source_record_id: Option<String>,
    pub source_item_id: Option<String>,
    pub provider: String,
    pub title: String,
    pub url: String,
    pub status: String,
    pub content_hash: String,
    pub locator: String,
    pub snippet: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryRevision {
    pub revision: i64,
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub status: String,
    pub review_status: String,
    pub confidence: String,
    pub project_name: Option<String>,
    pub changed_at: String,
    pub change_reason: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryDuplicateMatch {
    pub memory_id: String,
    pub title: String,
    pub status: String,
    pub review_status: String,
    pub project_name: Option<String>,
    pub reason: String,
    pub similarity_percent: i64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryDetail {
    pub memory: MemoryRecord,
    pub sources: Vec<MemorySource>,
    pub revisions: Vec<MemoryRevision>,
    pub possible_duplicates: Vec<MemoryDuplicateMatch>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryCounts {
    pub pending_review: i64,
    pub active: i64,
    pub archived: i64,
    pub rejected: i64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryExtractionReport {
    pub source_record_id: String,
    pub source_title: String,
    pub source_provider: String,
    pub source_status: String,
    pub extraction_method: String,
    pub extraction_model: String,
    pub prompt_version: String,
    pub created_count: usize,
    pub skipped_existing_count: usize,
    pub duplicate_warning_count: usize,
    pub candidates: Vec<MemorySummary>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryReviewInput {
    pub id: String,
    pub expected_revision: i64,
    pub action: String,
    pub title: Option<String>,
    pub content: Option<String>,
    pub memory_type: Option<String>,
    pub confidence: Option<String>,
    pub project_name: Option<String>,
    pub target_memory_id: Option<String>,
    pub merged_content: Option<String>,
    pub review_note: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectRecord {
    pub id: String,
    pub name: String,
    pub aliases: Vec<String>,
    pub status: String,
    pub description: String,
    pub goal: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectSummary {
    pub id: String,
    pub name: String,
    pub aliases: Vec<String>,
    pub status: String,
    pub description: String,
    pub goal: String,
    pub created_at: String,
    pub updated_at: String,
    pub memory_count: i64,
    pub source_record_count: i64,
    pub event_count: i64,
    pub entity_count: i64,
    pub open_conflict_count: i64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectCreateInput {
    pub name: String,
    pub aliases: Option<Vec<String>>,
    pub description: Option<String>,
    pub goal: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectUpdateInput {
    pub id: String,
    pub name: String,
    pub aliases: Option<Vec<String>>,
    pub status: String,
    pub description: Option<String>,
    pub goal: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectEntity {
    pub id: String,
    pub entity_type: String,
    pub canonical_name: String,
    pub notes: String,
    pub relation_type: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectEntityInput {
    pub project_id: String,
    pub entity_type: String,
    pub canonical_name: String,
    pub notes: Option<String>,
    pub relation_type: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectLinkInput {
    pub project_id: String,
    pub target_type: String,
    pub target_id: String,
    pub relation_type: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectTimelineEntry {
    pub id: String,
    pub target_type: String,
    pub target_id: String,
    pub title: String,
    pub summary: String,
    pub timestamp: String,
    pub date: Option<String>,
    pub badge: String,
    pub source_url: Option<String>,
    pub locked: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryConflictSide {
    pub id: String,
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub status: String,
    pub review_status: String,
    pub confidence: String,
    pub updated_at: String,
    pub sources: Vec<MemorySource>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryConflictDetail {
    pub id: String,
    pub project_id: Option<String>,
    pub conflict_reason: String,
    pub status: String,
    pub resolution_note: Option<String>,
    pub detected_at: String,
    pub resolved_at: Option<String>,
    pub memory_a: MemoryConflictSide,
    pub memory_b: MemoryConflictSide,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MemoryConflictResolveInput {
    pub conflict_id: String,
    pub resolution: String,
    pub resolution_note: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectGraphDetail {
    pub project: ProjectRecord,
    pub memories: Vec<MemorySummary>,
    pub sources: Vec<SourceRecordSummary>,
    pub events: Vec<TimelineEvent>,
    pub entities: Vec<ProjectEntity>,
    pub conflicts: Vec<MemoryConflictDetail>,
    pub timeline: Vec<ProjectTimelineEntry>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConnectorRecord {
    pub id: String,
    pub connector_type: String,
    pub display_name: String,
    pub config: serde_json::Value,
    pub status: String,
    pub last_sync_at: Option<String>,
    pub last_error: Option<String>,
    pub synced_count: i64,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct OfficialExportImportInput {
    pub file_path: String,
    pub provider_hint: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OfficialExportImportReport {
    pub provider: String,
    pub parser_version: String,
    pub file_path: String,
    pub imported_conversations: usize,
    pub imported_messages: usize,
    pub skipped_conversations: usize,
    pub records: Vec<SourceRecordSummary>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ObsidianVaultConfigInput {
    pub vault_path: String,
    pub display_name: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObsidianSyncReport {
    pub connector_id: String,
    pub vault_path: String,
    pub indexed_count: usize,
    pub updated_count: usize,
    pub unchanged_count: usize,
    pub removed_count: usize,
    pub synced_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObsidianNoteSummary {
    pub id: String,
    pub connector_id: String,
    pub relative_path: String,
    pub absolute_path: String,
    pub title: String,
    pub tags: Vec<String>,
    pub wikilinks: Vec<String>,
    pub preview: String,
    pub content_hash: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObsidianNoteDetail {
    pub note: ObsidianNoteSummary,
    pub frontmatter: serde_json::Value,
    pub content: String,
    pub live_content_hash: String,
    pub file_available: bool,
    pub backlinks: Vec<ObsidianNoteSummary>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ObsidianAppendInput {
    pub note_id: String,
    pub expected_content_hash: String,
    pub heading: String,
    pub body: String,
}
