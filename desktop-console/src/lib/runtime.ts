import { invoke } from "@tauri-apps/api/core";

export type RuntimeMode = "desktop" | "browser_preview";

export function isDesktopNative(): boolean {
  return typeof window !== "undefined" && Boolean(window.__TAURI_INTERNALS__);
}

export function getRuntimeMode(): RuntimeMode {
  return isDesktopNative() ? "desktop" : "browser_preview";
}

export class DesktopOnlyError extends Error {
  readonly code = "desktop_required";
  readonly feature: string;

  constructor(feature: string) {
    super(`「${feature}」需要系统级权限，请在 AURA 桌面客户端中使用。`);
    this.name = "DesktopOnlyError";
    this.feature = feature;
  }
}

export async function safeInvoke<T>(
  command: string,
  args?: Record<string, unknown>,
  featureLabel = "此功能",
): Promise<T> {
  if (!isDesktopNative()) {
    throw new DesktopOnlyError(featureLabel);
  }
  return invoke<T>(command, args);
}
