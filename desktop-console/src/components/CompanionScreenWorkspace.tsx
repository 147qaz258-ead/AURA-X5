import { useCallback, useEffect, useState } from "react";
import {
  ExternalLink,
  Maximize2,
  Minimize2,
  MonitorSmartphone,
  RefreshCw,
  SlidersHorizontal,
  Wifi,
  WifiOff,
} from "lucide-react";
import { normalizeHubUrlInput, useAuraDevice } from "../context/AuraDeviceContext";
import "./companionScreen.css";

interface CompanionScreenWorkspaceProps {
  onOpenExternal?: (url: string) => void;
  onClose?: () => void;
}

const CUSTOM_SCREEN_URL_KEY = "aura.companion_screen_url.v1";

function readCustomUrl(): string {
  try {
    return window.localStorage.getItem(CUSTOM_SCREEN_URL_KEY)?.trim() ?? "";
  } catch {
    return "";
  }
}

function saveCustomUrl(url: string): void {
  try {
    const clean = url.trim();
    if (clean) window.localStorage.setItem(CUSTOM_SCREEN_URL_KEY, clean);
    else window.localStorage.removeItem(CUSTOM_SCREEN_URL_KEY);
  } catch {
    // ignore storage errors
  }
}

export function CompanionScreenWorkspace({ onOpenExternal }: CompanionScreenWorkspaceProps) {
  const device = useAuraDevice();
  const [customUrl, setCustomUrl] = useState<string>(() => readCustomUrl());
  const [activeScreenUrl, setActiveScreenUrl] = useState<string>(() => readCustomUrl() || device.hubUrl);
  const [screenReachable, setScreenReachable] = useState<boolean | null>(null);
  const [checking, setChecking] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [note, setNote] = useState("");

  useEffect(() => {
    if (!customUrl && device.hubUrl) {
      setActiveScreenUrl(device.hubUrl);
    }
  }, [customUrl, device.hubUrl]);

  const probeScreenUrl = useCallback(async (target: string) => {
    const clean = target.trim();
    if (!clean) {
      setScreenReachable(false);
      return false;
    }
    setChecking(true);
    setNote("");
    try {
      await fetch(clean, { mode: "no-cors", signal: AbortSignal.timeout(2500) });
      setScreenReachable(true);
      return true;
    } catch {
      setScreenReachable(false);
      return false;
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    if (device.connectionState === "online" && !customUrl) {
      setScreenReachable(true);
      setActiveScreenUrl(device.hubUrl);
      return;
    }
    void probeScreenUrl(activeScreenUrl);
  }, [activeScreenUrl, customUrl, device.connectionState, device.hubUrl, probeScreenUrl]);

  const handleApplyUrl = async () => {
    const raw = customUrl.trim();
    if (!raw) {
      saveCustomUrl("");
      setActiveScreenUrl(device.hubUrl);
      const ok = await probeScreenUrl(device.hubUrl);
      setNote(ok ? "已切回当前设备伴侣屏地址。" : "当前设备未在线，可先打开配对向导扫描连接。");
      return;
    }
    const normalized = normalizeHubUrlInput(raw);
    if (!normalized) {
      setNote("请输入有效的地址（例如 192.168.1.100:18080 或 http://127.0.0.1:18088）。");
      return;
    }
    saveCustomUrl(normalized);
    setCustomUrl(normalized);
    setActiveScreenUrl(normalized);
    const ok = await probeScreenUrl(normalized);
    if (ok) {
      setReloadNonce((n) => n + 1);
      setNote("已连通 7 寸伴侣屏界面，现在可以直接点击画面交互。");
    } else {
      setNote("未能连接到该伴侣屏地址，请确认设备已开机或本地伴侣屏服务已运行。");
    }
  };

  const iframeSrc = activeScreenUrl
    ? `${activeScreenUrl.replace(/\/+$/, "")}/${reloadNonce ? `?r=${reloadNonce}` : ""}`
    : "";

  return (
    <section className="companion-workspace" aria-label="7 寸伴侣屏联动视图">
      <header className="companion-topbar">
        <div className="companion-title">
          <div className="companion-mark">
            <MonitorSmartphone size={19} />
          </div>
          <div>
            <h2>7 寸伴侣屏</h2>
            <p>
              {screenReachable
                ? "实时镜像与互动视图 · 可在电脑端直接查看并点按伴侣屏画面"
                : "连接 AURA-X5 设备或本地伴侣屏服务后，可在这里实时预览并联动交互"}
            </p>
          </div>
          <span className={`companion-pill ${screenReachable ? "online" : "offline"}`}>
            {screenReachable ? <Wifi size={12} /> : <WifiOff size={12} />}
            {checking ? "检测中…" : screenReachable ? "已连接" : "未连接"}
          </span>
        </div>

        <div className="companion-actions">
          <div className="companion-url-box">
            <input
              aria-label="伴侣屏服务地址"
              value={customUrl}
              onChange={(e) => setCustomUrl(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleApplyUrl();
              }}
              placeholder="输入设备或本地伴侣屏地址（选填）"
            />
            <button type="button" disabled={checking} onClick={() => void handleApplyUrl()}>
              <RefreshCw size={13} className={checking ? "spin" : ""} />
              {checking ? "检测中" : "连接"}
            </button>
          </div>

          <button
            type="button"
            className="soft-button"
            onClick={() => {
              setReloadNonce((n) => n + 1);
              void probeScreenUrl(activeScreenUrl);
            }}
          >
            <RefreshCw size={14} /> 刷新画面
          </button>
          <button type="button" className="soft-button" onClick={() => setExpanded((v) => !v)}>
            {expanded ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
            {expanded ? "标准比例" : "铺满视图"}
          </button>
          {screenReachable && iframeSrc && onOpenExternal && (
            <button type="button" className="soft-button" onClick={() => onOpenExternal(iframeSrc)}>
              <ExternalLink size={14} /> 独立打开
            </button>
          )}
          <button type="button" className="primary-button" onClick={device.openPairingWizard}>
            <SlidersHorizontal size={14} /> 配对向导
          </button>
        </div>
      </header>

      {note && (
        <div className="companion-note" role="status">
          <span>{note}</span>
          <button type="button" onClick={() => setNote("")}>关闭</button>
        </div>
      )}

      <div className={`companion-stage${expanded ? " is-expanded" : ""}`}>
        {screenReachable ? (
          <div className="companion-bezel">
            <div className="companion-bezel-bar">
              <span>AURA-X5 · 7 寸触控伴侣屏（1024×600）</span>
              <small>{device.connectionState === "online" ? "硬件主控实时在线" : "已接入伴侣屏服务"}</small>
            </div>
            <div className="companion-iframe-wrap">
              <iframe
                key={`${activeScreenUrl}-${reloadNonce}`}
                src={iframeSrc}
                title="AURA-X5 7 寸伴侣屏实时画面"
                className="companion-iframe"
                allow="autoplay"
              />
            </div>
          </div>
        ) : (
          <div className="companion-empty-card">
            <div className="companion-empty-icon">
              <MonitorSmartphone size={32} />
            </div>
            <h3>尚未检测到 7 寸伴侣屏服务</h3>
            <p>
              7 寸伴侣屏用于随时展示星航员伙伴、今日日程、电脑投屏与主动提醒。连上你的 AURA-X5 硬件设备后，这里会自动呈现真实的实时伴侣屏。
            </p>
            <ol className="companion-guide-steps">
              <li>确认 AURA-X5 已通电并与电脑处于同一局域网（或通过 USB 线直连）。</li>
              <li>点击下方「打开配对向导」自动扫描局域网设备并完成 6 位码绑定。</li>
              <li>如果你在当前电脑上单独运行了伴侣屏服务，也可以在上方输入框填写其地址并点击「连接」。</li>
            </ol>
            <div className="companion-empty-actions">
              <button type="button" className="primary-button" onClick={device.openPairingWizard}>
                <SlidersHorizontal size={14} /> 打开配对向导
              </button>
              <button type="button" className="secondary-button" disabled={checking} onClick={() => void probeScreenUrl(activeScreenUrl)}>
                <RefreshCw size={14} className={checking ? "spin" : ""} /> 重新检测连接
              </button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
