import { invoke } from "@tauri-apps/api/core";
import type {
  AppSettings,
  BootstrapPayload,
  ConnectorRecord,
  DayRecord,
  Evidence,
  EventDetailRecord,
  SourceRecordDetail,
  SourceRecordSummary,
  ManualNoteInput,
  MemoryConflictDetail,
  MemoryConflictResolveInput,
  MemoryCounts,
  MemoryCreateInput,
  MemoryDetail,
  MemoryExtractionReport,
  MemoryReviewInput,
  MemorySummary,
  MemoryUpdateInput,
  MonthRecord,
  ObsidianAppendInput,
  ObsidianNoteDetail,
  ObsidianNoteSummary,
  ObsidianSyncReport,
  ObsidianVaultConfigInput,
  OfficialExportImportInput,
  OfficialExportImportReport,
  ProjectCreateInput,
  ProjectEntityInput,
  ProjectGraphDetail,
  ProjectLinkInput,
  ProjectSummary,
  ProjectUpdateInput,
  ProviderInput,
  RadarOpportunity,
  RadarDiagnostics,
  RadarSourceHealth,
  ApplicationStatus,
  SearchResult,
  TimelineEvent,
  UpdateStatus,
  ScreenMemoryProgress,
  DiscoveredAuraDevice,
  DevicePairingStatus,
  DevicePairingSaveResult,
} from "../types";
import { isoDate, parseIsoDate } from "./calendar";
import {
  previewEventStore,
  previewMemoryStore,
  previewProjectStore,
  previewSettingsStore,
  readPreviewProviderApiKey,
} from "./previewStore";

export const isTauri = () => Boolean(window.__TAURI_INTERNALS__);

export interface DesktopChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface DesktopChatResult {
  reply: string;
  model: string;
  latencyMs: number;
}

export interface ApiErrorPayload {
  code: string;
  message: string;
  retryable: boolean;
}

export class ApiError extends Error {
  readonly code: string;
  readonly retryable: boolean;

  constructor(code: string, message: string, retryable = false) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.retryable = retryable;
  }
}

export function normalizeApiError(error: unknown, command: string): ApiError {
  if (error instanceof ApiError) return error;
  if (typeof error === "object" && error !== null) {
    const value = error as Partial<ApiErrorPayload>;
    if (typeof value.code === "string" && typeof value.message === "string") {
      return new ApiError(value.code, value.message, value.retryable === true);
    }
  }
  if (typeof error === "string" && error.trim()) {
    try {
      const parsed: unknown = JSON.parse(error);
      if (typeof parsed === "object" && parsed !== null) return normalizeApiError(parsed, command);
    } catch { /* Native Tauri errors may be plain strings. */ }
    return new ApiError("operation_failed", error, false);
  }
  if (error instanceof Error && error.message) return new ApiError("operation_failed", error.message, false);
  return new ApiError("command_failed", `命令 ${command} 执行失败`, false);
}


function validateDate(value: string): void {
  const parts = value.split("-").map(Number);
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value) || parts.length !== 3) {
    throw new ApiError("validation_error", "日期格式必须为 YYYY-MM-DD");
  }
  const [year, month, day] = parts;
  const parsed = new Date(year, month - 1, day);
  if (parsed.getFullYear() !== year || parsed.getMonth() !== month - 1 || parsed.getDate() !== day) {
    throw new ApiError("validation_error", "日期不是有效的日历日期");
  }
}

function validateTime(value: string): void {
  if (!/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(value)) {
    throw new ApiError("validation_error", "时间格式必须为 HH:mm");
  }
}

const today = isoDate(new Date());

function mockDay(date: string): DayRecord {
  return previewEventStore.day(date);
}

async function call<T>(command: string, args?: Record<string, unknown>, fallback?: () => T | Promise<T>): Promise<T> {
  if (isTauri()) {
    try {
      return await invoke<T>(command, args);
    } catch (error) {
      throw normalizeApiError(error, command);
    }
  }
  if (!fallback) throw new ApiError("unsupported_in_browser", `命令 ${command} 仅在桌面应用中可用`);
  return await fallback();
}

async function runBrowserConfiguredModelChat(
  message: string,
  history: DesktopChatMessage[],
  todayEvents: Array<{ date: string; start_time: string; title: string }>,
): Promise<DesktopChatResult> {
  const settings = previewSettingsStore.get();
  const apiKey = readPreviewProviderApiKey();
  if (!apiKey) {
    throw new ApiError(
      "model_not_configured",
      "当前未连接 AURA-X5 硬件，且尚未在「设置 → AI 模型」中配置有效的访问密钥。请先配置模型密钥或打开配对向导连接设备。",
    );
  }
  const baseUrl = settings.provider.baseUrl.trim().replace(/\/+$/, "");
  const model = settings.provider.model.trim();
  if (!baseUrl || !model) {
    throw new ApiError("model_not_configured", "请在「设置 → AI 模型」中补全模型服务地址与模型名称。");
  }
  const scheduleContext =
    todayEvents.length > 0
      ? `用户今日日程：\n${todayEvents.map((e) => `- ${e.start_time || "全天"} ${e.title}`).join("\n")}`
      : "用户今日暂无已记录日程。";
  const systemPrompt =
    `你是 AURA 桌面智能伙伴，请用简洁、自然、实用的中文直接回答用户问题。${scheduleContext}`;
  const recentHistory = history.slice(-8).map((item) => ({
    role: item.role,
    content: item.content,
  }));

  const started = performance.now();
  const isResponses = settings.provider.kind === "openai_responses";
  const endpoint = isResponses ? `${baseUrl}/responses` : `${baseUrl}/chat/completions`;
  const body = isResponses
    ? {
        model,
        store: false,
        input: [
          { role: "system", content: systemPrompt },
          ...recentHistory,
          { role: "user", content: message },
        ],
      }
    : {
        model,
        messages: [
          { role: "system", content: systemPrompt },
          ...recentHistory,
          { role: "user", content: message },
        ],
      };

  const resp = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(45000),
  });
  if (!resp.ok) {
    if (resp.status === 401 || resp.status === 403) {
      throw new ApiError("provider_auth", "模型访问密钥无效或已过期，请在「设置 → AI 模型」中更新密钥。");
    }
    throw new ApiError("provider_error", `模型服务返回 HTTP ${resp.status}，请检查模型名称与服务地址。`);
  }
  const data = (await resp.json()) as Record<string, unknown>;
  let reply = "";
  if (isResponses) {
    const output = Array.isArray(data.output) ? data.output : [];
    for (const item of output) {
      const content = Array.isArray((item as Record<string, unknown>)?.content)
        ? ((item as Record<string, unknown>).content as Array<Record<string, unknown>>)
        : [];
      for (const block of content) {
        if (block.type === "output_text" && typeof block.text === "string" && block.text.trim()) {
          reply = block.text.trim();
          break;
        }
      }
      if (reply) break;
    }
    if (!reply && typeof data.output_text === "string") {
      reply = data.output_text.trim();
    }
  } else {
    const choices = Array.isArray(data.choices) ? data.choices : [];
    const first = choices[0] as { message?: { content?: string } } | undefined;
    reply = typeof first?.message?.content === "string" ? first.message.content.trim() : "";
  }
  if (!reply) {
    throw new ApiError("provider_empty", "模型服务未返回有效回复内容。");
  }
  return {
    reply,
    model,
    latencyMs: Math.max(1, Math.round(performance.now() - started)),
  };
}

function mapRadarDiagnostics(value: Record<string, unknown>): RadarDiagnostics {
  const object = (input: unknown): Record<string, unknown> =>
    input && typeof input === "object" ? input as Record<string, unknown> : {};
  const number = (input: unknown) => typeof input === "number" && Number.isFinite(input) ? input : 0;
  const string = (input: unknown) => typeof input === "string" ? input : "";
  const optional = (input: unknown) => typeof input === "string" && input ? input : undefined;
  const summary = object(value.summary);
  const scheduler = object(value.scheduler);
  const mapSource = (input: unknown): RadarSourceHealth => {
    const source = object(input);
    const status = string(source.status);
    return {
      id: string(source.id),
      name: string(source.name),
      kind: string(source.kind),
      region: string(source.region),
      trustLevel: string(source.trust_level),
      status: (["healthy", "failed", "stale", "never_scanned", "disabled", "degraded"].includes(status) ? status : "never_scanned") as RadarSourceHealth["status"],
      lastScannedAt: optional(source.last_scanned_at),
      lastError: optional(source.last_error),
      recentAttempts: number(source.recent_attempts),
      recentSuccessRate: typeof source.recent_success_rate === "number" ? source.recent_success_rate : undefined,
      lastSuccessAt: optional(source.last_success_at),
      discoveryCount: number(source.discovery_count),
      opportunityCount: number(source.opportunity_count),
      catalogLeadCount: number(source.catalog_lead_count),
    };
  };
  const rawScan = value.latest_scan ? object(value.latest_scan) : null;
  const errors = rawScan && Array.isArray(rawScan.errors) ? rawScan.errors.map((item) => {
    const error = object(item);
    return {
      sourceId: string(error.source_id),
      source: string(error.source),
      error: string(error.error),
      url: optional(error.url),
    };
  }) : [];
  return {
    generatedAt: string(value.generated_at),
    staleAfterMinutes: number(value.stale_after_minutes),
    summary: {
      totalSources: number(summary.total_sources),
      enabledSources: number(summary.enabled_sources),
      disabledSources: number(summary.disabled_sources),
      healthySources: number(summary.healthy_sources),
      failedSources: number(summary.failed_sources),
      staleSources: number(summary.stale_sources),
      neverScannedSources: number(summary.never_scanned_sources),
      degradedSources: number(summary.degraded_sources),
      totalDiscoveries: number(summary.total_discoveries),
      uniqueOpportunities: number(summary.unique_opportunities),
      unresolvedCatalogLeads: number(summary.unresolved_catalog_leads),
    },
    reminders: (Array.isArray(value.reminders) ? value.reminders : []).map((input) => {
      const row = object(input);
      return { opportunityId: string(row.opportunity_id), title: string(row.title), deadline: string(row.deadline), daysRemaining: number(row.days_remaining), threshold: number(row.threshold) };
    }),
    editionWatches: (() => {
      const edition = object(value.edition_watches);
      const watches = Array.isArray(edition.watches) ? edition.watches.map((input) => {
        const row = object(input);
        return { opportunityId: string(row.opportunity_id), followedTitle: string(row.followed_title), nextCheckAt: string(row.next_check_at), lastCheckedAt: optional(row.last_checked_at), lastStatus: string(row.last_status), lastResultCount: number(row.last_result_count), lastError: optional(row.last_error) };
      }) : [];
      const hits = Array.isArray(edition.hits) ? edition.hits.map((input) => {
        const row = object(input);
        return { id: string(row.id), opportunityId: string(row.opportunity_id), followedTitle: string(row.followed_title), title: string(row.title), canonicalUrl: string(row.canonical_url), evidenceUrl: string(row.evidence_url), deadline: optional(row.deadline), submissionDeadline: optional(row.submission_deadline), detectedAt: string(row.detected_at), matchScore: number(row.match_score), status: string(row.status) };
      }) : [];
      return { watches, hits };
    })(),
    scheduler: {
      enabled: scheduler.enabled === true,
      intervalMinutes: number(scheduler.interval_minutes),
      status: string(scheduler.status),
      nextRunAt: optional(scheduler.next_run_at),
      lastFinishedAt: optional(scheduler.last_finished_at),
      lastScanStatus: optional(scheduler.last_scan_status),
      lastError: optional(scheduler.last_error),
    },
    latestScan: rawScan ? {
      id: string(rawScan.id),
      status: string(rawScan.status),
      startedAt: optional(rawScan.started_at),
      finishedAt: optional(rawScan.finished_at),
      sourceCount: number(rawScan.source_count),
      discoveryCount: number(rawScan.discovery_count),
      opportunityCount: number(rawScan.opportunity_count),
      errorCount: number(rawScan.error_count),
      errors,
    } : undefined,
    attentionSources: Array.isArray(value.attention_sources) ? value.attention_sources.map(mapSource) : [],
    topSources: Array.isArray(value.top_sources) ? value.top_sources.map(mapSource) : [],
  };
}

function mapRadarOpportunity(value: Record<string, unknown>): RadarOpportunity {  const text = (key: string, fallback = "") => typeof value[key] === "string" ? value[key] as string : fallback;
  const optionalText = (key: string) => typeof value[key] === "string" && value[key] ? value[key] as string : undefined;
  const delivery = text("delivery_format", "unknown");
  const status = text("application_status", "not_applied");
  const review = text("review_status", "pending");
  const confidence = text("confidence", "medium");
  const deadlineStatus = text("deadline_status", "unknown");
  const eventStatus = text("event_status", "unknown");
  const sources = Array.isArray(value.sources) ? value.sources.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object").map((item) => ({
    sourceId: typeof item.source_id === "string" ? item.source_id : "",
    name: typeof item.name === "string" ? item.name : "",
    url: typeof item.url === "string" ? item.url : "",
    title: typeof item.title === "string" ? item.title : "",
    trustLevel: typeof item.trust_level === "string" ? item.trust_level : "",
    lastSeenAt: typeof item.last_seen_at === "string" ? item.last_seen_at : "",
    evidenceSnippet: typeof item.evidence_snippet === "string" ? item.evidence_snippet : "",
  })) : [];
  const eventLocation = text("event_location", delivery === "online" ? "" : text("geography", "地点待核实"));
  const shenzhen = text("shenzhen_status", delivery === "online" ? "not_applicable" : "unknown");
  return {
    id: text("id"),
    title: text("title", "未命名机会"),
    summary: text("summary"),
    category: text("category", "other"),
    organizer: text("organizer"),
    geography: text("geography", delivery === "online" ? "线上活动（无实体举办地）" : "地点待核实"),
    eventLocation,
    participationScope: optionalText("participation_scope"),
    organizerLocation: optionalText("organizer_location"),
    shenzhenStatus: (["yes", "no", "not_applicable"].includes(shenzhen) ? shenzhen : "unknown") as RadarOpportunity["shenzhenStatus"],
    deliveryFormat: (["offline", "hybrid", "online"].includes(delivery) ? delivery : "unknown") as RadarOpportunity["deliveryFormat"],
    startDate: optionalText("start_date"),
    eventEndDate: optionalText("event_end_date"),
    eventStartAt: optionalText("event_start_at"),
    eventEndAt: optionalText("event_end_at"),
    eventTimezone: optionalText("event_timezone"),
    datePrecision: optionalText("date_precision"),
    edition: optionalText("edition"),
    track: optionalText("track"),
    subEvent: optionalText("sub_event"),
    aliases: Array.isArray(value.aliases) ? value.aliases.filter((item): item is string => typeof item === "string") : [],
    registrationUrl: optionalText("registration_url"),
    registrationUrlStatus: optionalText("registration_url_status"),
    firstSeenAt: optionalText("first_seen_at"),
    lastVerifiedAt: optionalText("last_verified_at"),
    registrationStart: optionalText("registration_start"),
    deadline: optionalText("deadline"),
    submissionDeadline: optionalText("submission_deadline"),
    dateVerification: value.date_verification && typeof value.date_verification === "object" ? value.date_verification as Record<string, string> : undefined,
    resultDate: optionalText("result_date"),
    deadlineStatus: (["open", "closed"].includes(deadlineStatus) ? deadlineStatus : "unknown") as RadarOpportunity["deadlineStatus"],
    eligibility: text("eligibility"),
    benefits: text("benefits"),
    confidence: (["high", "low"].includes(confidence) ? confidence : "medium") as RadarOpportunity["confidence"],
    tags: Array.isArray(value.tags) ? value.tags.filter((item): item is string => typeof item === "string") : [],
    evidenceUrl: text("evidence_url"),
    evidenceSnippet: text("evidence_snippet"),
    reviewStatus: (["accepted", "rejected"].includes(review) ? review : "pending") as RadarOpportunity["reviewStatus"],
    applicationStatus: (["applied_pending", "accepted", "rejected"].includes(status) ? status : "not_applied") as ApplicationStatus,
    sourceName: text("source_name"),
    sourceTrustLevel: text("source_trust_level"),
    sourceCount: typeof value.source_count === "number" ? value.source_count : sources.length || 1,
    sources,
    valueScore: typeof value.value_score === "number" ? value.value_score : 0,
    priorityScore: typeof value.priority_score === "number" ? value.priority_score : typeof value.value_score === "number" ? value.value_score : 0,
    valueLevel: (["high", "strong", "watch", "low", "irrelevant"].includes(text("value_level")) ? text("value_level") : undefined) as RadarOpportunity["valueLevel"],
    valueLabel: optionalText("value_label"),
    valueReasons: Array.isArray(value.value_reasons) ? value.value_reasons.filter((item): item is string => typeof item === "string") : [],
    shortSummary: optionalText("short_summary"),
    eventCountry: optionalText("event_country"),
    isFollowed: value.is_followed === true,
    qualityScore: typeof value.quality_score === "number" ? value.quality_score : undefined,
    qualityLevel: (["complete", "good", "partial", "weak"].includes(text("quality_level")) ? text("quality_level") : undefined) as RadarOpportunity["qualityLevel"],
    qualityLabel: optionalText("quality_label"),
    qualityReasons: Array.isArray(value.quality_reasons) ? value.quality_reasons.filter((item): item is string => typeof item === "string") : [],
    hardwareExhibitionStatus: (["yes", "no", "unknown", "not_applicable"].includes(text("hardware_exhibition_status")) ? text("hardware_exhibition_status") : undefined) as RadarOpportunity["hardwareExhibitionStatus"],
    hardwareExhibitionEvidence: optionalText("hardware_exhibition_evidence"),
    lifecycleStatus: optionalText("lifecycle_status"),
    lifecycleLabel: optionalText("lifecycle_label"),
    participationFit: text("participation_fit", "needs_verification"),
    eventStatus: (["upcoming", "past"].includes(eventStatus) ? eventStatus : "unknown") as RadarOpportunity["eventStatus"],
    calendarSynced: value.calendar_synced === true,
  };
}
export const api = {
  startRadarScan: () => call<{ scan_id: string; status: string }>("start_radar_scan", undefined, () => ({ scan_id: "preview", status: "queued" })),

  listRadarCatalogLeads: () => call<{id:string; title:string; url:string; source_name:string; publisher_url:string; fetched_at:string; reason:string}[]>("list_radar_catalog_leads", undefined, () => []),

  getRadarDiagnostics: async () => {
    const payload = await call<Record<string, unknown>>("get_radar_diagnostics", undefined, () => ({}));
    return mapRadarDiagnostics(payload);
  },

  listRadarOpportunities: async () => {


    const rows = await call<Record<string, unknown>[]>("list_radar_opportunities", undefined, () => []);
    return rows.map(mapRadarOpportunity);
  },

  getRadarOpportunity: async (opportunityId: string) => {
    const row = await call<Record<string, unknown>>("get_radar_opportunity", { opportunityId }, () => { throw new Error("预览模式没有实时活动详情"); });
    return mapRadarOpportunity(row);
  },

  syncRadarOpportunity: (opportunity: RadarOpportunity) =>
    call<TimelineEvent[]>("sync_radar_opportunity", {
      opportunity: {
        id: opportunity.id,
        title: opportunity.title,
        summary: opportunity.summary,
        organizer: opportunity.organizer,
        geography: opportunity.geography,
        delivery_format: opportunity.deliveryFormat,
        registration_start: opportunity.registrationStart ?? null,
        deadline: opportunity.deadline ?? null,
        result_date: opportunity.resultDate ?? null,
        eligibility: opportunity.eligibility,
        benefits: opportunity.benefits,
        confidence: opportunity.confidence,
        review_status: opportunity.reviewStatus,
        application_status: opportunity.applicationStatus,
        evidence_url: opportunity.evidenceUrl,
        evidence_snippet: opportunity.evidenceSnippet,
        source_name: opportunity.sourceName,
        source_trust_level: opportunity.sourceTrustLevel,
      },
    }, () => []),

  updateRadarOpportunityDate: (opportunityId: string, kind: "registration_start" | "deadline" | "result_date", date: string | null) =>
    call<TimelineEvent[]>("update_radar_opportunity_date", { opportunityId, kind, date }, () => []),

  updateRadarApplicationStatus: (opportunityId: string, status: ApplicationStatus, note = "") =>
    call<TimelineEvent[]>("update_radar_application_status", { opportunityId, status, note }, () => []),


  bootstrap: () =>
    call<BootstrapPayload>("bootstrap", undefined, () => ({
      settings: previewSettingsStore.get(),
      today,
      online: navigator.onLine,
      wallpaperAttached: false,
      captureStatus: "browser_preview",
    })),

  screenMemoryProgress: () =>
    call<ScreenMemoryProgress>("screen_memory_progress", undefined, () => ({
      lastCaptureAt: null,
      pendingCount: 0,
      lastWriteAt: null,
    })),

  getMonth: (year: number, month: number) => {
    if (!Number.isInteger(year) || year < 1 || year > 9999 || !Number.isInteger(month) || month < 1 || month > 12) {
      throw new ApiError("validation_error", "月份参数无效");
    }
    return call<MonthRecord>("get_month", { year, month }, () => {
      const last = new Date(year, month, 0).getDate();
      return {
        year,
        month,
        days: Array.from({ length: last }, (_, index) => {
          const date = isoDate(new Date(year, month - 1, index + 1));
          return mockDay(date);
        }),
      };
    });
  },
  getDay: (date: string) => {
    validateDate(date);
    return call<DayRecord>("get_day", { date }, () => mockDay(date));
  },

  getEvent: (id: string) =>
    call<EventDetailRecord>("get_event", { id }, () => previewEventStore.getDetail(id)),

  getEvidenceImage: (id: string) =>
    call<string>("get_evidence_image", { id }, () => {
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="100%" height="100%" fill="#10182d"/><rect x="96" y="72" width="1088" height="576" rx="20" fill="#18233e" stroke="#364a78" stroke-width="2"/><rect x="132" y="112" width="1016" height="44" rx="10" fill="#1e2d4f"/><circle cx="158" cy="134" r="7" fill="#ef4444"/><circle cx="182" cy="134" r="7" fill="#f59e0b"/><circle cx="206" cy="134" r="7" fill="#10b981"/><text x="236" y="140" font-family="Segoe UI,Microsoft YaHei,sans-serif" font-size="16" fill="#9fb2d8">AURA 证据上下文快照</text><text x="640" y="325" text-anchor="middle" font-family="Segoe UI,Microsoft YaHei,sans-serif" font-size="30" font-weight="600" fill="#eef4ff">本地隐私加密截图预览</text><text x="640" y="376" text-anchor="middle" font-family="Segoe UI,Microsoft YaHei,sans-serif" font-size="18" fill="#95a8cc">浏览器体验模式不采集真实屏幕画面；在桌面客户端中将展示脱敏加密原图</text></svg>`;
      return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    }),

  search: (query: string) =>
    call<SearchResult[]>("search_events", { query }, () => {
      const normalized = query.trim().toLowerCase();
      return previewEventStore
        .all()
        .filter((event) =>
          [event.title, event.summary, event.project, event.date].some((field) =>
            field?.toLowerCase().includes(normalized),
          ),
        )
        .map((event) => ({
          id: `result-${event.id}`,
          eventId: event.id,
          kind: "event" as const,
          date: event.date,
          title: event.title,
          snippet: event.summary,
          badge: event.anchor ? "ANCHOR" : event.manual ? "MANUAL" : undefined,
        }));
    }),

  archiveAsset: (request: Record<string,unknown>) =>
    call<{ data?: string; hash?: string; last?: boolean; saved?: boolean }>("archive_asset", { request }, () => {
      throw new ApiError("desktop_required", "附件需要在桌面端查看");
    }),
  archiveDirectory: (job: string, offset: number, failedOnly: boolean) =>
    call<{ id: string; title: string; state: string; reason?: string; record?: string }[]>(
      "archive_directory", { job, offset, failedOnly }, () => [],
    ),
  archiveProgress: (pause?:string) =>
    call<import("../types").ArchiveProgress>("archive_progress",{pause:pause??null},()=>({jobs:[],bytes:0,missing:[]})),
  searchSourceRecords: (query: string, provider?: string, offset=0) =>
    call<SourceRecordSummary[]>(
      "search_source_records",
      { query, provider: provider ?? null, offset },
      () => [],
    ),

  getSourceRecord: (id: string) =>
    call<SourceRecordDetail>(
      "get_source_record",
      { id },
      () => { throw new ApiError("desktop_required", "对话详情需要在 AURA 桌面端查看。"); },
    ),

  deleteSourceRecord: (id: string) =>
    call<void>(
      "delete_source_record",
      { id },
      () => { throw new ApiError("desktop_required", "删除归档需要在 AURA 桌面端执行。"); },
    ),
  listMemories: (query = "", memoryType?: string, status = "active") =>
    call<MemorySummary[]>(
      "list_memories",
      { query, memoryType: memoryType ?? null, status },
      () => previewMemoryStore.list(query, memoryType, status),
    ),

  listEffectiveMemories: (query = "", memoryType?: string) =>
    call<MemorySummary[]>(
      "list_effective_memories",
      { query, memoryType: memoryType ?? null },
      () => previewMemoryStore.listEffective(query, memoryType),
    ),

  memoryCounts: () =>
    call<MemoryCounts>(
      "memory_counts",
      undefined,
      () => previewMemoryStore.counts(),
    ),

  getMemory: (id: string) =>
    call<MemoryDetail>("get_memory", { id }, () => previewMemoryStore.get(id)),

  createMemory: (input: MemoryCreateInput) =>
    call<MemoryDetail>("create_memory", { input }, () => previewMemoryStore.create(input)),

  updateMemory: (input: MemoryUpdateInput) =>
    call<MemoryDetail>("update_memory", { input }, () => previewMemoryStore.update(input)),

  deleteMemory: (id: string) =>
    call<void>("delete_memory", { id }, () => previewMemoryStore.delete(id)),

  linkMemorySource: (memoryId: string, sourceRecordId: string, sourceItemId?: string) =>
    call<MemoryDetail>("link_memory_source", {
      input: { memoryId, sourceRecordId, sourceItemId: sourceItemId ?? null },
    }, () => {
      throw new ApiError("desktop_required", "关联外部对话来源需要在 AURA 桌面端执行。");
    }),

  unlinkMemorySource: (memoryId: string, sourceId: string) =>
    call<MemoryDetail>("unlink_memory_source", { memoryId, sourceId }, () => {
      throw new ApiError("desktop_required", "移除记忆来源需要在 AURA 桌面端执行。");
    }),

  extractMemoryCandidates: (sourceRecordId: string) =>
    call<MemoryExtractionReport>("extract_memory_candidates", { sourceRecordId }, () => {
      throw new ApiError("desktop_required", "从对话归档自动提炼记忆需要在 AURA 桌面端执行。");
    }),

  reviewMemoryCandidate: (input: MemoryReviewInput) =>
    call<MemoryDetail>("review_memory_candidate", { input }, () => previewMemoryStore.review(input)),

  listProjects: (status = "all") =>
    call<ProjectSummary[]>("list_projects", { status }, () => previewProjectStore.list(status)),

  createProject: (input: ProjectCreateInput) =>
    call<ProjectGraphDetail>("create_project", { input }, () => previewProjectStore.create(input)),

  updateProject: (input: ProjectUpdateInput) =>
    call<ProjectGraphDetail>("update_project", { input }, () => previewProjectStore.update(input)),

  deleteProject: (id: string) =>
    call<void>("delete_project", { id }, () => previewProjectStore.delete(id)),

  getProjectGraph: (projectId: string) =>
    call<ProjectGraphDetail>("get_project_graph", { projectId }, () => previewProjectStore.get(projectId)),

  linkProjectItem: (input: ProjectLinkInput) =>
    call<ProjectGraphDetail>("link_project_item", { input }, () => previewProjectStore.linkItem(input)),

  unlinkProjectItem: (projectId: string, targetType: ProjectLinkInput["targetType"], targetId: string) =>
    call<ProjectGraphDetail>("unlink_project_item", { projectId, targetType, targetId }, () =>
      previewProjectStore.unlinkItem(projectId, targetType, targetId),
    ),

  upsertProjectEntity: (input: ProjectEntityInput) =>
    call<ProjectGraphDetail>("upsert_project_entity", { input }, () => previewProjectStore.upsertEntity(input)),

  detectProjectConflicts: (projectId?: string) =>
    call<MemoryConflictDetail[]>("detect_project_conflicts", { projectId: projectId ?? null }, () =>
      previewProjectStore.detectConflicts(projectId),
    ),

  resolveMemoryConflict: (input: MemoryConflictResolveInput) =>
    call<MemoryConflictDetail>("resolve_memory_conflict", { input }, () => previewProjectStore.resolveConflict(input)),

  listConnectors: () =>
    call<ConnectorRecord[]>("list_connectors", undefined, () => []),

  setConnectorStatus: (connectorId: string, status: "running" | "paused" | "revoked") =>
    call<ConnectorRecord>("set_connector_status", { connectorId, status }, () => {
      throw new ApiError("desktop_required", "管理连接器状态需要在 AURA 桌面端执行。");
    }),

  deleteConnector: (connectorId: string) =>
    call<void>("delete_connector", { connectorId }, () => {
      throw new ApiError("desktop_required", "断开连接器需要在 AURA 桌面端执行。");
    }),

  importOfficialAiExport: (input: OfficialExportImportInput) =>
    call<OfficialExportImportReport>("import_official_ai_export", { input, account:input.account??null }, () => {
      throw new ApiError("desktop_required", "导入官方导出文件需要在 AURA 桌面端执行。");
    }),

  configureObsidianVault: (input: ObsidianVaultConfigInput) =>
    call<ConnectorRecord>("configure_obsidian_vault", { input }, () => {
      throw new ApiError("desktop_required", "配置 Obsidian Vault 需要在 AURA 桌面端执行。");
    }),

  syncObsidianVault: (connectorId: string, forceRebuild = false) =>
    call<ObsidianSyncReport>("sync_obsidian_vault", { connectorId, forceRebuild }, () => {
      throw new ApiError("desktop_required", "同步 Obsidian Vault 需要在 AURA 桌面端执行。");
    }),

  searchObsidianNotes: (query = "", connectorId?: string, tag?: string) =>
    call<ObsidianNoteSummary[]>(
      "search_obsidian_notes",
      { query, connectorId: connectorId ?? null, tag: tag ?? null },
      () => [],
    ),

  getObsidianNote: (noteId: string) =>
    call<ObsidianNoteDetail>("get_obsidian_note", { noteId }, () => {
      throw new ApiError("desktop_required", "读取 Obsidian 笔记详情需要在 AURA 桌面端执行。");
    }),

  appendObsidianNote: (input: ObsidianAppendInput) =>
    call<ObsidianNoteDetail>("append_obsidian_note", { input }, () => {
      throw new ApiError("desktop_required", "向 Obsidian 笔记追加内容需要在 AURA 桌面端执行。");
    }),

  openObsidianNoteInOs: (noteId: string) =>
    call<void>("open_obsidian_note_in_os", { noteId }, () => undefined),


  semanticSearch: (query: string) =>
    call<SearchResult[]>("semantic_search", { query }, () => {
      const normalized = query.trim().toLowerCase();
      const all = previewEventStore.all();
      const direct = all.filter((event) =>
        [event.title, event.summary, event.project, event.date].some((field) =>
          field?.toLowerCase().includes(normalized),
        ),
      );
      return (direct.length > 0 ? direct : all.slice(0, 8)).map((event) => ({
        id: `semantic-${event.id}`,
        eventId: event.id,
        kind: "event" as const,
        date: event.date,
        title: event.title,
        snippet: event.summary,
        badge: event.anchor ? "ANCHOR" : event.manual ? "MANUAL" : undefined,
      }));
    }),

  createSchedule: (input: { date: string; start: string; title: string; summary?: string; project?: string }) => {
    validateDate(input.date);
    validateTime(input.start);
    return call<TimelineEvent>("create_schedule", { input }, () => previewEventStore.createSchedule(input));
  },

  createManualNote: (input: ManualNoteInput) => {
    validateDate(input.date);
    if (!input.content.trim()) throw new ApiError("validation_error", "补记内容不能为空");
    return call<TimelineEvent>("create_manual_note", { input }, () => previewEventStore.createManualNote(input));
  },

  updateEventContent: (id: string, content: string) =>
    call<EventDetailRecord>("update_event_content", { id, content }, () =>
      previewEventStore.updateEventContent(id, content),
    ),

  updateEvent: (event: TimelineEvent) => {
    validateDate(event.date);
    validateTime(event.start);
    if (event.end) validateTime(event.end);
    return call<TimelineEvent>("update_event", { event }, () => previewEventStore.updateEvent(event));
  },

  deleteEvent: (id: string, permanent = false) =>
    call<void>("delete_event", { id, permanent }, () => previewEventStore.deleteEvent(id, permanent)),

  restoreEvent: (id: string) => call<void>("restore_event", { id }, () => previewEventStore.restoreEvent(id)),

  listDeletedEvents: () => call<TimelineEvent[]>("list_deleted_events", undefined, () => previewEventStore.listDeleted()),

  deleteDay: (date: string, permanent = false) =>
    call<void>("delete_day", { date, permanent }, () => previewEventStore.deleteDay(date, permanent)),

  deleteSource: (source: string) =>
    call<void>("delete_source", { source }, () => previewEventStore.deleteSource(source)),

  mergeEvents: (ids: string[]) => {
    if (ids.length < 2 || new Set(ids).size !== ids.length) throw new ApiError("validation_error", "至少选择两个不同的事件进行合并");
    return call<TimelineEvent>("merge_events", { ids }, () => previewEventStore.mergeEvents(ids));
  },

  splitEvent: (id: string, atTime: string) => {
    if (!id.trim()) throw new ApiError("validation_error", "事件 ID 不能为空");
    validateTime(atTime);
    return call<TimelineEvent[]>("split_event", { id, atTime }, () => previewEventStore.splitEvent(id, atTime));
  },

  saveSettings: (settings: AppSettings) =>
    call<AppSettings>("save_settings", { settings }, () => previewSettingsStore.save(settings)),

  saveProvider: (input: ProviderInput) =>
    call<void>("save_provider", { input }, () => {
      previewSettingsStore.saveProvider(input);
    }),

  setRecordingPaused: (paused: boolean) =>
    call<void>("set_recording_paused", { paused }, () => {
      previewSettingsStore.setRecordingPaused(paused);
    }),

  desktopAgentChat: (
    message: string,
    history: DesktopChatMessage[] = [],
    todayEvents: Array<{ date: string; start_time: string; title: string }> = [],
  ) =>
    call<DesktopChatResult>(
      "desktop_agent_chat",
      { input: { message, history, todayEvents } },
      () => runBrowserConfiguredModelChat(message, history, todayEvents),
    ),

  enterInteraction: () => call<void>("enter_interaction", undefined, () => undefined),  activateWidget: (action: "timeline" | "capture" | "search") =>
    call<void>("activate_widget", { action }, () => undefined),
  exitInteraction: () => call<void>("exit_interaction", undefined, () => undefined),
  quitApp: () => call<void>("quit_app", undefined, () => undefined),
  runAnalysis: () => call<number>("run_analysis_now", undefined, () => 0),
  getUpdateStatus: () =>
    call<UpdateStatus>("get_update_status", undefined, () => ({
      currentVersion: "0.1.0",
      installedVersion: "Web 预览模式",
      sourceRoot: "",
      sourceAvailable: false,
      manifestAvailable: false,
      updateAvailable: false,
      changedFileCount: 0,
      changedFiles: [],
      message: "当前正在浏览器体验模式中运行；软件自动更新仅在 AURA 桌面客户端中提供。",
    })),

  startUpdate: () => call<string>("start_update"),

  discoverAuraDevices: (candidates?: string[]) =>
    call<DiscoveredAuraDevice[]>("discover_aura_devices", { candidates: candidates ?? null }, () => []),

  getDevicePairingStatus: () =>
    call<DevicePairingStatus>("get_device_pairing_status", undefined, () => ({
      configured: false,
      endpoint: null,
      hasKey: false,
    })),

  saveDevicePairing: (endpoint: string, key: string) =>
    call<DevicePairingSaveResult>("save_device_pairing", { endpoint, key }, () => {
      throw new ApiError("desktop_required", "写入加密配对凭据需要在 AURA 桌面客户端中执行。");
    }),

  claimDevicePairingCode: (endpoint: string, code: string) =>
    call<DevicePairingSaveResult>("claim_device_pairing_code", { endpoint, code }, () => {
      throw new ApiError("desktop_required", "6 位码安全配对需要在 AURA 桌面客户端中写入加密凭据。");
    }),

  updatePairedEndpoint: (endpoint: string) =>
    call<DevicePairingSaveResult>("update_paired_endpoint", { endpoint }, () => {
      throw new ApiError("desktop_required", "更新已配对设备地址需要在 AURA 桌面客户端中执行。");
    }),

  pickLocalFolder: (title?: string) =>
    call<string | null>("pick_local_folder", { title: title ?? null }, () => {
      throw new ApiError("desktop_required", "调用系统文件夹选择器需要在 AURA 桌面客户端中执行。");
    }),

  pickLocalFile: (title?: string, extensions?: string[]) =>
    call<string | null>("pick_local_file", { title: title ?? null, extensions: extensions ?? null }, () => {
      throw new ApiError("desktop_required", "调用系统文件选择器需要在 AURA 桌面客户端中执行。");
    }),

  deleteAllData: () => call<void>("delete_all_data", undefined, () => {
    previewEventStore.clearAll();
    previewSettingsStore.clearApiKey();
  }),
};

export function currentMonth(): { year: number; month: number } {
  const date = parseIsoDate(today);
  return { year: date.getFullYear(), month: date.getMonth() + 1 };
}

