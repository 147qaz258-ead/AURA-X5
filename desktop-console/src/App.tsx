import { Check, LoaderCircle, Menu, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { AuraDeviceProvider, useAuraDevice } from "./context/AuraDeviceContext";
import { api, currentMonth } from "./lib/api";
import { isoDate, moveDay, parseIsoDate } from "./lib/calendar";
import { isDesktopNative } from "./lib/runtime";
import { browserApi } from "./lib/browser";
import { TimelineNav, Wordmark, type NavTarget, type Workspace } from "./components/TimelineNav";
import { CalendarHeader } from "./components/CalendarHeader";
import { CalendarGrid, type CalendarViewMode } from "./components/CalendarGrid";
import { DayPanel } from "./components/DayPanel";
import { EventDetail } from "./components/EventDetail";
import { CaptureOverlay } from "./components/CaptureOverlay";
import { SearchOverlay } from "./components/SearchOverlay";
import { SettingsOverlay } from "./components/SettingsOverlay";
import { Onboarding } from "./components/Onboarding";
import { StudyPlanDialog, useStudyPlan } from "./components/StudyPlan";
import { BrowserWorkspace, type BrowserTab } from "./components/BrowserWorkspace";
import { OpportunityRadarPanel } from "./components/OpportunityRadarPanel";
import { OpportunityDetail } from "./components/OpportunityDetail";
import { AuraLiveDashboard } from "./components/AuraLiveDashboard";
import { CompanionScreenWorkspace } from "./components/CompanionScreenWorkspace";
import { KnowledgeHubWorkspace, type KnowledgeTab } from "./components/KnowledgeHubWorkspace";
import { AgentHubWorkspace, type AgentSubView } from "./components/AgentHubWorkspace";
import { AmbientProactiveBar } from "./components/AmbientProactiveBar";
import { DevicePairingWizard } from "./components/DevicePairingWizard";
import { useKeyboardShortcuts } from "./hooks/useKeyboardShortcuts";
import type {
  BootstrapPayload,
  DayRecord,
  EventDetailRecord,
  MonthRecord,
} from "./types";

type Overlay = "search" | "capture" | "schedule" | "settings" | null;
type ToastState = { message: string; action?: string; onAction?: () => void } | null;

function isNarrowViewport(): boolean {
  return typeof window !== "undefined" && window.innerWidth <= 900;
}

function AppShell() {
  const device = useAuraDevice();
  const study = useStudyPlan();
  const desktopNative = isDesktopNative();
  const [previewBannerDismissed, setPreviewBannerDismissed] = useState(false);

  const initialMonth = currentMonth();
  const [bootstrap, setBootstrap] = useState<BootstrapPayload | null>(null);
  const [month, setMonth] = useState<MonthRecord | null>(null);
  const [year, setYear] = useState(initialMonth.year);
  const [monthNumber, setMonthNumber] = useState(initialMonth.month);
  const [viewMode, setViewMode] = useState<CalendarViewMode>("month");
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [day, setDay] = useState<DayRecord | null>(null);
  const [eventDetail, setEventDetail] = useState<EventDetailRecord | null>(null);
  const [overlay, setOverlay] = useState<Overlay>(null);
  const [settingsInitialTab, setSettingsInitialTab] = useState<"privacy" | "ai" | "display" | "data" | "update">("privacy");

  const [activeWorkspace, setActiveWorkspace] = useState<Workspace>("calendar");
  const [knowledgeTab, setKnowledgeTab] = useState<KnowledgeTab>("memory");
  const [agentTab, setAgentTab] = useState<AgentSubView>("studio");
  const [studyOpen, setStudyOpen] = useState(false);

  const [chatArchiveInitialId, setChatArchiveInitialId] = useState<string | null>(null);
  const [memoryInitialStatus, setMemoryInitialStatus] = useState<"active" | "pending_review">("active");
  const [memoryInitialSelectedId, setMemoryInitialSelectedId] = useState<string | null>(null);
  const [toast, setToast] = useState<ToastState>(null);
  const [loading, setLoading] = useState(true);
  const [onboardingStep, setOnboardingStep] = useState(0);
  const [replayOnboarding, setReplayOnboarding] = useState(false);

  const [isMobile, setIsMobile] = useState(isNarrowViewport);
  const [collapsed, setCollapsed] = useState(() => isNarrowViewport());
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const [cursor, setCursor] = useState<string | null>(null);
  const [adjacentDays, setAdjacentDays] = useState<DayRecord[]>([]);
  const focusDate = useRef<string | null>(null);

  const [browserTabs, setBrowserTabs] = useState<BrowserTab[]>([]);
  const [activeBrowserTab, setActiveBrowserTab] = useState<string | null>(null);
  const [browserVisible, setBrowserVisible] = useState(false);
  const [browserExpanded, setBrowserExpanded] = useState(false);
  const [radarDetailId, setRadarDetailId] = useState<string | null>(null);
  const [browserWidth, setBrowserWidth] = useState(() => {
    try {
      const saved = Number(window.localStorage.getItem("personal-timeline.browser-width.v2"));
      return Number.isFinite(saved) && saved >= 48 && saved <= 68 ? saved : 62;
    } catch {
      return 62;
    }
  });
  const [browserAddress, setBrowserAddress] = useState("");
  const browserResizePointerRef = useRef<number | null>(null);
  const browserViewportRef = useRef<HTMLDivElement | null>(null);
  const browserCreatedRef = useRef(new Set<string>());
  const browserPendingRef = useRef(new Set<string>());
  const browserSyncQueueRef = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    const syncViewport = () => {
      const narrow = isNarrowViewport();
      setIsMobile(narrow);
      if (narrow) {
        setCollapsed(true);
      } else {
        setMobileNavOpen(false);
      }
    };
    window.addEventListener("resize", syncViewport);
    return () => window.removeEventListener("resize", syncViewport);
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem("personal-timeline.browser-width.v2", String(browserWidth));
    } catch {
      // Browser sizing remains available for this session if storage is unavailable.
    }
  }, [browserWidth]);

  const monthRequest = useRef(0);
  const loadMonth = useCallback(async (targetYear: number, targetMonth: number) => {
    setLoading(true);
    try {
      const request = ++monthRequest.current;
      const result = await api.getMonth(targetYear, targetMonth);
      if (request === monthRequest.current) setMonth(result);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void api.bootstrap().then((payload) => {
      setBootstrap(payload);
      focusDate.current = payload.today;
    });
  }, []);

  useEffect(() => {
    void loadMonth(year, monthNumber);
  }, [loadMonth, monthNumber, year]);

  useEffect(() => {
    if (!selectedDate) {
      setDay(null);
      return;
    }
    let current = true;
    void api.getDay(selectedDate).then((value) => {
      if (current) setDay(value);
    });
    return () => {
      current = false;
    };
  }, [selectedDate, month]);

  useEffect(() => {
    if (!toast) return;
    const timeout = window.setTimeout(() => setToast(null), toast.onAction ? 8000 : 4200);
    return () => window.clearTimeout(timeout);
  }, [toast]);

  const latestArchiveFingerprint = useRef<string | null>(null);
  useEffect(() => {
    if (!window.__TAURI_INTERNALS__) return;
    let disposed = false;
    const pollArchiveReceipts = async () => {
      try {
        const records = await api.searchSourceRecords("");
        const latest = records[0];
        const fingerprint = latest
          ? `${latest.id}|${latest.capturedAt}|${latest.itemCount}|${latest.contentHash}`
          : "empty";
        if (latestArchiveFingerprint.current === null) {
          latestArchiveFingerprint.current = fingerprint;
          return;
        }
        if (fingerprint !== latestArchiveFingerprint.current && latest && !disposed) {
          latestArchiveFingerprint.current = fingerprint;
          setToast({
            message: `已收到 ${latest.provider.toUpperCase()} 归档：「${latest.title}」（${latest.itemCount} 条消息）`,
            action: "立即查看",
            onAction: () => {
              setChatArchiveInitialId(latest.id);
              setKnowledgeTab("chats");
              setActiveWorkspace("knowledge");
              setToast(null);
            },
          });
        }
      } catch {
        // Keep desktop workspace responsive if the database is briefly busy during a write.
      }
    };
    void pollArchiveReceipts();
    const timer = window.setInterval(() => void pollArchiveReceipts(), 3000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, []);

  const closeTopLayer = useCallback(() => {
    if (device.wizardOpen) return device.closePairingWizard();
    if (overlay) return setOverlay(null);
    if (studyOpen) return setStudyOpen(false);
    if (radarDetailId) return setRadarDetailId(null);
    if (mobileNavOpen) return setMobileNavOpen(false);
    if (activeWorkspace !== "calendar") return setActiveWorkspace("calendar");
    if (eventDetail) return setEventDetail(null);
    if (browserVisible) {
      setBrowserVisible(false);
      setBrowserExpanded(false);
      return;
    }
    setSelectedDate(null);
    setDay(null);
  }, [device, eventDetail, overlay, browserVisible, studyOpen, radarDetailId, mobileNavOpen, activeWorkspace]);

  const selectDate = useCallback(
    (date: string) => {
      const parsed = parseIsoDate(date);
      if (parsed.getFullYear() !== year || parsed.getMonth() + 1 !== monthNumber) {
        setYear(parsed.getFullYear());
        setMonthNumber(parsed.getMonth() + 1);
      }
      setEventDetail(null);
      setSelectedDate(date);
      focusDate.current = date;
      setCursor(date);
    },
    [monthNumber, year],
  );

  // Always refresh both the target month snapshot and selected day detail after any mutation
  // so month/week/day views and the right-hand DayPanel never drift out of sync.
  const syncCalendarAfterMutation = useCallback(
    async (targetDate?: string) => {
      const resolvedDate = targetDate ?? selectedDate;
      if (resolvedDate) {
        const parsed = parseIsoDate(resolvedDate);
        const targetYear = parsed.getFullYear();
        const targetMonth = parsed.getMonth() + 1;
        setYear(targetYear);
        setMonthNumber(targetMonth);
        setSelectedDate(resolvedDate);
        focusDate.current = resolvedDate;
        setCursor(resolvedDate);
        await loadMonth(targetYear, targetMonth);
        setDay(await api.getDay(resolvedDate));
      } else {
        await loadMonth(year, monthNumber);
      }
    },
    [loadMonth, monthNumber, selectedDate, year],
  );

  useKeyboardShortcuts({
    overlay,
    hasEventDetail: Boolean(eventDetail),
    today: bootstrap?.today,
    focusDate,
    closeTopLayer,
    selectDate,
    setOverlay: (next) => {
      if (next === "search" || next === "capture" || next === "schedule" || next === "settings" || next === null) {
        setOverlay(next);
      }
    },
  });

  const focus = cursor ?? bootstrap?.today;
  useEffect(() => {
    setAdjacentDays([]);
    if (!focus || viewMode !== "week") return;
    const monday = moveDay(focus, -((parseIsoDate(focus).getDay() + 6) % 7));
    const adjacent = [monday, moveDay(monday, 6)].find((d) => d.slice(0, 7) !== focus.slice(0, 7));
    if (!adjacent) return;
    let current = true;
    const date = parseIsoDate(adjacent);
    void api
      .getMonth(date.getFullYear(), date.getMonth() + 1)
      .then((result) => {
        if (current) setAdjacentDays(result.days);
      })
      .catch(() => {
        if (current) setToast({ message: "相邻月份加载失败" });
      });
    return () => {
      current = false;
    };
  }, [focus, viewMode, month]);

  const navigatePeriod = (direction: number) => {
    if (!bootstrap || !focus) return;
    const nextDate = !direction
      ? bootstrap.today
      : viewMode === "month"
        ? isoDate(new Date(year, monthNumber - 1 + direction, 1))
        : moveDay(focus, direction * (viewMode === "week" ? 7 : 1));
    const next = parseIsoDate(nextDate);
    setYear(next.getFullYear());
    setMonthNumber(next.getMonth() + 1);
    setSelectedDate(null);
    setDay(null);
    focusDate.current = nextDate;
    setCursor(nextDate);
    setEventDetail(null);
  };

  const refresh = useCallback(async () => {
    await loadMonth(year, monthNumber);
    if (selectedDate) setDay(await api.getDay(selectedDate));
  }, [loadMonth, monthNumber, selectedDate, year]);

  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const radarSyncBusy = useRef(false);
  useEffect(() => {
    if (!window.__TAURI_INTERNALS__ || activeWorkspace === "radar") return;
    let disposed = false;
    const sync = async () => {
      if (radarSyncBusy.current) return;
      radarSyncBusy.current = true;
      try {
        await api.listRadarOpportunities();
        if (!disposed) await refreshRef.current();
      } catch {
        // Offline calendar remains usable; next interval retries.
      } finally {
        radarSyncBusy.current = false;
      }
    };
    void sync();
    const timer = window.setInterval(() => void sync(), 120_000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [activeWorkspace]);

  useEffect(() => {
    if (!window.__TAURI_INTERNALS__) return;
    const unlisteners = Promise.all([
      listen("open-settings", () => setOverlay("settings")),
      listen("widget-open-capture", () => setOverlay("capture")),
      listen("widget-open-search", () => setOverlay("search")),
      listen("widget-open-timeline", () => {
        setOverlay(null);
        setEventDetail(null);
        setActiveWorkspace("calendar");
      }),
      listen("timeline-updated", () => void refresh()),
      listen<boolean>("recording-state", (event) => {
        setBootstrap((current) =>
          current
            ? {
                ...current,
                settings: { ...current.settings, recordingPaused: event.payload },
                captureStatus: event.payload ? "paused" : "active",
              }
            : current,
        );
      }),
      listen<{ shortcut: string }>("shortcut-conflict", (event) => {
        setToast({
          message: `${event.payload.shortcut} 已被其他应用占用`,
          action: "请在设置中更换主窗口快捷键",
        });
      }),
      listen<{ online: boolean }>("connectivity-status", (event) => {
        setBootstrap((current) => (current ? { ...current, online: event.payload.online } : current));
      }),
      listen<{ status: "active" | "unavailable" }>("capture-status", (event) => {
        setBootstrap((current) => {
          if (!current || current.settings.recordingPaused) return current;
          return { ...current, captureStatus: event.payload.status };
        });
      }),
    ]);
    return () => {
      void unlisteners.then((items) => items.forEach((unlisten) => unlisten()));
    };
  }, [refresh]);

  const createBrowserTab = useCallback((url = "", title = "新标签页") => {
    const id = "browser-" + crypto.randomUUID().replaceAll("-", "");
    const tab: BrowserTab = { id, label: id, url, title, loading: Boolean(url) };
    setBrowserTabs((current) => [...current, tab]);
    setActiveBrowserTab(id);
    setBrowserAddress(url);
    setBrowserVisible(true);
  }, []);

  const openBrowserUrl = useCallback(
    (rawUrl: string) => {
      try {
        const parsed = new URL(rawUrl.trim());
        if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) {
          throw new Error("内置浏览器仅支持 HTTP 和 HTTPS 网页");
        }
        setActiveWorkspace("calendar");
        setSelectedDate(null);
        setDay(null);
        setEventDetail(null);
        createBrowserTab(parsed.href, parsed.hostname);
      } catch (error) {
        setToast({ message: error instanceof Error ? error.message : "无法打开这个网址" });
      }
    },
    [createBrowserTab],
  );

  const openOpportunityRadar = useCallback(async () => {
    setBrowserVisible(false);
    setBrowserExpanded(false);
    setEventDetail(null);
    setSelectedDate(null);
    setDay(null);
    setActiveWorkspace("radar");
    if (!window.__TAURI_INTERNALS__) return;
    try {
      const status = await browserApi.ensureRadarService();
      if (status) setToast({ message: status });
    } catch (error) {
      setToast({ message: error instanceof Error ? error.message : String(error) });
    }
  }, []);

  useEffect(() => {
    const handleExternalLink = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0) return;
      if (!(event.target instanceof Element)) return;

      const anchor = event.target.closest<HTMLAnchorElement>("a[href]");
      if (!anchor || anchor.hasAttribute("download")) return;

      let targetUrl: URL;
      try {
        targetUrl = new URL(anchor.href, window.location.href);
      } catch {
        return;
      }

      if (!["http:", "https:"].includes(targetUrl.protocol)) return;
      if (targetUrl.origin === window.location.origin) return;

      event.preventDefault();
      event.stopPropagation();
      openBrowserUrl(targetUrl.href);
    };

    document.addEventListener("click", handleExternalLink, true);
    return () => document.removeEventListener("click", handleExternalLink, true);
  }, [openBrowserUrl]);

  const normalizeBrowserAddress = (rawValue: string): string | null => {
    const value = rawValue.trim();
    if (!value) return null;

    if (/^https?:\/\//i.test(value)) {
      try {
        const parsed = new URL(value);
        return ["http:", "https:"].includes(parsed.protocol) && parsed.hostname ? parsed.href : null;
      } catch {
        return null;
      }
    }

    if (/^[a-z][a-z0-9+.-]*:/i.test(value) && !/^[a-z0-9.-]+:\d+(?:\/|$)/i.test(value)) {
      return null;
    }

    if (/\s/.test(value) || (!value.includes(".") && !/^localhost(?::\d+)?(?:\/|$)/i.test(value))) {
      return "https://www.bing.com/search?q=" + encodeURIComponent(value);
    }

    try {
      const parsed = new URL("https://" + value);
      return parsed.hostname ? parsed.href : null;
    } catch {
      return null;
    }
  };

  const navigateBrowserAddress = () => {
    const tab = browserTabs.find((item) => item.id === activeBrowserTab);
    const url = normalizeBrowserAddress(browserAddress);
    if (!url) {
      setToast({ message: "请输入有效的网址或搜索内容" });
      return;
    }

    if (!tab) {
      createBrowserTab(url, new URL(url).hostname);
      return;
    }

    setBrowserTabs((current) =>
      current.map((item) => (item.id === tab.id ? { ...item, url, title: new URL(url).hostname, loading: true } : item)),
    );
    setBrowserAddress(url);

    if (browserCreatedRef.current.has(tab.label)) {
      void browserApi
        .navigate(tab.label, url)
        .then(() => browserApi.focusTab(tab.label))
        .catch((error) => {
          setToast({ message: error instanceof Error ? error.message : String(error) });
        });
    }
  };

  const runActiveBrowserAction = (action: (label: string) => Promise<void>) => {
    const tab = browserTabs.find((item) => item.id === activeBrowserTab);
    if (!tab) return;
    void action(tab.label)
      .then(() => browserApi.focusTab(tab.label))
      .catch((error) => {
        setToast({ message: error instanceof Error ? error.message : String(error) });
      });
  };

  const activateBrowserTab = (id: string) => {
    const tab = browserTabs.find((item) => item.id === id);
    setActiveBrowserTab(id);
    setBrowserAddress(tab?.url ?? "");
    if (tab?.url && browserCreatedRef.current.has(tab.label)) {
      void browserApi.focusTab(tab.label).catch((error) => {
        setToast({ message: error instanceof Error ? error.message : String(error) });
      });
    }
  };

  const closeBrowserTab = (id: string) => {
    const tab = browserTabs.find((item) => item.id === id);
    if (!tab) return;

    const currentIndex = browserTabs.findIndex((item) => item.id === id);
    const remaining = browserTabs.filter((item) => item.id !== id);
    setBrowserTabs(remaining);

    if (activeBrowserTab === id) {
      const next = remaining[Math.max(0, currentIndex - 1)] ?? remaining[0] ?? null;
      setActiveBrowserTab(next?.id ?? null);
      setBrowserAddress(next?.url ?? "");
    }
    if (remaining.length === 0) {
      setBrowserVisible(false);
      setBrowserExpanded(false);
    }

    browserSyncQueueRef.current = browserSyncQueueRef.current
      .then(async () => {
        if (browserCreatedRef.current.has(tab.label)) {
          await browserApi.closeTab(tab.label);
          browserCreatedRef.current.delete(tab.label);
        }
      })
      .catch((error) => {
        setToast({ message: error instanceof Error ? error.message : String(error) });
      });
  };

  useEffect(() => {
    let cancelled = false;

    const syncBrowserViewport = async () => {
      if (cancelled || !window.__TAURI_INTERNALS__) return;

      if (!browserVisible || activeWorkspace !== "calendar" || overlay || studyOpen || radarDetailId || device.wizardOpen) {
        for (const label of browserCreatedRef.current) {
          try {
            await browserApi.setVisible(label, false);
          } catch {
            // The tab may already have been closed.
          }
        }
        return;
      }

      const viewport = browserViewportRef.current;
      if (!viewport) return;
      const rect = viewport.getBoundingClientRect();
      if (rect.width < 3 || rect.height < 3) return;

      for (const tab of browserTabs) {
        if (cancelled) return;
        const visible = tab.id === activeBrowserTab;

        if (!tab.url) {
          if (browserCreatedRef.current.has(tab.label)) {
            await browserApi.setVisible(tab.label, false);
          }
          continue;
        }

        if (browserPendingRef.current.has(tab.label)) continue;

        const bounds = {
          label: tab.label,
          x: rect.left + 1,
          y: rect.top + 1,
          width: rect.width - 2,
          height: rect.height - 2,
          visible,
        };

        if (!browserCreatedRef.current.has(tab.label)) {
          browserPendingRef.current.add(tab.label);
          try {
            await browserApi.createTab({ ...bounds, url: tab.url });
            browserCreatedRef.current.add(tab.label);
          } catch (error) {
            setToast({ message: error instanceof Error ? error.message : String(error) });
          } finally {
            browserPendingRef.current.delete(tab.label);
          }
        } else {
          await browserApi.setBounds(bounds);
        }
      }
    };

    const scheduleSync = () => {
      browserSyncQueueRef.current = browserSyncQueueRef.current
        .then(syncBrowserViewport)
        .catch((error) => {
          setToast({ message: error instanceof Error ? error.message : String(error) });
        });
    };

    scheduleSync();
    const viewport = browserViewportRef.current;
    const observer = viewport && typeof ResizeObserver !== "undefined" ? new ResizeObserver(scheduleSync) : null;
    if (viewport && observer) observer.observe(viewport);
    window.addEventListener("resize", scheduleSync);

    return () => {
      cancelled = true;
      observer?.disconnect();
      window.removeEventListener("resize", scheduleSync);
    };
  }, [activeBrowserTab, activeWorkspace, browserTabs, browserVisible, overlay, studyOpen, radarDetailId, device.wizardOpen]);

  useEffect(() => {
    if (!browserVisible || !activeBrowserTab) return;
    const activeTab = browserTabs.find((item) => item.id === activeBrowserTab);
    if (!activeTab?.url) return;

    const focusTimer = window.setTimeout(() => {
      if (!browserCreatedRef.current.has(activeTab.label)) return;
      void browserApi.focusTab(activeTab.label).catch((error) => {
        setToast({ message: error instanceof Error ? error.message : String(error) });
      });
    }, 80);
    return () => window.clearTimeout(focusTimer);
  }, [activeBrowserTab, browserVisible, browserTabs]);

  useEffect(() => {
    if (!window.__TAURI_INTERNALS__) return;

    const unlisteners = Promise.all([
      listen<{ label: string; url: string }>("browser-navigation", (event) => {
        setBrowserTabs((current) =>
          current.map((tab) => (tab.label === event.payload.label ? { ...tab, url: event.payload.url, loading: true } : tab)),
        );
        if (event.payload.label === activeBrowserTab) setBrowserAddress(event.payload.url);
      }),
      listen<{ label: string; url: string; loading: boolean }>("browser-page-load", (event) => {
        setBrowserTabs((current) =>
          current.map((tab) =>
            tab.label === event.payload.label ? { ...tab, url: event.payload.url, loading: event.payload.loading } : tab,
          ),
        );
        if (event.payload.label === activeBrowserTab) setBrowserAddress(event.payload.url);
      }),
      listen<{ label: string; title: string }>("browser-title", (event) => {
        setBrowserTabs((current) =>
          current.map((tab) => (tab.label === event.payload.label ? { ...tab, title: event.payload.title } : tab)),
        );
      }),
      listen<{ url: string }>("browser-open-request", (event) => openBrowserUrl(event.payload.url)),
    ]);

    return () => {
      void unlisteners.then((items) => items.forEach((unlisten) => unlisten()));
    };
  }, [activeBrowserTab, openBrowserUrl]);

  const openEvent = async (id: string) => {
    const detail = await api.getEvent(id);
    if (detail.event.radarOpportunityId) {
      setEventDetail(null);
      setRadarDetailId(detail.event.radarOpportunityId);
    } else {
      setEventDetail(detail);
    }
  };

  const jumpToRadarDate = (date: string) => {
    setActiveWorkspace("calendar");
    setRadarDetailId(null);
    selectDate(date);
    setViewMode("month");
  };

  const toggleRecording = async () => {
    if (!bootstrap || bootstrap.captureStatus === "browser_preview") return;
    const paused = !bootstrap.settings.recordingPaused;
    await api.setRecordingPaused(paused);
    setBootstrap({
      ...bootstrap,
      captureStatus: paused ? "paused" : "active",
      settings: { ...bootstrap.settings, recordingPaused: paused },
    });
    setToast({ message: paused ? "已暂停记录" : "已继续记录" });
  };

  const handleNavigate = (target: NavTarget) => {
    if (target === "settings" || target === "search") {
      setOverlay(target);
      return;
    }
    if (target === "goals") {
      study.dismiss();
      setStudyOpen(false);
      setBrowserVisible(false);
      setBrowserExpanded(false);
      setActiveWorkspace("goals");
      return;
    }
    if (target === "browser") {
      if (browserVisible) {
        setBrowserVisible(false);
        setBrowserExpanded(false);
      } else {
        const narrowForSplit = window.innerWidth < 960 || activeWorkspace !== "calendar";
        setActiveWorkspace("calendar");
        setBrowserExpanded(narrowForSplit);
        if (browserTabs.length) {
          setBrowserVisible(true);
        } else {
          createBrowserTab();
        }
      }
      return;
    }

    setBrowserVisible(false);
    setBrowserExpanded(false);
    if (target === "radar") {
      void openOpportunityRadar();
      return;
    }
    if (target === "calendar") {
      setActiveWorkspace("calendar");
      setSelectedDate(null);
      setDay(null);
      setEventDetail(null);
      return;
    }
    setActiveWorkspace(target);
  };

  if (!bootstrap || !month) {
    return (
      <main className="boot-screen" aria-label="正在启动">
        <Wordmark />
        <LoaderCircle className="spin" size={24} />
        <p>正在打开你的 AURA 工作空间</p>
      </main>
    );
  }

  if (!bootstrap.settings.onboardingComplete || replayOnboarding) {
    return (
      <Onboarding
        step={onboardingStep}
        settings={bootstrap.settings}
        onStep={setOnboardingStep}
        onComplete={async (settings, openWizard) => {
          const saved = await api.saveSettings({ ...settings, onboardingComplete: true });
          setBootstrap({
            ...bootstrap,
            settings: saved,
            captureStatus: desktopNative ? (saved.recordingPaused ? "paused" : "active") : "browser_preview",
          });
          setReplayOnboarding(false);
          setOnboardingStep(0);
          setToast({ message: "欢迎来到 AURA，已为你准备好工作空间" });
          if (openWizard) {
            device.openPairingWizard();
          }
        }}
      />
    );
  }

  const workspaceLabel: Record<Workspace, string> = {
    calendar: "时间日历",
    knowledge: "记忆与项目",
    goals: "目标与计划",
    radar: "机会雷达",
    agent: "智能体",
    companion: "7 寸伴侣屏",
    device: "设备与感知",
  };

  return (
    <main
      className={`app-shell${collapsed ? " collapsed" : ""}${isMobile ? " is-mobile" : ""}${bootstrap.settings.reducedMotion ? " reduce-motion" : ""}`}
    >
      {isMobile && mobileNavOpen && (
        <div
          className="mobile-nav-backdrop"
          aria-hidden="true"
          onClick={() => setMobileNavOpen(false)}
        />
      )}

      <TimelineNav
        bootstrap={bootstrap}
        active={studyOpen ? "goals" : activeWorkspace}
        browserOpen={browserVisible}
        notice={Boolean(study.notice)}
        collapsed={isMobile ? false : collapsed}
        mobileOpen={mobileNavOpen}
        onCollapse={() => {
          if (isMobile) setMobileNavOpen((open) => !open);
          else setCollapsed(!collapsed);
        }}
        onCloseMobile={() => setMobileNavOpen(false)}
        onRecording={() => void toggleRecording()}
        onNavigate={handleNavigate}
      />

      <div className="timeline-stage">
        {isMobile && (
          <header className="mobile-topbar">
            <button
              type="button"
              className="mobile-menu-btn"
              onClick={() => setMobileNavOpen(true)}
              aria-label="打开导航菜单"
            >
              <Menu size={19} />
            </button>
            <strong className="mobile-topbar-title">AURA · {workspaceLabel[activeWorkspace]}</strong>
            <button
              type="button"
              className={`mobile-device-dot state-${device.connectionState}`}
              onClick={device.openPairingWizard}
              title="连接或查看 AURA-X5 设备状态"
              aria-label="AURA-X5 设备连接"
            >
              {device.connectionState === "online" ? "已连设备" : "连设备"}
            </button>
          </header>
        )}

        {!desktopNative && !previewBannerDismissed && (
          <div className="preview-env-banner" role="note">
            <span>
              <strong>浏览器体验模式</strong> · 日历、记忆库、项目图谱与目标计划均可本地创建并保存；自动截屏与加密配对请使用 AURA 桌面客户端。
            </span>
            <button
              type="button"
              onClick={() => setPreviewBannerDismissed(true)}
              aria-label="关闭体验模式提示"
            >
              <X size={14} />
            </button>
          </div>
        )}

        {activeWorkspace === "calendar" && !browserExpanded && (
          <CalendarHeader
            focus={focus ?? bootstrap.today}
            mode={viewMode}
            onChange={setViewMode}
            onNavigate={navigatePeriod}
            onCapture={() => setOverlay("capture")}
            onSchedule={() => setOverlay("schedule")}
          />
        )}

        <div
          className={`content-layout${browserVisible && activeWorkspace === "calendar" ? " browser-open" : ""}${browserExpanded && activeWorkspace === "calendar" ? " browser-expanded" : ""}`}
        >
          {activeWorkspace === "knowledge" ? (
            <KnowledgeHubWorkspace
              activeTab={knowledgeTab}
              onTabChange={setKnowledgeTab}
              memoryInitialStatus={memoryInitialStatus}
              memoryInitialSelectedId={memoryInitialSelectedId}
              chatArchiveInitialId={chatArchiveInitialId}
              onClearInitials={() => {
                setChatArchiveInitialId(null);
                setMemoryInitialSelectedId(null);
                setMemoryInitialStatus("pending_review");
              }}
              onOpenSourceUrl={openBrowserUrl}
              onOpenDate={(date) => {
                setActiveWorkspace("calendar");
                selectDate(date);
              }}
              onClose={() => setActiveWorkspace("calendar")}
            />
          ) : activeWorkspace === "agent" ? (
            <AgentHubWorkspace
              activeTab={agentTab}
              onTabChange={setAgentTab}
              onSchedule={() => setOverlay("schedule")}
              onCalendarChanged={refresh}
              onClose={() => setActiveWorkspace("calendar")}
            />
          ) : activeWorkspace === "companion" ? (
            <CompanionScreenWorkspace
              onOpenExternal={openBrowserUrl}
              onClose={() => setActiveWorkspace("calendar")}
            />
          ) : activeWorkspace === "device" ? (
            <AuraLiveDashboard
              onClose={() => setActiveWorkspace("calendar")}
              onOpenConsole={() => {
                setAgentTab("console");
                setActiveWorkspace("agent");
              }}
              onOpenStudio={() => {
                setAgentTab("studio");
                setActiveWorkspace("agent");
              }}
            />
          ) : activeWorkspace === "goals" ? (
            <StudyPlanDialog
              embedded
              date={selectedDate ?? study.today}
              today={study.today}
              state={study.state}
              onClose={() => setActiveWorkspace("calendar")}
              onToggle={study.toggle}
              onSettings={study.setState}
              storageError={study.storageError}
            />
          ) : activeWorkspace === "radar" ? (
            <OpportunityRadarPanel
              onCalendarUpdated={refresh}
              onOpenLink={openBrowserUrl}
              onCalendar={jumpToRadarDate}
            />
          ) : (
            <>
              <section className={`workspace ${selectedDate ? "panel-open" : ""}`}>
                <div className="calendar-region" aria-busy={loading}>
                  <CalendarGrid
                    year={year}
                    month={monthNumber}
                    days={viewMode === "week" ? [...month.days, ...adjacentDays] : month.days}
                    today={bootstrap.today}
                    selectedDate={selectedDate}
                    viewMode={viewMode}
                    focusDate={focus ?? bootstrap.today}
                    onSelect={selectDate}
                    onOpenOpportunity={setRadarDetailId}
                  />
                </div>

                {selectedDate && day && (
                  <div className="day-panel-slot" aria-hidden={browserVisible}>
                    <DayPanel
                      day={day}
                      detailContent={
                        eventDetail ? (
                          <EventDetail
                            detail={eventDetail}
                            onOpenLink={openBrowserUrl}
                            onBack={() => setEventDetail(null)}
                            onUpdated={async (event) => {
                              await syncCalendarAfterMutation(event.date);
                              setEventDetail(await api.getEvent(event.id));
                              setToast({ message: event.anchor === "日程" ? "日程已保存" : "事件已保存" });
                            }}
                            onDeleted={async (id) => {
                              await api.deleteEvent(id);
                              setEventDetail(null);
                              await refresh();
                              setToast({
                                message: eventDetail.event.anchor === "日程" ? "日程已取消" : "事件已移到最近删除",
                                action: "可在设置中恢复",
                              });
                            }}
                            onDeleteSource={async (source) => {
                              const detail =
                                source === "屏幕截图"
                                  ? "这会立即删除全部加密截图、截图证据与仅由截图生成的事件，无法恢复。"
                                  : `这会立即删除“${source}”及仅由该来源形成的事件，无法恢复。`;
                              if (!window.confirm(detail)) return;
                              await api.deleteSource(source);
                              setEventDetail(null);
                              await refresh();
                              setToast({ message: `已删除来源：${source}` });
                            }}
                            onMerged={async (id) => {
                              const other = day.events.find((item) => item.id !== id);
                              if (!other) return setToast({ message: "当天没有可合并的其他事件" });
                              if (!window.confirm(`将此事件与“${other.title}”合并？`)) return;
                              const merged = await api.mergeEvents([id, other.id]);
                              await refresh();
                              setEventDetail(await api.getEvent(merged.id));
                              setToast({ message: "事件已合并" });
                            }}
                            onSplit={async (id, currentStart, currentEnd) => {
                              if (!currentEnd) return setToast({ message: "请先为事件补充结束时间" });
                              const value = window.prompt(`输入拆分时间（${currentStart}–${currentEnd} 之间）`, currentStart);
                              if (!value) return;
                              const parts = await api.splitEvent(id, value);
                              await refresh();
                              setEventDetail(await api.getEvent(parts[0].id));
                              setToast({ message: "事件已拆分为两段" });
                            }}
                          />
                        ) : null
                      }
                      onClose={() => {
                        setEventDetail(null);
                        setSelectedDate(null);
                        setDay(null);
                      }}
                      onOpenEvent={openEvent}
                      onCapture={() => setOverlay("capture")}
                      onDeleteDay={async (date) => {
                        if (!window.confirm(`将 ${date} 的全部事件移到最近删除？`)) return;
                        await api.deleteDay(date);
                        setEventDetail(null);
                        await refresh();
                        setToast({ message: "当天事件已移到最近删除", action: "可在设置中逐条恢复" });
                      }}
                    />
                  </div>
                )}
              </section>

              {browserVisible && !browserExpanded && (
                <div
                  className="browser-resizer"
                  role="separator"
                  aria-orientation="vertical"
                  aria-label="调整浏览器宽度"
                  aria-valuemin={48}
                  aria-valuemax={68}
                  aria-valuenow={Math.round(browserWidth)}
                  tabIndex={0}
                  title="拖动调整浏览器宽度，双击恢复默认"
                  onPointerDown={(event) => {
                    browserResizePointerRef.current = event.pointerId;
                    event.currentTarget.setPointerCapture(event.pointerId);
                  }}
                  onPointerMove={(event) => {
                    if (browserResizePointerRef.current !== event.pointerId) return;
                    const bounds = event.currentTarget.parentElement?.getBoundingClientRect();
                    if (!bounds || bounds.width <= 0) return;
                    const nextWidth = ((bounds.right - event.clientX) / bounds.width) * 100;
                    setBrowserWidth(Math.min(68, Math.max(48, nextWidth)));
                  }}
                  onPointerUp={(event) => {
                    if (browserResizePointerRef.current !== event.pointerId) return;
                    browserResizePointerRef.current = null;
                    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                      event.currentTarget.releasePointerCapture(event.pointerId);
                    }
                  }}
                  onPointerCancel={() => {
                    browserResizePointerRef.current = null;
                  }}
                  onLostPointerCapture={() => {
                    browserResizePointerRef.current = null;
                  }}
                  onDoubleClick={() => setBrowserWidth(62)}
                  onKeyDown={(event) => {
                    if (event.key === "ArrowLeft") {
                      event.preventDefault();
                      setBrowserWidth((width) => Math.min(68, width + 2));
                    } else if (event.key === "ArrowRight") {
                      event.preventDefault();
                      setBrowserWidth((width) => Math.max(48, width - 2));
                    }
                  }}
                />
              )}

              <BrowserWorkspace
                visible={browserVisible}
                expanded={browserExpanded}
                paneWidth={browserWidth}
                contextDate={selectedDate ?? ""}
                contextTitle={eventDetail?.event.title ?? ""}
                tabs={browserTabs}
                activeTab={browserTabs.find((tab) => tab.id === activeBrowserTab) ?? null}
                address={browserAddress}
                viewportRef={browserViewportRef}
                onAddressChange={setBrowserAddress}
                onNavigate={navigateBrowserAddress}
                onBack={() => runActiveBrowserAction(browserApi.goBack)}
                onForward={() => runActiveBrowserAction(browserApi.goForward)}
                onReload={() => runActiveBrowserAction(browserApi.reload)}
                onActivate={activateBrowserTab}
                onNewTab={() => createBrowserTab()}
                onCloseTab={closeBrowserTab}
                onToggleExpand={() => setBrowserExpanded((expanded) => !expanded)}
                onCloseBrowser={() => {
                  setBrowserVisible(false);
                  setBrowserExpanded(false);
                }}
              />
            </>
          )}
        </div>
      </div>

      {radarDetailId && (
        <OpportunityDetail
          key={radarDetailId}
          opportunityId={radarDetailId}
          onClose={() => setRadarDetailId(null)}
          onUpdated={refresh}
          onOpenLink={openBrowserUrl}
          onCalendar={jumpToRadarDate}
        />
      )}

      {overlay === "search" && (
        <SearchOverlay
          onClose={() => setOverlay(null)}
          onOpen={(result) => {
            setOverlay(null);
            setBrowserVisible(false);
            setBrowserExpanded(false);
            if (result.kind === "memory" || result.kind === "hardware_memory") {
              setMemoryInitialStatus("active");
              setMemoryInitialSelectedId(result.kind === "memory" ? (result.memoryId ?? result.eventId) : null);
              setKnowledgeTab("memory");
              setActiveWorkspace("knowledge");
              return;
            }
            setActiveWorkspace("calendar");
            selectDate(result.date);
            window.setTimeout(() => void openEvent(result.eventId), 80);
          }}
        />
      )}

      {(overlay === "capture" || overlay === "schedule") && (
        <CaptureOverlay
          key={overlay}
          schedule={overlay === "schedule"}
          date={selectedDate ?? (viewMode === "day" ? focus : undefined) ?? bootstrap.today}
          onClose={() => setOverlay(null)}
          onSaved={async (event) => {
            const wasSchedule = overlay === "schedule";
            setOverlay(null);
            setActiveWorkspace("calendar");
            setBrowserVisible(false);
            setBrowserExpanded(false);
            await syncCalendarAfterMutation(event.date);
            setToast({ message: wasSchedule ? "日程已保存并同步到日历" : "已记录到当天" });
          }}
        />
      )}

      {overlay === "settings" && (
        <SettingsOverlay
          settings={bootstrap.settings}
          initialTab={settingsInitialTab}
          onClose={() => {
            setSettingsInitialTab("privacy");
            setOverlay(null);
          }}
          onReplayOnboarding={() => {
            setOnboardingStep(0);
            setReplayOnboarding(true);
          }}
          onOpenDeviceWizard={() => device.openPairingWizard()}
          onSave={async (settings) => {
            const saved = await api.saveSettings(settings);
            setBootstrap({
              ...bootstrap,
              settings: saved,
              captureStatus: desktopNative ? (saved.recordingPaused ? "paused" : "active") : "browser_preview",
            });
            setOverlay(null);
            setToast({ message: "设置已保存" });
          }}
          onDataChanged={async () => {
            await refresh();
            setEventDetail(null);
            setBootstrap(await api.bootstrap());
          }}
        />
      )}

      {studyOpen && (
        <StudyPlanDialog
          date={selectedDate ?? study.today}
          today={study.today}
          state={study.state}
          onClose={() => setStudyOpen(false)}
          onToggle={study.toggle}
          onSettings={study.setState}
          storageError={study.storageError}
        />
      )}

      {device.wizardOpen && <DevicePairingWizard onClose={device.closePairingWizard} />}

      <AmbientProactiveBar onCalendarUpdated={refresh} />

      {toast && (
        <div className="toast" role="status">
          <Check size={16} />
          <span>{toast.message}</span>
          {toast.action &&
            (toast.onAction ? (
              <button
                type="button"
                onClick={toast.onAction}
                style={{
                  marginLeft: "8px",
                  padding: "3px 10px",
                  borderRadius: "6px",
                  border: "1px solid currentColor",
                  background: "transparent",
                  color: "inherit",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                {toast.action}
              </button>
            ) : (
              <small>{toast.action}</small>
            ))}
        </div>
      )}
    </main>
  );
}

function App() {
  return (
    <AuraDeviceProvider>
      <AppShell />
    </AuraDeviceProvider>
  );
}

export default App;
