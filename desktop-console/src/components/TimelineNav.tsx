import { useEffect, useRef, useState } from "react";
import {
  Activity,
  Brain,
  CalendarDays,
  ChevronDown,
  Cpu,
  Globe,
  MonitorSmartphone,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Play,
  Radar,
  Search,
  Settings2,
  Sparkles,
  Target,
  Wifi,
  WifiOff,
  type LucideIcon,
} from "lucide-react";
import { useAuraDevice } from "../context/AuraDeviceContext";
import type { BootstrapPayload } from "../types";
import { ScreenMemoryStatus } from "./ScreenMemoryStatus";

export function Wordmark() {
  return (
    <div className="aura-mark">
      <svg viewBox="0 0 48 48" width="40" height="40" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="orbit" x1="0%" y1="0%" x2="100%" y2="80%">
            <stop stopColor="#91e8ff" />
            <stop offset=".52" stopColor="#99a5ff" />
            <stop offset="1" stopColor="#d399ff" />
          </linearGradient>
        </defs>
        <g stroke="url(#orbit)" strokeWidth="2.3">
          <circle cx="23" cy="24" r="15.6" />
          <ellipse cx="23" cy="24" rx="23.5" ry="7.1" transform="rotate(-38 23 24)" />
        </g>
        <path fill="white" d="M36 0q.9 6.7 7.5 7.5Q36.9 8.4 36 15q-.9-6.6-7.5-7.5Q35.1 6.7 36 0" />
      </svg>
      <div>
        AURA<small>WORKSPACE</small>
      </div>
    </div>
  );
}

export type Workspace = "calendar" | "knowledge" | "goals" | "radar" | "agent" | "companion" | "device";
export type NavTarget = Workspace | "browser" | "settings" | "search";

interface Props {
  bootstrap: BootstrapPayload;
  active: Workspace;
  browserOpen?: boolean;
  notice: boolean;
  collapsed: boolean;
  mobileOpen?: boolean;
  onCollapse: () => void;
  onCloseMobile?: () => void;
  onRecording: () => void;
  onNavigate: (target: NavTarget) => void;
}

export function TimelineNav({
  bootstrap,
  active,
  browserOpen = false,
  notice,
  collapsed,
  mobileOpen = false,
  onCollapse,
  onCloseMobile,
  onRecording,
  onNavigate,
}: Props) {
  const device = useAuraDevice();
  const [screenMemoryOpen, setScreenMemoryOpen] = useState(false);
  const recorderRef = useRef<HTMLDivElement | null>(null);
  const { settings, captureStatus } = bootstrap;
  const paused = settings.recordingPaused;
  const isPreview = captureStatus === "browser_preview";

  useEffect(() => {
    if (!screenMemoryOpen) return;
    const handlePointerDown = (event: MouseEvent) => {
      if (recorderRef.current && !recorderRef.current.contains(event.target as Node)) {
        setScreenMemoryOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setScreenMemoryOpen(false);
    };
    window.addEventListener("mousedown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("mousedown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [screenMemoryOpen]);

  const status = isPreview
    ? "仅桌面端"
    : paused
      ? "已暂停"
      : captureStatus === "unavailable"
        ? "采集不可用"
        : captureStatus === "permission_required"
          ? "需授权"
          : "记录中";

  const isRecordingActive = !isPreview && status === "记录中";

  const handleClick = (target: NavTarget) => {
    setScreenMemoryOpen(false);
    onNavigate(target);
    onCloseMobile?.();
  };

  const link = (target: NavTarget, icon: LucideIcon, label: string, title = label) => {
    const Icon = icon;
    const isCurrent = target === active || (target === "browser" && browserOpen);
    return (
      <button
        type="button"
        key={target}
        className={`nav-link nav-${target}`}
        aria-current={isCurrent ? "page" : undefined}
        title={title}
        aria-label={title}
        onClick={() => handleClick(target)}
      >
        <Icon size={18} />
        <span>{label}</span>
        {target === "search" && <kbd>Ctrl K</kbd>}
        {target === "goals" && notice && <i className="study-dot" aria-label="有未完成计划提醒" />}
      </button>
    );
  };

  return (
    <aside
      className={`timeline-nav${collapsed ? " compact" : ""}${mobileOpen ? " mobile-open" : ""}`}
      aria-label="主导航侧栏"
    >
      <Wordmark />
      {link("search", Search, "搜索记忆", "搜索记忆与日程")}
      <nav aria-label="主导航">
        <h2>工作空间</h2>
        {link("calendar", CalendarDays, "时间日历", "时间日历")}
        {link("knowledge", Brain, "记忆与项目", "打开记忆库、项目图谱、对话归档与数据源")}
        {link("goals", Target, "目标与计划", "打开个人目标与每日计划")}
        {link("radar", Radar, "机会雷达", "打开机会雷达")}
        <h2>AURA 伙伴</h2>
        {link("agent", Sparkles, "AURA 智能体", "打开智能体对话、主动建议复盘与深度助手")}
        {link("companion", MonitorSmartphone, "7 寸伴侣屏", "打开 7 寸伴侣屏实时联动与互动界面")}
        {link("device", Activity, "设备与感知", "打开 AURA-X5 设备连接、传感器与状态中心")}
      </nav>

      <div className="nav-bottom">
        <button
          type="button"
          className={`nav-device-pill state-${device.connectionState}`}
          onClick={() => {
            device.openPairingWizard();
            onCloseMobile?.();
          }}
          title={
            device.connectionState === "online"
              ? `已连接 ${device.hubUrl}，点击管理配对`
              : "点击打开 AURA-X5 设备扫描与加密配对向导"
          }
        >
          {device.connectionState === "online" ? <Wifi size={15} /> : device.connectionState === "checking" ? <Cpu size={15} /> : <WifiOff size={15} />}
          <span>
            <strong>
              {device.connectionState === "online"
                ? "AURA-X5 已连接"
                : device.connectionState === "checking"
                  ? "正在检测设备"
                  : "连接 AURA-X5"}
            </strong>
            <small>
              {device.connectionState === "online"
                ? `${device.snapshot.device.temp_c != null ? `${device.snapshot.device.temp_c}°C · ` : ""}${device.snapshot.device.latency_ms ?? "—"}ms`
                : "点击扫描或配对"}
            </small>
          </span>
        </button>

        <div
          ref={recorderRef}
          className="recorder"
          data-active={isRecordingActive}
          data-preview={isPreview}
        >
          <div className="recorder-popover-wrap">
            <button
              type="button"
              className="recorder-trigger"
              aria-expanded={screenMemoryOpen}
              title={`屏幕记忆 · ${status}`}
              onClick={() => setScreenMemoryOpen((open) => !open)}
            >
              <i />
              <span>
                屏幕记忆<small>{status}</small>
              </span>
              <ChevronDown size={14} className={screenMemoryOpen ? "rotated" : undefined} />
            </button>
            {screenMemoryOpen && (
              <div className="recorder-popover-panel">
                <ScreenMemoryStatus {...bootstrap} />
              </div>
            )}
          </div>
          {!isPreview && (
            <button type="button" onClick={onRecording} title={paused ? "继续记录" : "暂停记录"}>
              {paused ? <Play size={14} fill="currentColor" /> : <Pause size={14} fill="currentColor" />}
            </button>
          )}
        </div>

        <div className="nav-footer">
          {link("settings", Settings2, "设置", "应用设置")}
          <button
            type="button"
            className="collapse-nav"
            onClick={() => handleClick("browser")}
            title={browserOpen ? "收起内置浏览器" : "打开内置浏览器"}
            aria-label={browserOpen ? "收起内置浏览器" : "打开内置浏览器"}
          >
            <Globe size={16} />
          </button>
          <button
            type="button"
            className="collapse-nav"
            onClick={onCollapse}
            title={collapsed ? "展开侧栏" : "收起侧栏"}
            aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
          >
            {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
          </button>
        </div>
      </div>
    </aside>
  );
}
