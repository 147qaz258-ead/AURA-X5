import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useKeyboardShortcuts } from "./useKeyboardShortcuts";

describe("useKeyboardShortcuts", () => {
  it("opens command overlays and closes the top layer", () => {
    const setOverlay = vi.fn();
    const closeTopLayer = vi.fn();
    const selectDate = vi.fn();
    const focusDate = { current: "2026-11-18" };

    renderHook(() => useKeyboardShortcuts({
      overlay: null,
      hasEventDetail: false,
      today: "2026-11-18",
      focusDate,
      closeTopLayer,
      selectDate,
      setOverlay,
    }));

    act(() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true })));
    expect(setOverlay).toHaveBeenCalledWith("search");
    act(() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(closeTopLayer).toHaveBeenCalledTimes(1);
  });

  it("moves the focused calendar date by keyboard", () => {
    const selectDate = vi.fn();
    renderHook(() => useKeyboardShortcuts({
      overlay: null,
      hasEventDetail: false,
      today: "2026-11-18",
      focusDate: { current: "2026-11-18" },
      closeTopLayer: vi.fn(),
      selectDate,
      setOverlay: vi.fn(),
    }));

    act(() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
    expect(selectDate).toHaveBeenCalledWith("2026-11-19");
  });
});
