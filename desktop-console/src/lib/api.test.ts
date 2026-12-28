import { describe, expect, it } from "vitest";
import { ApiError, api, normalizeApiError } from "./api";

describe("API error contract", () => {
  it("preserves structured native error codes and retryability", () => {
    const error = normalizeApiError(
      { code: "network_error", message: "服务暂不可用", retryable: true },
      "semantic_search",
    );
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("network_error");
    expect(error.message).toBe("服务暂不可用");
    expect(error.retryable).toBe(true);
  });

  it("parses a serialized structured error payload", () => {
    const error = normalizeApiError(
      JSON.stringify({ code: "validation_error", message: "日期无效", retryable: false }),
      "get_day",
    );
    expect(error.code).toBe("validation_error");
    expect(error.retryable).toBe(false);
  });

  it("normalizes legacy string and Error rejections", () => {
    expect(normalizeApiError("native failure", "bootstrap").message).toBe("native failure");
    expect(normalizeApiError(new Error("fallback failure"), "get_day").message).toBe("fallback failure");
  });

  it("returns a stable fallback error for unknown rejection values", () => {
    const error = normalizeApiError(undefined, "get_event");
    expect(error.code).toBe("command_failed");
    expect(error.message).toContain("get_event");
  });
});

describe("browser API fallback", () => {
  it("rejects invalid calendar dates and months before invoking commands", () => {
    expect(() => api.getDay("2026-02-30")).toThrowError(ApiError);
    expect(() => api.getMonth(2026, 13)).toThrowError(ApiError);
  });

  it("rejects invalid calendar dates and months before invoking commands", () => {
    expect(() => api.getDay("2026-02-30")).toThrowError(ApiError);
    expect(() => api.getMonth(2026, 13)).toThrowError(ApiError);
  });

  it("validates manual notes and event times", () => {
    expect(() => api.createManualNote({ date: "2026-02-30", content: "note", isAnchor: false })).toThrowError(ApiError);
    expect(() => api.splitEvent("event-1", "25:00")).toThrowError(ApiError);
  });

  it("serves the same DayRecord contract without Tauri", async () => {
    const day = await api.getDay("2026-11-18");
    expect(day.date).toBe("2026-11-18");
    expect(Array.isArray(day.events)).toBe(true);
    expect(typeof day.pendingCount).toBe("number");
  });

  it("persists saved privacy settings to localStorage across reloads", async () => {
    const before = (await api.bootstrap()).settings;
    const updated = await api.saveSettings({
      ...before,
      captureIntervalSeconds: 120,
    });
    expect(updated.captureIntervalSeconds).toBe(120);
    const reloaded = (await api.bootstrap()).settings;
    expect(reloaded.captureIntervalSeconds).toBe(120);
  });
});
