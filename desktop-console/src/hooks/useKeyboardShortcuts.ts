import { useEffect, type MutableRefObject } from "react";
import { isoDate, moveDay } from "../lib/calendar";

export type OverlayName = "search" | "chats" | "memory" | "projects" | "connectors" | "capture" | "schedule" | "settings" | null;

export interface UseKeyboardShortcutsOptions {
  overlay: OverlayName;
  hasEventDetail: boolean;
  today?: string;
  focusDate: MutableRefObject<string | null>;
  closeTopLayer: () => void;
  selectDate: (date: string) => void;
  setOverlay: (overlay: Exclude<OverlayName, null>) => void;
}

export function useKeyboardShortcuts({
  overlay,
  hasEventDetail,
  today,
  focusDate,
  closeTopLayer,
  selectDate,
  setOverlay,
}: UseKeyboardShortcutsOptions) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      const target = event.target;
      if (event.key !== "Escape" && target instanceof Element && target.closest("input, textarea, select, [contenteditable=true], [role=separator]")) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOverlay("search");
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "n") {
        event.preventDefault();
        setOverlay("capture");
      } else if ((event.ctrlKey || event.metaKey) && event.key === ",") {
        event.preventDefault();
        setOverlay("settings");
      } else if (event.key === "Escape") {
        event.preventDefault();
        closeTopLayer();
      } else if (!overlay && !hasEventDetail && ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) {
        event.preventDefault();
        const delta = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : event.key === "ArrowUp" ? -7 : 7;
        selectDate(moveDay(focusDate.current ?? today ?? isoDate(new Date()), delta));
      } else if (!overlay && event.key.toLowerCase() === "t") {
        event.preventDefault();
        selectDate(today ?? isoDate(new Date()));
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [closeTopLayer, focusDate, hasEventDetail, overlay, selectDate, setOverlay, today]);
}
