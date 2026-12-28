import { DesktopOnlyError } from "./runtime";

export interface ErrorContext {
  endpoint?: string;
  action?: string;
}

export function humanizeError(error: unknown, context?: ErrorContext): string {
  if (error instanceof DesktopOnlyError) {
    return error.message;
  }

  const raw =
    error instanceof Error
      ? error.message
      : typeof error === "string"
        ? error
        : typeof error === "object" && error !== null && "message" in error && typeof (error as { message: unknown }).message === "string"
          ? (error as { message: string }).message
          : "";

  const normalized = raw.trim();
  const lower = normalized.toLowerCase();
  const rawEndpoint = (context?.endpoint || "").trim();
  const isDefaultLoopback = /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?\/?$/i.test(rawEndpoint);
  const endpointHint = rawEndpoint && !isDefaultLoopback ? `（${rawEndpoint}）` : "";
  const actionPrefix = context?.action ? `${context.action}失败：` : "";

  if (!normalized) {
    return `${actionPrefix}操作未能完成，请稍后重试。`;
  }

  if (lower.includes("model_not_configured")) {
    return "尚未配置本机 AI 模型密钥。请先打开「设置 → AI 模型」填入真实 API Key 后再试。";
  }

  if (
    lower.includes("reading 'invoke'") ||
    lower.includes("__tauri_internals__") ||
    lower.includes("desktop_required") ||
    lower.includes("仅在桌面应用中可用") ||
    lower.includes("需要在 aura 桌面端")
  ) {
    return `${actionPrefix}该操作依赖本机系统能力，请在 AURA 桌面客户端中执行。`;
  }

  if (
    lower.includes("failed to fetch") ||
    lower.includes("networkerror") ||
    lower.includes("load failed") ||
    lower.includes("err_connection_refused") ||
    lower.includes("econnrefused")
  ) {
    return `${actionPrefix}无法连接到 AURA-X5 设备${endpointHint}。请确认设备已开机且与电脑处于同一局域网，或打开「设备配对向导」重新扫描。`;
  }

  if (
    lower.includes("timeout") ||
    lower.includes("timed out") ||
    lower.includes("aborted") ||
    lower.includes("aborterror")
  ) {
    return `${actionPrefix}设备响应超时${endpointHint}。请检查网络连接或稍后重试。`;
  }

  if (lower.includes("请先配对") || lower.includes("未配对")) {
    return `${actionPrefix}当前尚未完成设备加密配对，请先点击「配对向导」绑定你的 AURA-X5。`;
  }

  if (lower.includes("unexpected token") || lower.includes("json")) {
    return `${actionPrefix}设备返回的数据格式异常${endpointHint}，请检查节点地址是否指向 AURA-X5 服务端口（默认 18080）。`;
  }

  if (lower.includes("0x887a0004") || lower.includes("capture.rs") || lower.includes("dxgi")) {
    return `${actionPrefix}当前桌面画面采集暂未就绪（可能是锁屏或显卡切换），系统已自动跳过本次截屏，稍后会恢复。`;
  }

  return actionPrefix && !normalized.startsWith(actionPrefix)
    ? `${actionPrefix}${normalized}`
    : normalized;
}

/**
 * Scrub internal error codes, source filenames, and raw system tags before showing AI prose to ordinary users.
 */
export function sanitizeAgentDisplayText(raw: string): string {
  if (!raw) return "";
  return raw
    .replace(/0x887A0004/gi, "画面采集暂未就绪")
    .replace(/\bcapture\.rs\b/gi, "屏幕采集模块")
    .replace(/\bdesktop_manual\b/gi, "主动汇报")
    .replace(/\bdelegate_to_worker\b/gi, "任务助手")
    .replace(/\bRAW:\s*/g, "")
    .trim();
}
