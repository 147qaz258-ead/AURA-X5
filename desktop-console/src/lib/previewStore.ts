import type {
  AppSettings,
  DayRecord,
  EventDetailRecord,
  Evidence,
  ManualNoteInput,
  MemoryConflictDetail,
  MemoryConflictResolveInput,
  MemoryCounts,
  MemoryCreateInput,
  MemoryDetail,
  MemoryRecord,
  MemoryReviewInput,
  MemoryRevision,
  MemorySummary,
  MemoryUpdateInput,
  ProjectCreateInput,
  ProjectEntity,
  ProjectEntityInput,
  ProjectGraphDetail,
  ProjectLinkInput,
  ProjectRecord,
  ProjectSummary,
  ProjectUpdateInput,
  ProviderInput,
  TimelineEvent,
} from "../types";
import { isoDate, moveDay } from "./calendar";

const MEMORY_STORAGE_KEY = "aura.preview.memories.v1";
const PROJECT_STORAGE_KEY = "aura.preview.projects.v1";
const EVENT_STORAGE_KEY = "aura.preview.events.v1";
const EVENT_CONTENT_STORAGE_KEY = "aura.preview.event_contents.v1";
const SETTINGS_STORAGE_KEY = "aura.preview.settings.v1";
const PROVIDER_SESSION_KEY = "aura.preview.provider_key.v1";

interface StoredMemory {
  memory: MemoryRecord;
  revisions: MemoryRevision[];
}

interface StoredProject {
  project: ProjectRecord;
  memoryIds: string[];
  entities: ProjectEntity[];
  conflicts: MemoryConflictDetail[];
}

function safeRead<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as T;
    return parsed ?? fallback;
  } catch {
    return fallback;
  }
}

function safeWrite<T>(key: string, value: T): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore quota/private-mode errors; in-memory state still works for the session.
  }
}

let memoryCache: StoredMemory[] | null = null;
let projectCache: StoredProject[] | null = null;
let eventCache: TimelineEvent[] | null = null;
let eventContentCache: Record<string, string> | null = null;
let settingsCache: AppSettings | null = null;

function browserOnboarded(): boolean {
  try {
    return window.localStorage.getItem("timeline-onboarded") === "1" || new URLSearchParams(window.location.search).has("demo");
  } catch {
    return false;
  }
}

export function buildDefaultPreviewSettings(): AppSettings {
  return {
    onboardingComplete: browserOnboarded(),
    recordingPaused: false,
    captureIntervalSeconds: 60,
    screenshotRetentionDays: 7,
    captureAllMonitors: false,
    iconSafeArea: "left",
    reducedMotion: false,
    launchOnStartup: true,
    activationShortcut: "Ctrl+Shift+T",
    provider: {
      kind: "openai_compatible",
      baseUrl: "",
      model: "",
      hasApiKey: Boolean(readPreviewProviderApiKey()),
      capabilities: {
        imageInput: true,
        structuredOutput: true,
        storageControl: true,
        maxImages: 6,
        maxBytes: 20 * 1024 * 1024,
        timeoutSeconds: 90,
      },
    },
    privacyRules: [
      { id: "password", kind: "process", pattern: "1Password|KeePass|Bitwarden", enabled: true },
      { id: "payment", kind: "title", pattern: "银行|支付|bank|payment", enabled: true },
      { id: "private", kind: "title", pattern: "无痕|InPrivate|Incognito", enabled: true },
    ],
  };
}

export function readPreviewProviderApiKey(): string {
  try {
    return window.sessionStorage.getItem(PROVIDER_SESSION_KEY)?.trim() ?? "";
  } catch {
    return "";
  }
}

function writePreviewProviderApiKey(apiKey: string): void {
  try {
    const clean = apiKey.trim();
    if (clean) window.sessionStorage.setItem(PROVIDER_SESSION_KEY, clean);
    else window.sessionStorage.removeItem(PROVIDER_SESSION_KEY);
  } catch {
    // ignore storage errors
  }
}

function mergeStoredSettings(raw: Partial<AppSettings> | null): AppSettings {
  const base = buildDefaultPreviewSettings();
  if (!raw || typeof raw !== "object") return base;
  const merged: AppSettings = {
    ...base,
    ...raw,
    onboardingComplete: Boolean(raw.onboardingComplete) || browserOnboarded(),
    captureIntervalSeconds:
      typeof raw.captureIntervalSeconds === "number" && Number.isFinite(raw.captureIntervalSeconds) && raw.captureIntervalSeconds >= 10
        ? raw.captureIntervalSeconds
        : base.captureIntervalSeconds,
    screenshotRetentionDays:
      typeof raw.screenshotRetentionDays === "number" && Number.isFinite(raw.screenshotRetentionDays)
        ? raw.screenshotRetentionDays
        : base.screenshotRetentionDays,
    provider: {
      ...base.provider,
      ...(raw.provider ?? {}),
      hasApiKey: Boolean(readPreviewProviderApiKey()) || Boolean(raw.provider?.hasApiKey),
      capabilities: {
        ...base.provider.capabilities,
        ...(raw.provider?.capabilities ?? {}),
      },
    },
    privacyRules: Array.isArray(raw.privacyRules) && raw.privacyRules.length > 0 ? raw.privacyRules : base.privacyRules,
  };
  return merged;
}

export const previewSettingsStore = {
  get(): AppSettings {
    if (!settingsCache) {
      const stored = safeRead<Partial<AppSettings> | null>(SETTINGS_STORAGE_KEY, null);
      settingsCache = mergeStoredSettings(stored);
    } else {
      settingsCache.onboardingComplete = settingsCache.onboardingComplete || browserOnboarded();
      settingsCache.provider.hasApiKey = Boolean(readPreviewProviderApiKey()) || settingsCache.provider.hasApiKey;
    }
    return structuredClone(settingsCache);
  },

  save(next: AppSettings): AppSettings {
    const sanitized = mergeStoredSettings(next);
    sanitized.onboardingComplete = Boolean(next.onboardingComplete);
    settingsCache = sanitized;
    safeWrite(SETTINGS_STORAGE_KEY, sanitized);
    try {
      window.localStorage.setItem("timeline-onboarded", sanitized.onboardingComplete ? "1" : "0");
    } catch {
      // ignore
    }
    return structuredClone(sanitized);
  },

  saveProvider(input: ProviderInput): AppSettings {
    const current = this.get();
    if (input.apiKey && input.apiKey.trim()) {
      writePreviewProviderApiKey(input.apiKey.trim());
    }
    const updated: AppSettings = {
      ...current,
      provider: {
        ...current.provider,
        kind: input.kind,
        baseUrl: input.baseUrl.trim(),
        model: input.model.trim(),
        hasApiKey: Boolean(readPreviewProviderApiKey()) || current.provider.hasApiKey,
      },
    };
    return this.save(updated);
  },

  setRecordingPaused(paused: boolean): AppSettings {
    const current = this.get();
    return this.save({ ...current, recordingPaused: paused });
  },

  clearApiKey(): void {
    writePreviewProviderApiKey("");
    const current = this.get();
    this.save({
      ...current,
      provider: { ...current.provider, hasApiKey: false },
    });
  },
};

function buildSeedEvents(): TimelineEvent[] {
  const today = isoDate(new Date());
  const earlierDate = moveDay(today, -2);
  const demoEvents: TimelineEvent[] = [
    {
      id: "event-design",
      date: today,
      title: "确定日历是第一界面",
      summary: "收敛个人时间记忆产品的核心交互，并确认月历作为默认入口。",
      start: "09:20",
      end: "10:05",
      confidence: "high",
      importance: 95,
      project: "AURA 工作空间",
      anchor: "关键节点",
      manual: false,
      evidenceCount: 3,
      evidenceTypes: ["screenshot", "window", "file"],
    },
    {
      id: "event-prototype",
      date: today,
      title: "完成交互壁纸原型",
      summary: "建立月历主视图、右侧日详情与证据回溯的第一版界面。",
      start: "14:10",
      end: "16:25",
      confidence: "high",
      importance: 82,
      project: "AURA 工作空间",
      manual: false,
      evidenceCount: 2,
      evidenceTypes: ["screenshot", "window"],
    },
    {
      id: "event-privacy",
      date: today,
      title: "整理截图隐私规则",
      summary: "加入敏感应用排除、暂停采集与七天原图保留策略。",
      start: "20:40",
      confidence: "medium",
      importance: 64,
      project: "AURA 工作空间",
      manual: false,
      evidenceCount: 2,
      evidenceTypes: ["screenshot", "window"],
    },
  ];
  const earlierEvents: TimelineEvent[] = [
    {
      ...demoEvents[1],
      id: "event-research",
      date: earlierDate,
      title: "调研 Windows 壁纸宿主",
      summary: "验证桌面窗口层级、DPI 和 Explorer 重启后的恢复路径。",
      start: "11:15",
      end: "12:30",
      confidence: "high",
      importance: 76,
      evidenceCount: 2,
    },
  ];
  const hasDemoQuery = typeof location !== "undefined" && new URLSearchParams(location.search).has("demo");
  if (!hasDemoQuery) return [...demoEvents, ...earlierEvents];
  const samples = [
    [1, "月度计划", "日程"], [3, "训练视觉模型"], [4, "原型评审", "日程"],
    [6, "完成硬件选型", "关键节点"], [8, "整理调研笔记"], [8, "产品周会", "日程"],
    [10, "机器人挑战赛", "报名开始"], [15, "交互设计评审", "日程"],
    [17, "传感器联调", "日程"], [18, "创新设计大赛", "报名截止"],
    [20, "版本发布", "关键节点"], [22, "团队周会", "日程"], [24, "开源创意赛", "结果公布"],
    [26, "周末徒步", "日程"], [28, "月度复盘", "日程"],
  ] as const;
  const extras = samples.flatMap(([day, title, anchor], index) => {
    const date = today.slice(0, 8) + String(day).padStart(2, "0");
    if ([today, earlierDate].includes(date)) return [];
    const contest = anchor && anchor !== "日程" && anchor !== "关键节点";
    return [{
      date, title, anchor, id: "preview-" + index, project: contest ? "赛事计划" : undefined,
      deliveryFormat: contest ? "online" : undefined, summary: "演示记录 · " + title,
      start: index % 2 ? "14:30" : "10:00", manual: true, evidenceCount: 0,
      evidenceTypes: [], confidence: "high", importance: 70,
    } satisfies TimelineEvent];
  });
  return [...demoEvents, ...earlierEvents, ...extras];
}

function getEvents(): TimelineEvent[] {
  if (!eventCache) {
    const stored = safeRead<TimelineEvent[] | null>(EVENT_STORAGE_KEY, null);
    if (Array.isArray(stored)) {
      eventCache = stored;
    } else {
      eventCache = buildSeedEvents();
      safeWrite(EVENT_STORAGE_KEY, eventCache);
    }
  }
  return eventCache;
}

function saveEvents(items: TimelineEvent[]): void {
  eventCache = items;
  safeWrite(EVENT_STORAGE_KEY, items);
}

function getEventContents(): Record<string, string> {
  if (!eventContentCache) {
    eventContentCache = safeRead<Record<string, string>>(EVENT_CONTENT_STORAGE_KEY, {});
  }
  return eventContentCache;
}

function saveEventContents(map: Record<string, string>): void {
  eventContentCache = map;
  safeWrite(EVENT_CONTENT_STORAGE_KEY, map);
}

function sortEventsChronologically(items: TimelineEvent[]): TimelineEvent[] {
  return [...items].sort((a, b) => {
    const dateCmp = a.date.localeCompare(b.date);
    if (dateCmp !== 0) return dateCmp;
    const startCmp = (a.start || "00:00").localeCompare(b.start || "00:00");
    if (startCmp !== 0) return startCmp;
    return a.id.localeCompare(b.id);
  });
}

function buildPreviewEvidence(event: TimelineEvent): Evidence[] {
  const count = Math.max(event.evidenceCount, event.evidenceTypes.length > 0 ? 1 : 0);
  return Array.from({ length: count }, (_, index) => {
    const type = event.evidenceTypes[index % Math.max(1, event.evidenceTypes.length)] ?? "manual";
    const source =
      type === "screenshot"
        ? "屏幕截图"
        : type === "window"
          ? "窗口活动"
          : type === "file"
            ? "文档变更"
            : type === "web"
              ? "网页浏览"
              : "本地记录";
    const snippet =
      type === "screenshot"
        ? `在 ${event.date} ${event.start} 捕获到与「${event.title}」相关的画面上下文。`
        : type === "window"
          ? `活动窗口记录：${event.project ?? "AURA 工作空间"} · ${event.title}`
          : event.summary || `用户在 ${event.date} ${event.start} 手动记录。`;
    return {
      id: `${event.id}-evidence-${index}`,
      eventId: event.id,
      type,
      source,
      timestamp: `${event.date}T${event.start || "09:00"}:00+08:00`,
      snippet,
      available: true,
      expiresAt: type === "screenshot" ? isoDate(new Date(Date.now() + 6 * 86_400_000)) : undefined,
    };
  });
}

export const previewEventStore = {
  all(): TimelineEvent[] {
    return sortEventsChronologically(getEvents().filter((item) => !item.deletedAt));
  },

  day(date: string): DayRecord {
    const events = sortEventsChronologically(
      getEvents().filter((event) => event.date === date && !event.deletedAt),
    );
    return {
      date,
      summary:
        events.length > 0
          ? `今天主要围绕 ${events[0].project ?? "个人记录"} 展开，完成了 ${events
              .slice(0, 2)
              .map((event) => event.title)
              .join("、")}。`
          : "",
      density: Math.min(3, events.length) as 0 | 1 | 2 | 3,
      highlights: events.slice(0, 3).map((event) => event.title),
      events,
      pendingCount: events.filter((event) => event.confidence !== "high").length,
    };
  },

  getDetail(id: string): EventDetailRecord {
    const items = getEvents();
    const event = items.find((item) => item.id === id) ?? items[0];
    const contents = getEventContents();
    return {
      event: structuredClone(event),
      content: contents[event.id] ?? "",
      evidence: buildPreviewEvidence(event),
    };
  },

  createSchedule(input: { date: string; start: string; title: string; summary?: string; project?: string }): TimelineEvent {
    const event: TimelineEvent = {
      id: crypto.randomUUID(),
      date: input.date,
      start: input.start,
      title: input.title.trim(),
      summary: input.summary?.trim() ?? "",
      project: input.project?.trim() || undefined,
      confidence: "high",
      importance: 70,
      anchor: "日程",
      manual: true,
      evidenceCount: 1,
      evidenceTypes: ["manual"],
    };
    saveEvents(sortEventsChronologically([...getEvents(), event]));
    return structuredClone(event);
  },

  createManualNote(input: ManualNoteInput): TimelineEvent {
    const event: TimelineEvent = {
      id: crypto.randomUUID(),
      date: input.date,
      title: input.content.slice(0, 28),
      summary: input.content,
      start: new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false }).format(
        new Date(),
      ),
      confidence: "high",
      importance: input.isAnchor ? 90 : 55,
      anchor: input.isAnchor ? "关键节点" : undefined,
      manual: true,
      evidenceCount: 1,
      evidenceTypes: ["manual"],
    };
    saveEvents(sortEventsChronologically([...getEvents(), event]));
    return structuredClone(event);
  },

  updateEvent(event: TimelineEvent): TimelineEvent {
    const next = sortEventsChronologically(
      getEvents().map((item) => (item.id === event.id ? { ...event } : item)),
    );
    saveEvents(next);
    return structuredClone(event);
  },

  updateEventContent(id: string, content: string): EventDetailRecord {
    const contents = { ...getEventContents(), [id]: content };
    saveEventContents(contents);
    return this.getDetail(id);
  },

  deleteEvent(id: string, permanent = false): void {
    const next = permanent
      ? getEvents().filter((item) => item.id !== id)
      : getEvents().map((item) => (item.id === id ? { ...item, deletedAt: new Date().toISOString() } : item));
    saveEvents(next);
  },

  restoreEvent(id: string): void {
    saveEvents(
      sortEventsChronologically(
        getEvents().map((item) => (item.id === id ? { ...item, deletedAt: undefined } : item)),
      ),
    );
  },

  listDeleted(): TimelineEvent[] {
    return getEvents().filter((item) => Boolean(item.deletedAt));
  },

  deleteDay(date: string, permanent = false): void {
    const next = permanent
      ? getEvents().filter((item) => item.date !== date)
      : getEvents().map((item) => (item.date === date ? { ...item, deletedAt: new Date().toISOString() } : item));
    saveEvents(next);
  },

  deleteSource(source: string): void {
    const next =
      source === "快速补记" || source === "本地记录"
        ? getEvents().filter((event) => !event.manual)
        : source === "屏幕截图"
          ? getEvents().filter((event) => event.manual)
          : getEvents();
    saveEvents(next);
  },

  mergeEvents(ids: string[]): TimelineEvent {
    const items = getEvents();
    const selected = sortEventsChronologically(items.filter((item) => ids.includes(item.id) && !item.deletedAt));
    if (selected.length < 2) throw new Error("至少选择两个事件");
    const merged: TimelineEvent = {
      ...selected[0],
      id: crypto.randomUUID(),
      title: selected.map((item) => item.title).join(" / "),
      summary: selected.map((item) => item.summary).filter(Boolean).join("\n"),
      evidenceCount: selected.reduce((sum, item) => sum + item.evidenceCount, 0),
      evidenceTypes: [...new Set(selected.flatMap((item) => item.evidenceTypes))],
    };
    const next = sortEventsChronologically([
      ...items.map((item) => (ids.includes(item.id) ? { ...item, deletedAt: new Date().toISOString() } : item)),
      merged,
    ]);
    saveEvents(next);
    return structuredClone(merged);
  },

  splitEvent(id: string, atTime: string): TimelineEvent[] {
    const items = getEvents();
    const item = items.find((event) => event.id === id);
    if (!item) throw new Error("找不到事件");
    const second: TimelineEvent = { ...item, id: crypto.randomUUID(), title: `${item.title}（续）`, start: atTime };
    const first: TimelineEvent = { ...item, end: atTime };
    saveEvents(sortEventsChronologically([...items.filter((event) => event.id !== id), first, second]));
    return [structuredClone(first), structuredClone(second)];
  },

  clearAll(): void {
    saveEvents([]);
    saveEventContents({});
  },
};

function getMemories(): StoredMemory[] {
  if (!memoryCache) {
    memoryCache = safeRead<StoredMemory[]>(MEMORY_STORAGE_KEY, []);
  }
  return memoryCache;
}

function saveMemories(items: StoredMemory[]): void {
  memoryCache = items;
  safeWrite(MEMORY_STORAGE_KEY, items);
}

function getProjects(): StoredProject[] {
  if (!projectCache) {
    projectCache = safeRead<StoredProject[]>(PROJECT_STORAGE_KEY, []);
  }
  return projectCache;
}

function saveProjects(items: StoredProject[]): void {
  projectCache = items;
  safeWrite(PROJECT_STORAGE_KEY, items);
}

export function resetPreviewStore(): void {
  memoryCache = [];
  projectCache = [];
  eventCache = null;
  eventContentCache = {};
  settingsCache = null;
  try {
    window.localStorage.removeItem(MEMORY_STORAGE_KEY);
    window.localStorage.removeItem(PROJECT_STORAGE_KEY);
    window.localStorage.removeItem(EVENT_STORAGE_KEY);
    window.localStorage.removeItem(EVENT_CONTENT_STORAGE_KEY);
    window.localStorage.removeItem(SETTINGS_STORAGE_KEY);
    window.sessionStorage.removeItem(PROVIDER_SESSION_KEY);
  } catch {
    // ignore
  }
}

function toMemorySummary(entry: StoredMemory): MemorySummary {
  const { content, ...rest } = entry.memory;
  return {
    ...rest,
    preview: content.slice(0, 140),
  };
}

function toMemoryDetail(entry: StoredMemory): MemoryDetail {
  return {
    memory: structuredClone(entry.memory),
    sources: [],
    revisions: structuredClone(entry.revisions),
    possibleDuplicates: [],
  };
}

export const previewMemoryStore = {
  list(query = "", memoryType?: string, status = "active"): MemorySummary[] {
    const q = query.trim().toLowerCase();
    return getMemories()
      .filter((item) => {
        const m = item.memory;
        if (status === "rejected") {
          if (m.reviewStatus !== "rejected") return false;
        } else if (status !== "all") {
          if (m.status !== status || m.reviewStatus === "rejected") return false;
        }
        if (memoryType && m.memoryType !== memoryType) return false;
        if (!q) return true;
        return [m.title, m.content, m.projectName ?? ""].some((field) =>
          field.toLowerCase().includes(q),
        );
      })
      .sort((a, b) => b.memory.updatedAt.localeCompare(a.memory.updatedAt))
      .map(toMemorySummary);
  },

  listEffective(query = "", memoryType?: string): MemorySummary[] {
    return this.list(query, memoryType, "active");
  },

  counts(): MemoryCounts {
    const items = getMemories();
    return {
      pendingReview: items.filter((i) => i.memory.status === "pending_review" && i.memory.reviewStatus !== "rejected").length,
      active: items.filter((i) => i.memory.status === "active" && i.memory.reviewStatus !== "rejected").length,
      archived: items.filter((i) => i.memory.status === "archived" && i.memory.reviewStatus !== "rejected").length,
      rejected: items.filter((i) => i.memory.reviewStatus === "rejected").length,
    };
  },

  get(id: string): MemoryDetail {
    const found = getMemories().find((i) => i.memory.id === id);
    if (!found) throw new Error("未找到该条记忆记录。");
    return toMemoryDetail(found);
  },

  create(input: MemoryCreateInput): MemoryDetail {
    const now = new Date().toISOString();
    const id = `mem-${crypto.randomUUID()}`;
    const memory: MemoryRecord = {
      id,
      title: input.title.trim(),
      content: input.content.trim(),
      memoryType: input.memoryType,
      status: "active",
      reviewStatus: "user_authored",
      confidence: input.confidence,
      projectName: input.projectName?.trim() || undefined,
      extractionMethod: "manual",
      extractionModel: null,
      promptVersion: null,
      revision: 1,
      createdAt: now,
      updatedAt: now,
      sourceCount: 0,
    };
    const revision: MemoryRevision = {
      revision: 1,
      title: memory.title,
      content: memory.content,
      memoryType: memory.memoryType,
      status: memory.status,
      reviewStatus: memory.reviewStatus,
      confidence: memory.confidence,
      projectName: memory.projectName,
      changedAt: now,
      changeReason: "手动创建",
    };
    const entry: StoredMemory = { memory, revisions: [revision] };
    saveMemories([entry, ...getMemories()]);
    return toMemoryDetail(entry);
  },

  update(input: MemoryUpdateInput): MemoryDetail {
    const items = getMemories();
    const index = items.findIndex((i) => i.memory.id === input.id);
    if (index < 0) throw new Error("未找到需要更新的记忆。");
    const current = items[index];
    const now = new Date().toISOString();
    const nextRev = current.memory.revision + 1;
    const updated: MemoryRecord = {
      ...current.memory,
      title: input.title.trim(),
      content: input.content.trim(),
      memoryType: input.memoryType,
      status: input.status,
      confidence: input.confidence,
      projectName: input.projectName?.trim() || undefined,
      revision: nextRev,
      updatedAt: now,
    };
    const revision: MemoryRevision = {
      revision: nextRev,
      title: updated.title,
      content: updated.content,
      memoryType: updated.memoryType,
      status: updated.status,
      reviewStatus: updated.reviewStatus,
      confidence: updated.confidence,
      projectName: updated.projectName,
      changedAt: now,
      changeReason: input.changeReason?.trim() || "手动编辑",
    };
    const nextEntry: StoredMemory = {
      memory: updated,
      revisions: [revision, ...current.revisions],
    };
    const nextList = [...items];
    nextList[index] = nextEntry;
    saveMemories(nextList);
    return toMemoryDetail(nextEntry);
  },

  delete(id: string): void {
    saveMemories(getMemories().filter((i) => i.memory.id !== id));
    const projects = getProjects().map((p) => ({
      ...p,
      memoryIds: p.memoryIds.filter((mid) => mid !== id),
    }));
    saveProjects(projects);
  },

  review(input: MemoryReviewInput): MemoryDetail {
    const items = getMemories();
    const index = items.findIndex((i) => i.memory.id === input.id);
    if (index < 0) throw new Error("未找到待审核的记忆。");
    const current = items[index];
    const now = new Date().toISOString();
    const nextRev = current.memory.revision + 1;
    const rejected = input.action === "reject";
    const updated: MemoryRecord = {
      ...current.memory,
      title: input.title?.trim() || current.memory.title,
      content: input.content?.trim() || current.memory.content,
      memoryType: input.memoryType ?? current.memory.memoryType,
      confidence: input.confidence ?? current.memory.confidence,
      projectName: input.projectName !== undefined ? input.projectName.trim() || undefined : current.memory.projectName,
      status: rejected ? "archived" : "active",
      reviewStatus: rejected ? "rejected" : "confirmed",
      revision: nextRev,
      updatedAt: now,
    };
    const nextEntry: StoredMemory = {
      memory: updated,
      revisions: [
        {
          revision: nextRev,
          title: updated.title,
          content: updated.content,
          memoryType: updated.memoryType,
          status: updated.status,
          reviewStatus: updated.reviewStatus,
          confidence: updated.confidence,
          projectName: updated.projectName,
          changedAt: now,
          changeReason: input.reviewNote?.trim() || (rejected ? "审核拒绝" : "审核确认"),
        },
        ...current.revisions,
      ],
    };
    const nextList = [...items];
    nextList[index] = nextEntry;
    saveMemories(nextList);
    return toMemoryDetail(nextEntry);
  },
};

function buildProjectDetail(entry: StoredProject): ProjectGraphDetail {
  const allMemories = getMemories();
  const linkedMemories = allMemories
    .filter(
      (m) =>
        entry.memoryIds.includes(m.memory.id) ||
        (m.memory.projectName && m.memory.projectName.toLowerCase() === entry.project.name.toLowerCase()),
    )
    .map(toMemorySummary);

  return {
    project: structuredClone(entry.project),
    memories: linkedMemories,
    sources: [],
    events: [],
    entities: structuredClone(entry.entities),
    conflicts: structuredClone(entry.conflicts),
    timeline: linkedMemories.map((m) => ({
      id: `tl-${m.id}`,
      targetType: "memory" as const,
      targetId: m.id,
      title: m.title,
      summary: m.preview,
      timestamp: m.updatedAt,
      date: m.updatedAt.slice(0, 10),
      badge: "记忆",
      sourceUrl: null,
      locked: false,
    })),
  };
}

export const previewProjectStore = {
  list(status = "all"): ProjectSummary[] {
    const allMemories = getMemories();
    return getProjects()
      .filter((item) => status === "all" || item.project.status === status)
      .sort((a, b) => b.project.updatedAt.localeCompare(a.project.updatedAt))
      .map((item) => {
        const memCount = allMemories.filter(
          (m) =>
            item.memoryIds.includes(m.memory.id) ||
            (m.memory.projectName && m.memory.projectName.toLowerCase() === item.project.name.toLowerCase()),
        ).length;
        return {
          ...structuredClone(item.project),
          memoryCount: memCount,
          sourceRecordCount: 0,
          eventCount: 0,
          entityCount: item.entities.length,
          openConflictCount: item.conflicts.filter((c) => c.status === "open").length,
        };
      });
  },

  get(projectId: string): ProjectGraphDetail {
    const found = getProjects().find((p) => p.project.id === projectId);
    if (!found) throw new Error("未找到该项目。");
    return buildProjectDetail(found);
  },

  create(input: ProjectCreateInput): ProjectGraphDetail {
    const now = new Date().toISOString();
    const project: ProjectRecord = {
      id: `proj-${crypto.randomUUID()}`,
      name: input.name.trim(),
      aliases: (input.aliases ?? []).map((a) => a.trim()).filter(Boolean),
      status: "active",
      description: input.description?.trim() ?? "",
      goal: input.goal?.trim() ?? "",
      createdAt: now,
      updatedAt: now,
    };
    const entry: StoredProject = {
      project,
      memoryIds: [],
      entities: [],
      conflicts: [],
    };
    saveProjects([entry, ...getProjects()]);
    return buildProjectDetail(entry);
  },

  update(input: ProjectUpdateInput): ProjectGraphDetail {
    const items = getProjects();
    const index = items.findIndex((p) => p.project.id === input.id);
    if (index < 0) throw new Error("未找到需要更新的项目。");
    const nextEntry: StoredProject = {
      ...items[index],
      project: {
        ...items[index].project,
        name: input.name.trim(),
        aliases: (input.aliases ?? []).map((a) => a.trim()).filter(Boolean),
        status: input.status,
        description: input.description?.trim() ?? "",
        goal: input.goal?.trim() ?? "",
        updatedAt: new Date().toISOString(),
      },
    };
    const nextList = [...items];
    nextList[index] = nextEntry;
    saveProjects(nextList);
    return buildProjectDetail(nextEntry);
  },

  delete(id: string): void {
    saveProjects(getProjects().filter((p) => p.project.id !== id));
  },

  linkItem(input: ProjectLinkInput): ProjectGraphDetail {
    const items = getProjects();
    const index = items.findIndex((p) => p.project.id === input.projectId);
    if (index < 0) throw new Error("未找到该项目。");
    const current = items[index];
    const memoryIds =
      input.targetType === "memory" && !current.memoryIds.includes(input.targetId)
        ? [...current.memoryIds, input.targetId]
        : current.memoryIds;
    const nextEntry: StoredProject = {
      ...current,
      memoryIds,
      project: { ...current.project, updatedAt: new Date().toISOString() },
    };
    const nextList = [...items];
    nextList[index] = nextEntry;
    saveProjects(nextList);
    return buildProjectDetail(nextEntry);
  },

  unlinkItem(projectId: string, targetType: ProjectLinkInput["targetType"], targetId: string): ProjectGraphDetail {
    const items = getProjects();
    const index = items.findIndex((p) => p.project.id === projectId);
    if (index < 0) throw new Error("未找到该项目。");
    const current = items[index];
    const nextEntry: StoredProject = {
      ...current,
      memoryIds: targetType === "memory" ? current.memoryIds.filter((id) => id !== targetId) : current.memoryIds,
      entities: targetType === "entity" ? current.entities.filter((e) => e.id !== targetId) : current.entities,
      project: { ...current.project, updatedAt: new Date().toISOString() },
    };
    const nextList = [...items];
    nextList[index] = nextEntry;
    saveProjects(nextList);
    return buildProjectDetail(nextEntry);
  },

  upsertEntity(input: ProjectEntityInput): ProjectGraphDetail {
    const items = getProjects();
    const index = items.findIndex((p) => p.project.id === input.projectId);
    if (index < 0) throw new Error("未找到该项目。");
    const current = items[index];
    const entity: ProjectEntity = {
      id: `ent-${crypto.randomUUID()}`,
      entityType: input.entityType,
      canonicalName: input.canonicalName.trim(),
      notes: input.notes?.trim() ?? "",
      relationType: input.relationType?.trim() || "related_to",
      createdAt: new Date().toISOString(),
    };
    const nextEntry: StoredProject = {
      ...current,
      entities: [entity, ...current.entities],
      project: { ...current.project, updatedAt: new Date().toISOString() },
    };
    const nextList = [...items];
    nextList[index] = nextEntry;
    saveProjects(nextList);
    return buildProjectDetail(nextEntry);
  },

  detectConflicts(projectId?: string): MemoryConflictDetail[] {
    if (!projectId) return [];
    const found = getProjects().find((p) => p.project.id === projectId);
    return found ? structuredClone(found.conflicts) : [];
  },

  resolveConflict(input: MemoryConflictResolveInput): MemoryConflictDetail {
    const items = getProjects();
    for (const p of items) {
      const target = p.conflicts.find((c) => c.id === input.conflictId);
      if (target) {
        target.status = input.resolution;
        target.resolutionNote = input.resolutionNote ?? null;
        target.resolvedAt = new Date().toISOString();
        saveProjects(items);
        return structuredClone(target);
      }
    }
    throw new Error("未找到该冲突记录。");
  },
};
