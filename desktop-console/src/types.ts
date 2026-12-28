export type Confidence = "high" | "medium" | "low";
export type EvidenceType = "screenshot" | "window" | "manual" | "file" | "web" | "chat" | "git";
export type ProviderKind = "openai_responses" | "openai_compatible";
export type DeliveryFormat = "offline" | "hybrid" | "online" | "unknown";
export type ShenzhenStatus = "yes" | "no" | "unknown" | "not_applicable";
export type ApplicationStatus = "not_applied" | "applied_pending" | "accepted" | "rejected";
export type OpportunityReviewStatus = "pending" | "accepted" | "rejected";
export interface Evidence {
  id: string;
  eventId: string;
  type: EvidenceType;
  source: string;
  timestamp: string;
  snippet?: string;
  available: boolean;
  expiresAt?: string;
}

export interface SourceRecordSummary {
  accountId?: string;
  id: string;
  sourceType: string;
  provider: string;
  externalId: string;
  url: string;
  title: string;
  parserVersion: string;
  capturedAt: string;
  status: "partial" | "complete";
  itemCount: number;
  preview: string;
  contentHash: string;
}

export interface SourceRecordItem {
  id: string;
  externalId: string;
  itemType: string;
  role: "user" | "assistant";
  ordinal: number;
  content: string;
  sourceTimestamp?: string;
  capturedAt: string;
}

export interface SourceEvidence {
  id: string;
  itemId: string;
  evidenceType: string;
  locator: string;
  snippet: string;
  contentHash: string;
  createdAt: string;
}

export interface ArchiveAsset {
  id: string;
  name: string;
  kind: "file" | "image";
  mime: string;
  hash?: string | null;
  bytes?: number;
  reason?: string;
}
export interface ArchiveProgress {
  bytes: number;
  missing: string[];
  jobs: { id:string; provider:string; account:string; state:string; directory:string; reason?:string; total:number; done:number; failed:number }[];
}
export interface SourceRecordDetail {
  archive?: {
    edges: Record<string,{parent?:string;active:boolean}>;
    assets: Record<string,ArchiveAsset[]>;
    versions: Record<string,{content:string;at:string}[]>;
    coverage: Record<string,string>;
  };
  record: SourceRecordSummary;
  items: SourceRecordItem[];
  evidence: SourceEvidence[];
}
export type MemoryType = "fact" | "project" | "conversation" | "decision" | "task" | "schedule" | "activity" | "device_observation" | "manual";
export type MemoryStatus = "pending_review" | "active" | "archived";
export type MemoryReviewStatus = "user_authored" | "pending_review" | "confirmed" | "rejected";
export type MemoryConfidence = "high" | "medium" | "low";
export type MemoryExtractionMethod = "manual" | "deterministic_rules" | "llm";

export interface MemorySummary {
  id: string;
  title: string;
  memoryType: MemoryType;
  status: MemoryStatus;
  reviewStatus: MemoryReviewStatus;
  confidence: MemoryConfidence;
  projectName?: string;
  extractionMethod: MemoryExtractionMethod;
  extractionModel?: string | null;
  promptVersion?: string | null;
  revision: number;
  createdAt: string;
  updatedAt: string;
  sourceCount: number;
  preview: string;
}

export interface MemoryRecord extends Omit<MemorySummary, "preview"> {
  content: string;
}

export interface MemorySource {
  id: string;
  sourceRecordId?: string | null;
  sourceItemId?: string | null;
  provider: string;
  title: string;
  url: string;
  status: "partial" | "complete";
  contentHash: string;
  locator: string;
  snippet: string;
  createdAt: string;
}

export interface MemoryRevision {
  revision: number;
  title: string;
  content: string;
  memoryType: MemoryType;
  status: MemoryStatus;
  reviewStatus: MemoryReviewStatus;
  confidence: MemoryConfidence;
  projectName?: string;
  changedAt: string;
  changeReason: string;
}

export interface MemoryDuplicateMatch {
  memoryId: string;
  title: string;
  status: MemoryStatus;
  reviewStatus: MemoryReviewStatus;
  projectName?: string | null;
  reason: string;
  similarityPercent: number;
}

export interface MemoryDetail {
  memory: MemoryRecord;
  sources: MemorySource[];
  revisions: MemoryRevision[];
  possibleDuplicates: MemoryDuplicateMatch[];
}

export interface MemoryCounts {
  pendingReview: number;
  active: number;
  archived: number;
  rejected: number;
}

export interface MemoryExtractionReport {
  sourceRecordId: string;
  sourceTitle: string;
  sourceProvider: string;
  sourceStatus: "partial" | "complete";
  extractionMethod: MemoryExtractionMethod;
  extractionModel: string;
  promptVersion: string;
  createdCount: number;
  skippedExistingCount: number;
  duplicateWarningCount: number;
  candidates: MemorySummary[];
}

export interface MemoryReviewInput {
  id: string;
  expectedRevision: number;
  action: "confirm" | "edit_and_confirm" | "reject" | "merge_into";
  title?: string;
  content?: string;
  memoryType?: MemoryType;
  confidence?: MemoryConfidence;
  projectName?: string;
  targetMemoryId?: string;
  mergedContent?: string;
  reviewNote?: string;
}

export type ProjectStatus = "active" | "paused" | "completed" | "archived";
export type EntityType = "person" | "organization" | "device" | "product" | "location";
export type ProjectLinkTargetType = "memory" | "source_record" | "event" | "entity";
export type MemoryConflictStatus =
  | "open"
  | "resolved_keep_both"
  | "resolved_keep_a"
  | "resolved_keep_b"
  | "dismissed";

export interface ProjectRecord {
  id: string;
  name: string;
  aliases: string[];
  status: ProjectStatus;
  description: string;
  goal: string;
  createdAt: string;
  updatedAt: string;
}

export interface ProjectSummary extends ProjectRecord {
  memoryCount: number;
  sourceRecordCount: number;
  eventCount: number;
  entityCount: number;
  openConflictCount: number;
}

export interface ProjectCreateInput {
  name: string;
  aliases?: string[];
  description?: string;
  goal?: string;
}

export interface ProjectUpdateInput {
  id: string;
  name: string;
  aliases?: string[];
  status: ProjectStatus;
  description?: string;
  goal?: string;
}

export interface ProjectEntity {
  id: string;
  entityType: EntityType;
  canonicalName: string;
  notes: string;
  relationType: string;
  createdAt: string;
}

export interface ProjectEntityInput {
  projectId: string;
  entityType: EntityType;
  canonicalName: string;
  notes?: string;
  relationType?: string;
}

export interface ProjectLinkInput {
  projectId: string;
  targetType: ProjectLinkTargetType;
  targetId: string;
  relationType?: string;
}

export interface ProjectTimelineEntry {
  id: string;
  targetType: ProjectLinkTargetType;
  targetId: string;
  title: string;
  summary: string;
  timestamp: string;
  date?: string | null;
  badge: string;
  sourceUrl?: string | null;
  locked: boolean;
}

export interface MemoryConflictSide {
  id: string;
  title: string;
  content: string;
  memoryType: MemoryType;
  status: MemoryStatus;
  reviewStatus: MemoryReviewStatus;
  confidence: MemoryConfidence;
  updatedAt: string;
  sources: MemorySource[];
}

export interface MemoryConflictDetail {
  id: string;
  projectId?: string | null;
  conflictReason: string;
  status: MemoryConflictStatus;
  resolutionNote?: string | null;
  detectedAt: string;
  resolvedAt?: string | null;
  memoryA: MemoryConflictSide;
  memoryB: MemoryConflictSide;
}

export interface MemoryConflictResolveInput {
  conflictId: string;
  resolution: Exclude<MemoryConflictStatus, "open">;
  resolutionNote?: string;
}

export interface ProjectGraphDetail {
  project: ProjectRecord;
  memories: MemorySummary[];
  sources: SourceRecordSummary[];
  events: TimelineEvent[];
  entities: ProjectEntity[];
  conflicts: MemoryConflictDetail[];
  timeline: ProjectTimelineEntry[];
}

export type ConnectorType = "obsidian_vault" | "ai_official_export" | "browser_extension";
export type ConnectorStatus =
  | "disconnected"
  | "initializing"
  | "running"
  | "paused"
  | "partial_failed"
  | "unavailable"
  | "revoked";

export interface ConnectorRecord {
  id: string;
  connectorType: ConnectorType;
  displayName: string;
  config: Record<string, unknown>;
  status: ConnectorStatus;
  lastSyncAt?: string | null;
  lastError?: string | null;
  syncedCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface OfficialExportImportInput {
  account?: string;
  filePath: string;
  providerHint?: "chatgpt" | "deepseek" | "claude";
}

export interface OfficialExportImportReport {
  provider: string;
  parserVersion: string;
  filePath: string;
  importedConversations: number;
  importedMessages: number;
  skippedConversations: number;
  records: SourceRecordSummary[];
}

export interface ObsidianVaultConfigInput {
  vaultPath: string;
  displayName?: string;
}

export interface ObsidianSyncReport {
  connectorId: string;
  vaultPath: string;
  indexedCount: number;
  updatedCount: number;
  unchangedCount: number;
  removedCount: number;
  syncedAt: string;
}

export interface ObsidianNoteSummary {
  id: string;
  connectorId: string;
  relativePath: string;
  absolutePath: string;
  title: string;
  tags: string[];
  wikilinks: string[];
  preview: string;
  contentHash: string;
  updatedAt: string;
}

export interface ObsidianNoteDetail {
  note: ObsidianNoteSummary;
  frontmatter: Record<string, unknown>;
  content: string;
  liveContentHash: string;
  fileAvailable: boolean;
  backlinks: ObsidianNoteSummary[];
}

export interface ObsidianAppendInput {
  noteId: string;
  expectedContentHash: string;
  heading: string;
  body: string;
}

export interface MemoryCreateInput {
  title: string;
  content: string;
  memoryType: MemoryType;
  confidence: MemoryConfidence;
  projectName?: string;
  sourceRecordId?: string;
  sourceItemId?: string;
}

export interface MemoryUpdateInput {
  id: string;
  expectedRevision: number;
  title: string;
  content: string;
  memoryType: MemoryType;
  status: MemoryStatus;
  confidence: MemoryConfidence;
  projectName?: string;
  changeReason?: string;
}


export interface RadarOpportunitySource {
  sourceId: string;
  name: string;
  url: string;
  title: string;
  trustLevel: string;
  lastSeenAt: string;
  evidenceSnippet: string;
}

export interface RadarOpportunity {
  id: string;
  title: string;
  summary: string;
  category: string;
  organizer: string;
  geography: string;
  eventLocation: string;
  participationScope?: string;
  organizerLocation?: string;
  shenzhenStatus: ShenzhenStatus;
  deliveryFormat: DeliveryFormat;
  startDate?: string;
  eventEndDate?: string;
  eventStartAt?: string;
  eventEndAt?: string;
  eventTimezone?: string;
  datePrecision?: string;
  edition?: string;
  track?: string;
  subEvent?: string;
  aliases?: string[];
  registrationUrl?: string;
  registrationUrlStatus?: string;
  firstSeenAt?: string;
  lastVerifiedAt?: string;
  registrationStart?: string;
  deadline?: string;
  submissionDeadline?: string;
  resultDate?: string;
  dateVerification?: Record<string, string>;
  deadlineStatus: "open" | "closed" | "unknown";
  eligibility: string;
  benefits: string;
  confidence: Confidence;
  tags: string[];
  evidenceUrl: string;
  evidenceSnippet: string;
  reviewStatus: OpportunityReviewStatus;
  applicationStatus: ApplicationStatus;
  sourceName: string;
  sourceTrustLevel: string;
  sourceCount: number;
  sources: RadarOpportunitySource[];
  valueScore?: number;
  priorityScore?: number;
  valueLevel?: "high" | "strong" | "watch" | "low" | "irrelevant";
  valueLabel?: string;
  valueReasons?: string[];
  shortSummary?: string;
  eventCountry?: string;
  isFollowed?: boolean;
  qualityScore?: number;
  qualityLevel?: "complete" | "good" | "partial" | "weak";
  qualityLabel?: string;
  qualityReasons?: string[];
  hardwareExhibitionStatus?: "yes" | "no" | "unknown" | "not_applicable";
  hardwareExhibitionEvidence?: string;
  lifecycleStatus?: string;
  lifecycleLabel?: string;
  participationFit: string;
  eventStatus: "upcoming" | "past" | "unknown";
  calendarSynced: boolean;
}
export type RadarSourceHealthStatus = "healthy" | "failed" | "stale" | "never_scanned" | "disabled" | "degraded";
export interface RadarSourceHealth {
  id: string;
  name: string;
  kind: string;
  region: string;
  trustLevel: string;
  status: RadarSourceHealthStatus;
  lastScannedAt?: string;
  lastError?: string;
  recentAttempts?: number;
  recentSuccessRate?: number;
  lastSuccessAt?: string;
  discoveryCount: number;
  opportunityCount: number;
  catalogLeadCount: number;
}
export interface RadarDiagnostics {
  reminders?: { opportunityId: string; title: string; deadline: string; daysRemaining: number; threshold: number }[];
  editionWatches?: {
    watches: { opportunityId: string; followedTitle: string; nextCheckAt: string; lastCheckedAt?: string; lastStatus: string; lastResultCount: number; lastError?: string }[];
    hits: { id: string; opportunityId: string; followedTitle: string; title: string; canonicalUrl: string; evidenceUrl: string; deadline?: string; submissionDeadline?: string; detectedAt: string; matchScore: number; status: string }[];
  };
  generatedAt: string;
  staleAfterMinutes: number;
  summary: {
    totalSources: number;
    enabledSources: number;
    disabledSources: number;
    healthySources: number;
    failedSources: number;
    staleSources: number;
    neverScannedSources: number;
    degradedSources?: number;
    totalDiscoveries: number;
    uniqueOpportunities: number;
    unresolvedCatalogLeads: number;
  };
  scheduler: {
    enabled: boolean;
    intervalMinutes: number;
    status: string;
    nextRunAt?: string;
    lastFinishedAt?: string;
    lastScanStatus?: string;
    lastError?: string;
  };
  latestScan?: {
    id: string;
    status: string;
    startedAt?: string;
    finishedAt?: string;
    sourceCount: number;
    discoveryCount: number;
    opportunityCount: number;
    errorCount: number;
    errors: Array<{ sourceId: string; source: string; error: string; url?: string }>;
  };
  attentionSources: RadarSourceHealth[];
  topSources: RadarSourceHealth[];
}
export interface TimelineEvent {
  id: string;
  date: string;
  title: string;
  summary: string;
  start: string;
  end?: string;
  startAtUtc?: string;
  endAtUtc?: string;
  confidence: Confidence;
  importance: number;
  project?: string;
  anchor?: string;
  manual: boolean;
  evidenceCount: number;
  evidenceTypes: EvidenceType[];
  deletedAt?: string;
  radarOpportunityId?: string;
  radarEventKind?: "registration_start" | "deadline" | "result_date";
  deliveryFormat?: DeliveryFormat;
  applicationStatus?: ApplicationStatus;
}
export interface EventDetailRecord {
  event: TimelineEvent;
  evidence: Evidence[];
  content: string;
}

export interface DayRecord {
  date: string;
  summary: string;
  density: 0 | 1 | 2 | 3;
  highlights: string[];
  events: TimelineEvent[];
  pendingCount: number;
}

export interface MonthRecord {
  year: number;
  month: number;
  days: DayRecord[];
}

export interface SearchResult {
  id: string;
  eventId: string;
  date: string;
  title: string;
  snippet: string;
  badge?: "FIRST" | "ANCHOR" | "MANUAL" | string;
  kind?: "event" | "memory" | "hardware_memory";
  memoryId?: string;
}

export interface ProviderCapabilities {
  imageInput: boolean;
  structuredOutput: boolean;
  storageControl: boolean;
  maxImages: number;
  maxBytes: number;
  timeoutSeconds: number;
}

export interface ProviderSettings {
  kind: ProviderKind;
  baseUrl: string;
  model: string;
  hasApiKey: boolean;
  capabilities: ProviderCapabilities;
}

export interface PrivacyRule {
  id: string;
  kind: "process" | "title" | "site";
  pattern: string;
  enabled: boolean;
}

export interface AppSettings {
  onboardingComplete: boolean;
  recordingPaused: boolean;
  captureIntervalSeconds: number;
  screenshotRetentionDays: number;
  captureAllMonitors: boolean;
  iconSafeArea: "left" | "right" | "off";
  reducedMotion: boolean;
  launchOnStartup: boolean;
  activationShortcut: "Ctrl+Alt+T" | "Ctrl+Shift+T" | "Ctrl+Alt+M";
  provider: ProviderSettings;
  privacyRules: PrivacyRule[];
}

export interface BootstrapPayload {
  settings: AppSettings;
  today: string;
  online: boolean;
  wallpaperAttached: boolean;
  captureStatus: "active" | "paused" | "permission_required" | "unavailable" | "browser_preview";
}

export interface DiscoveredAuraDevice {
  endpoint: string;
  host: string;
  port: number;
  label: string;
  latencyMs: number;
  bpuModel?: string | null;
  socTempC?: number | null;
  paired: boolean;
}

export interface DevicePairingStatus {
  configured: boolean;
  endpoint?: string | null;
  hasKey: boolean;
}

export interface DevicePairingSaveResult {
  ok: boolean;
  endpoint: string;
  reachable: boolean;
  message: string;
}

export interface ScreenMemoryProgress {
  lastCaptureAt: string | null;
  pendingCount: number;
  lastWriteAt: string | null;
}

export interface ManualNoteInput {
  date: string;
  content: string;
  isAnchor: boolean;
}

export interface ProviderInput {
  kind: ProviderKind;
  baseUrl: string;
  model: string;
  apiKey?: string;
}

export interface UpdateState {
  status: string;
  phase: string;
  message: string;
  targetVersion?: string;
  updatedAt?: string;
}

export interface UpdateStatus {
  currentVersion: string;
  installedVersion?: string;
  sourceRoot: string;
  sourceAvailable: boolean;
  manifestAvailable: boolean;
  updateAvailable: boolean;
  changedFileCount: number;
  changedFiles: string[];
  updateState?: UpdateState;
  message: string;
}

