import { useEffect, useState } from "react";
import { CalendarDays, Eye, Pause, Play, Plus, Search, X } from "lucide-react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { listen } from "@tauri-apps/api/event";
import { api } from "../lib/api";
import type { BootstrapPayload } from "../types";

export function DesktopWidget() {
  const [bootstrap, setBootstrap] = useState<BootstrapPayload | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void api.bootstrap().then(setBootstrap);
    const unlisten = listen<boolean>("recording-state", (event) => {
      setBootstrap((current) => current ? {
        ...current,
        settings: { ...current.settings, recordingPaused: event.payload },
        captureStatus: event.payload ? "paused" : "active",
      } : current);
    });
    return () => { void unlisten.then((stop) => stop()); };
  }, []);

  const activate = async (action: "timeline" | "capture" | "search" = "timeline") => {
    setBusy(true);
    try { await api.activateWidget(action); }
    catch (error) { window.alert(error instanceof Error ? error.message : "打开时间线失败"); }
    finally { setBusy(false); }
  };

  const quit = async () => {
    if (window.confirm("确定退出 AURA 桌面端？退出后将停止记录。")) await api.quitApp();
  };

  const toggleRecording = async () => {
    if (!bootstrap || busy) return;
    setBusy(true);
    try {
      const paused = !bootstrap.settings.recordingPaused;
      await api.setRecordingPaused(paused);
      setBootstrap({
        ...bootstrap,
        settings: { ...bootstrap.settings, recordingPaused: paused },
        captureStatus: paused ? "paused" : "active",
      });
    } finally { setBusy(false); }
  };

  return (
    <main className="desktop-widget">
      <header className="widget-dragbar" onPointerDown={(event) => { if (event.button === 0 && !(event.target as HTMLElement).closest("button")) void getCurrentWindow().startDragging(); }}>
        <span className="widget-brand"><CalendarDays size={15} /> AURA WORKSPACE</span>
        <button className="widget-icon" aria-label="收起控件" onClick={() => void getCurrentWindow().hide()}><X size={15} /></button>
      </header>
      <section className="widget-content">
        <div className="widget-date">
          <strong>{bootstrap?.today ?? "正在加载…"}</strong>
          <span>{bootstrap?.settings.recordingPaused ? "记录已暂停" : bootstrap?.captureStatus === "permission_required" ? "等待模型授权" : "正在记录时间线"}</span>
        </div>
        <button className={bootstrap?.settings.recordingPaused ? "widget-record paused" : "widget-record"} disabled={!bootstrap || busy} onClick={() => void toggleRecording()}>
          {bootstrap?.settings.recordingPaused ? <Play size={15} /> : <Pause size={15} />}
          {bootstrap?.settings.recordingPaused ? "继续记录" : "暂停记录"}
        </button>
        <div className="widget-actions">
          <button disabled={busy} onClick={() => void activate("timeline")}><Eye size={15} /> 打开日历</button>
          <button disabled={busy} onClick={() => void activate("capture")}><Plus size={15} /> 快速补记</button>
          <button disabled={busy} onClick={() => void activate("search")}><Search size={15} /> 搜索</button>
        </div>
      </section>
      <footer className="widget-footer"><span>桌面快捷控件 · 拖动顶部移动</span><button className="widget-exit" onClick={() => void quit()}>退出应用</button></footer>
    </main>
  );
}
