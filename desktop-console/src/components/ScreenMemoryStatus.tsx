import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { api } from "../lib/api";
import { humanizeError } from "../lib/errorTranslator";
import type { BootstrapPayload, ScreenMemoryProgress } from "../types";

const timestamp = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function formatTime(value: string | null | undefined, empty: string) {
  return value ? timestamp.format(new Date(value)) : empty;
}

type AnalysisStatus = { status: string; message?: string; written?: number };

export function ScreenMemoryStatus({ settings, captureStatus }: BootstrapPayload) {
  const [progress, setProgress] = useState<ScreenMemoryProgress | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisStatus | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [manualRunning, setManualRunning] = useState(false);

  const isPreview = captureStatus === "browser_preview";

  useEffect(() => {
    if (isPreview) {
      setProgress({ lastCaptureAt: null, pendingCount: 0, lastWriteAt: null });
      return;
    }
    let disposed = false;
    let latestRequest = 0;
    const refresh = () => {
      const request = ++latestRequest;
      void api
        .screenMemoryProgress()
        .then((value) => {
          if (disposed || request !== latestRequest) return;
          setProgress(value);
          setUnavailable(false);
        })
        .catch(() => {
          if (!disposed && request === latestRequest) setUnavailable(true);
        });
    };
    refresh();
    const cleanup = Promise.allSettled(
      window.__TAURI_INTERNALS__
        ? [
            listen("capture-status", refresh),
            listen<AnalysisStatus>("analysis-status", ({ payload }) => {
              if (!disposed) setAnalysis(payload);
              refresh();
            }),
          ]
        : [],
    );
    const timer = window.setInterval(refresh, 15_000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
      void cleanup.then((results) => {
        for (const result of results) {
          if (result.status === "fulfilled") result.value();
        }
      });
    };
  }, [isPreview]);

  const runAnalysisNow = async () => {
    if (manualRunning || isPreview) return;
    setManualRunning(true);
    try {
      const written = await api.runAnalysis();
      setAnalysis({ status: "complete", written });
      try {
        setProgress(await api.screenMemoryProgress());
        setUnavailable(false);
      } catch {
        setUnavailable(true);
      }
    } catch (error) {
      setAnalysis({
        status: "retry",
        message: humanizeError(error, { action: "文字识别" }),
      });
    } finally {
      setManualRunning(false);
    }
  };

  if (isPreview) {
    return (
      <section className="screen-memory-status" aria-label="屏幕记忆状态">
        <div className="screen-memory-heading">
          <strong>屏幕记忆</strong>
          <span role="status">浏览器体验模式不会录制屏幕</span>
        </div>
        <p style={{ margin: "10px 0 0", color: "var(--muted)", lineHeight: 1.55 }}>
          自动截屏与本地文字识别需在 AURA 桌面客户端中运行；当前浏览器仅用于预览与手动记录。
        </p>
      </section>
    );
  }

  const isRunning = manualRunning || analysis?.status === "running";
  const failure = analysis && ["retry", "offline", "permission_required"].includes(analysis.status);
  let state = settings.provider.hasApiKey ? "视觉模型已就绪" : "本地离线识别已就绪";
  if (unavailable) state = "读取状态失败";
  else if (settings.recordingPaused) state = "已暂停记录";
  else if (captureStatus === "unavailable") state = "截图暂时不可用";
  else if (failure) state = "识别遇到问题";
  else if (isRunning) state = "正在识别截图";
  else if (analysis?.status === "complete") {
    state = analysis.written ? `刚写入 ${analysis.written} 条记忆` : "本批没有新增记忆";
  } else if (progress && !progress.lastCaptureAt) {
    state = "等待首次自动捕获";
  }

  const description = failure && state === "识别遇到问题" ? analysis.message : undefined;
  const empty = progress ? undefined : "—";
  const canRunNow = Boolean(progress && progress.pendingCount > 0 && !settings.recordingPaused && !isRunning);

  return (
    <section className="screen-memory-status" aria-label="屏幕记忆状态">
      <div className="screen-memory-heading">
        <strong>屏幕记忆</strong>
        <span role="status" title={description} className={description ? "screen-memory-error" : undefined}>
          {description || state}
        </span>
        <button
          type="button"
          className="screen-memory-action"
          disabled={!canRunNow}
          onClick={() => void runAnalysisNow()}
          title={canRunNow ? "立即处理待分析截图" : "当前没有待分析截图，完成下次自动截屏后即可识别"}
        >
          {isRunning ? "识别中…" : "立即识别"}
        </button>
      </div>
      <dl>
        <div>
          <dt>上次截图</dt>
          <dd>{formatTime(progress?.lastCaptureAt, empty ?? "尚未捕获")}</dd>
        </div>
        <div>
          <dt>待分析</dt>
          <dd>{progress ? `${progress.pendingCount} 张` : "—"}</dd>
        </div>
        <div>
          <dt>上次写入</dt>
          <dd>{formatTime(progress?.lastWriteAt, empty ?? "暂无记录")}</dd>
        </div>
      </dl>
      {progress && progress.pendingCount === 0 && !settings.recordingPaused && (
        <p style={{ margin: "10px 0 0", fontSize: 11, color: "var(--muted)", lineHeight: 1.5 }}>
          暂无待分析截图；有新画面变化时将按间隔自动记录并识别。
        </p>
      )}
    </section>
  );
}
