import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { invoke } from "@tauri-apps/api/core";
import { aggregate, type LiveSnapshot } from "../lib/liveSnapshot";
import { api } from "../lib/api";
import {
  fetchAuraLiveTelemetry, fetchBlackboxTraces, DEFAULT_AURA_HUB_URL,
  type AuraHubStatus,
  getAuraHubBaseUrl,
  probeAuraHub,
  setAuraHubBaseUrl,
} from "../lib/auraConsole";
import { humanizeError } from "../lib/errorTranslator";
import { isDesktopNative } from "../lib/runtime";
import type { DevicePairingStatus, DiscoveredAuraDevice } from "../types";

export type DeviceConnectionState = "checking" | "online" | "offline";

export interface ConnectHostResult {
  ok: boolean;
  url: string;
  latencyMs?: number;
  message: string;
}

export interface AuraDeviceContextValue {
  snapshot: LiveSnapshot;
  setWatching: (value: boolean) => void;
  hubUrl: string;
  connectionState: DeviceConnectionState;
  status: AuraHubStatus | null;
  latencyMs: number | null;
  lastError: string;
  pairing: DevicePairingStatus;
  wizardOpen: boolean;
  openPairingWizard: () => void;
  closePairingWizard: () => void;
  connectToHost: (rawUrl: string) => Promise<ConnectHostResult>;
  refreshNow: () => Promise<void>;
  refreshPairing: () => Promise<void>;
  scanDevices: (extraCandidates?: string[]) => Promise<DiscoveredAuraDevice[]>;
}

const DEFAULT_PAIRING: DevicePairingStatus = {
  configured: false,
  endpoint: null,
  hasKey: false,
};

export function normalizeHubUrlInput(raw: string): string | null {
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) return null;
  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : trimmed.includes(":")
      ? `http://${trimmed}`
      : `http://${trimmed}:18080`;
  try {
    const parsed = new URL(candidate);
    if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) return null;
    if (parsed.username || parsed.password || parsed.pathname !== "/" || parsed.search || parsed.hash) {
      return null;
    }
    return parsed.origin;
  } catch {
    return null;
  }
}

const fallbackContext: AuraDeviceContextValue = {
  snapshot: aggregate(getAuraHubBaseUrl(), false, null, null),
  setWatching: () => undefined,
  hubUrl: getAuraHubBaseUrl(),
  connectionState: "checking",
  status: null,
  latencyMs: null,
  lastError: "",
  pairing: DEFAULT_PAIRING,
  wizardOpen: false,
  openPairingWizard: () => undefined,
  closePairingWizard: () => undefined,
  connectToHost: async (rawUrl) => {
    const normalized = normalizeHubUrlInput(rawUrl);
    if (!normalized) return { ok: false, url: rawUrl, message: "请输入有效的设备 IP 或地址（例如 192.168.x.x）" };
    setAuraHubBaseUrl(normalized);
    const probe = await probeAuraHub(normalized);
    return probe.ok
      ? { ok: true, url: normalized, latencyMs: probe.latencyMs, message: `已连接到 AURA-X5（延迟 ${probe.latencyMs}ms）` }
      : { ok: false, url: normalized, message: humanizeError(probe.error, { endpoint: normalized, action: "连接设备" }) };
  },
  refreshNow: async () => undefined,
  refreshPairing: async () => undefined,
  scanDevices: async () => [],
};

const AuraDeviceContext = createContext<AuraDeviceContextValue>(fallbackContext);

export function AuraDeviceProvider({ children }: { children: ReactNode }) {
  const [hubUrl, setHubUrl] = useState<string>(getAuraHubBaseUrl);
  const [watching, setWatching] = useState(false);
  const [latest, setLatest] = useState<LiveSnapshot>();
  const [connectionState, setConnectionState] = useState<DeviceConnectionState>("checking");
  const [status, setStatus] = useState<AuraHubStatus | null>(null);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [lastError, setLastError] = useState("");
  const [pairing, setPairing] = useState<DevicePairingStatus>(DEFAULT_PAIRING);
  const [wizardOpen, setWizardOpen] = useState(false);

  const hubUrlRef = useRef(hubUrl);
  hubUrlRef.current = hubUrl;
  const pairingRef = useRef<DevicePairingStatus>(pairing);
  pairingRef.current = pairing;
  const lastAutoDiscoverTsRef = useRef(0);
  const autoDiscoverInFlightRef = useRef(false);
  const localLanUpgradeCheckedRef = useRef(false);

  const pickBestDiscoveredDevice = (devices: DiscoveredAuraDevice[]): DiscoveredAuraDevice | undefined => {
    const lanDevices = devices.filter((d) => d.host !== "127.0.0.1");
    return (
      lanDevices.find((d) => d.paired) ??
      lanDevices[0] ??
      devices.find((d) => d.paired) ??
      devices[0]
    );
  };

  const syncNativeBoardEndpoint = useCallback(async (endpoint: string) => {
    if (!isDesktopNative()) return;
    void invoke("set_proactive_daemon_config", { boardUrl: endpoint }).catch(() => undefined);
    const curPairing = pairingRef.current;
    if (curPairing.configured && curPairing.endpoint && curPairing.endpoint !== endpoint) {
      try {
        const roamed = await api.updatePairedEndpoint(endpoint);
        if (roamed.ok) {
          const info = await api.getDevicePairingStatus();
          pairingRef.current = info;
          setPairing(info);
        }
      } catch {
        // Keep existing pairing untouched if roaming fails.
      }
    }
  }, []);

  const refreshPairing = useCallback(async () => {
    try {
      const info = await api.getDevicePairingStatus();
      pairingRef.current = info;
      setPairing(info);
    } catch {
      pairingRef.current = DEFAULT_PAIRING;
      setPairing(DEFAULT_PAIRING);
    }
  }, []);

  const scanDevices = useCallback(async (extraCandidates: string[] = []): Promise<DiscoveredAuraDevice[]> => {
    const rawCandidates = [
      hubUrlRef.current,
      pairingRef.current.endpoint ?? "",
      DEFAULT_AURA_HUB_URL,
      "http://127.0.0.1:18080",
      ...extraCandidates,
    ]
      .map((item) => normalizeHubUrlInput(item))
      .filter((item): item is string => Boolean(item));
    const unique = [...new Set(rawCandidates)];

    if (isDesktopNative()) {
      try {
        return await api.discoverAuraDevices(unique);
      } catch {
        // Fall through to browser discovery below if native command is unavailable in a test build.
      }
    }

    // Browser dev/preview mode: leverage Vite local LAN discovery middleware to scan active Wi-Fi subnet + UDP beacon.
    try {
      const qs = unique.map((c) => `c=${encodeURIComponent(c)}`).join("&");
      const resp = await fetch(`/__aura_dev/discover${qs ? `?${qs}` : ""}`, {
        signal: AbortSignal.timeout(7000),
      });
      if (resp.ok) {
        const data = (await resp.json()) as { ok?: boolean; devices?: DiscoveredAuraDevice[] };
        if (data?.ok && Array.isArray(data.devices) && data.devices.length > 0) {
          return data.devices.map((item) => ({
            ...item,
            paired: pairingRef.current.endpoint === item.endpoint,
          }));
        }
      }
    } catch {
      // Middleware unavailable (e.g. static hosting); fall back to direct probe of known candidates.
    }

    const results = await Promise.all(
      unique.map(async (endpoint): Promise<DiscoveredAuraDevice | null> => {
        const probe = await probeAuraHub(endpoint);
        if (!probe.ok || !probe.state) return null;
        const parsed = new URL(endpoint);
        return {
          endpoint,
          host: parsed.hostname,
          port: Number(parsed.port || (parsed.protocol === "https:" ? 443 : 80)),
          label: parsed.hostname === "127.0.0.1" ? "AURA-X5（本机隧道）" : `AURA-X5 (${parsed.hostname})`,
          latencyMs: probe.latencyMs,
          bpuModel: probe.state.bpu_model ?? null,
          socTempC: probe.state.soc_temp_c ?? null,
          paired: pairingRef.current.endpoint === endpoint,
        };
      }),
    );
    return results
      .filter((item): item is DiscoveredAuraDevice => item !== null)
      .sort((a, b) => a.latencyMs - b.latencyMs);
  }, []);

  const refreshNow = useCallback(async () => {
    const target = hubUrlRef.current;
    const probe = await probeAuraHub(target);
    if (hubUrlRef.current !== target) return;
    if (probe.ok && probe.state) {
      // If currently pointed at a local mock/tunnel (127.0.0.1), prefer a real LAN RDK X5 if one is online.
      let isLocalTarget = false;
      try {
        isLocalTarget = new URL(target).hostname === "127.0.0.1";
      } catch {
        isLocalTarget = false;
      }
      if (isLocalTarget && !localLanUpgradeCheckedRef.current && !autoDiscoverInFlightRef.current) {
        localLanUpgradeCheckedRef.current = true;
        autoDiscoverInFlightRef.current = true;
        try {
          const discovered = await scanDevices();
          const lanDevice = discovered.find((d) => d.host !== "127.0.0.1");
          if (lanDevice && hubUrlRef.current === target) {
            const verify = await probeAuraHub(lanDevice.endpoint);
            if (verify.ok && verify.state && hubUrlRef.current === target) {
              setAuraHubBaseUrl(lanDevice.endpoint);
              hubUrlRef.current = lanDevice.endpoint;
              setHubUrl(lanDevice.endpoint);
              setStatus(verify.state);
              setLatencyMs(verify.latencyMs);
              setConnectionState("online");
              setLastError("");
              void syncNativeBoardEndpoint(lanDevice.endpoint);
              return;
            }
          }
        } finally {
          autoDiscoverInFlightRef.current = false;
        }
      }
      setStatus(probe.state);
      setLatencyMs(probe.latencyMs);
      setConnectionState("online");
      setLastError("");
      void syncNativeBoardEndpoint(target);
      return;
    }

    // Current endpoint unreachable: auto-discover online RDK X5 on active LAN/Wi-Fi (rate-limited to 15s)
    const now = Date.now();
    if (!autoDiscoverInFlightRef.current && now - lastAutoDiscoverTsRef.current >= 15_000) {
      autoDiscoverInFlightRef.current = true;
      lastAutoDiscoverTsRef.current = now;
      setConnectionState("checking");
      try {
        const discovered = await scanDevices();
        const best = pickBestDiscoveredDevice(discovered);
        if (best && hubUrlRef.current === target) {
          const verify = await probeAuraHub(best.endpoint);
          if (verify.ok && verify.state && hubUrlRef.current === target) {
            setAuraHubBaseUrl(best.endpoint);
            hubUrlRef.current = best.endpoint;
            setHubUrl(best.endpoint);
            setStatus(verify.state);
            setLatencyMs(verify.latencyMs);
            setConnectionState("online");
            setLastError("");
            void syncNativeBoardEndpoint(best.endpoint);
            return;
          }
        }
      } finally {
        autoDiscoverInFlightRef.current = false;
      }
    }

    if (hubUrlRef.current !== target) return;
    setStatus(null);
    setLatencyMs(null);
    setConnectionState("offline");
    setLastError(humanizeError(probe.error, { endpoint: target }));
  }, [scanDevices, syncNativeBoardEndpoint]);

  useEffect(() => {
    let active = true;
    let timer: number;
    let nextTrace = 0;
    let nextProbe = 0;
    let traceInFlight = false;
    let traces: NonNullable<Awaited<ReturnType<typeof fetchBlackboxTraces>>>["traces"] = [];
    const tick = async () => {
      const start = performance.now();
      const target = hubUrlRef.current;
      if (watching) {
        const data = await fetchAuraLiveTelemetry(target);
        if (!active || target !== hubUrlRef.current) return;
        if (data) {
          const ms = Math.round(performance.now() - start);
          if (!traceInFlight && start >= nextTrace) {
            nextTrace = start + 4000;
            traceInFlight = true;
            void fetchBlackboxTraces(20, target).then(result => {
              if (active && result) traces = result.traces;
              traceInFlight = false;
            });
          }
          const batch = traces;
          traces = [];
          setLatest(old => aggregate(target, true, ms, data, old, batch));
          setConnectionState("online");
          setLatencyMs(ms);
          setLastError("");
        } else {
          setLatest(undefined);
          if (start >= nextProbe) {
            nextProbe = start + 2500;
            await refreshNow();
          }
        }
      } else {
        await refreshNow();
      }
      if (active) timer = window.setTimeout(tick, watching ? Math.max(50, 380 - (performance.now() - start)) : 10000);
    };
    void refreshPairing().then(() => { if (active) void tick(); });
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [refreshNow, refreshPairing, watching, hubUrl]);

  const connectToHost = useCallback(async (rawUrl: string): Promise<ConnectHostResult> => {
    const normalized = normalizeHubUrlInput(rawUrl);
    if (!normalized) {
      return {
        ok: false,
        url: rawUrl,
        message: "设备地址格式有误，请输入有效的局域网 IP（例如 192.168.1.100 或 http://192.168.1.100:18080）。",
      };
    }

    setAuraHubBaseUrl(normalized);
    hubUrlRef.current = normalized;
    setHubUrl(normalized);
    setLatest(undefined);
    setConnectionState("checking");
    setLastError("");

    const probe = await probeAuraHub(normalized);
    if (hubUrlRef.current !== normalized) {
      return { ok: false, url: normalized, message: "连接地址已变更" };
    }

    if (probe.ok && probe.state) {
      setStatus(probe.state);
      setLatencyMs(probe.latencyMs);
      setConnectionState("online");
      setLastError("");
      void syncNativeBoardEndpoint(normalized);
      return {
        ok: true,
        url: normalized,
        latencyMs: probe.latencyMs,
        message: `已成功连接到 AURA-X5（${normalized} · 延迟 ${probe.latencyMs}ms）`,
      };
    }

    const msg = humanizeError(probe.error, { endpoint: normalized, action: "连接设备" });
    setStatus(null);
    setLatencyMs(null);
    setConnectionState("offline");
    setLastError(msg);
    return { ok: false, url: normalized, message: msg };
  }, [syncNativeBoardEndpoint]);

  const snapshot = useMemo(() => watching && connectionState === "online" && latest?.device.endpoint === hubUrl
    ? latest : aggregate(hubUrl, connectionState === "online", latencyMs, null),
    [watching, latest, hubUrl, connectionState, latencyMs]);

  const value = useMemo<AuraDeviceContextValue>(
    () => ({
      snapshot, setWatching,
      hubUrl,
      connectionState,
      status,
      latencyMs,
      lastError,
      pairing,
      wizardOpen,
      openPairingWizard: () => setWizardOpen(true),
      closePairingWizard: () => setWizardOpen(false),
      connectToHost,
      refreshNow,
      refreshPairing,
      scanDevices,
    }),
    [
      snapshot, hubUrl,
      connectionState,
      status,
      latencyMs,
      lastError,
      pairing,
      wizardOpen,
      connectToHost,
      refreshNow,
      refreshPairing,
      scanDevices,
    ],
  );

  return <AuraDeviceContext.Provider value={value}>{children}</AuraDeviceContext.Provider>;
}

export function useAuraDevice(): AuraDeviceContextValue {
  return useContext(AuraDeviceContext);
}
