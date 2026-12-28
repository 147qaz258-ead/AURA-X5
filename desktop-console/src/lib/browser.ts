import { invoke } from "@tauri-apps/api/core";

export interface BrowserBounds {
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
  visible: boolean;
}

export const browserApi = {
  ensureRadarService: () => invoke<string>("ensure_radar_service"),
  createTab: (bounds: BrowserBounds & { url: string }) =>
    invoke<void>("browser_create_tab", { ...bounds }),
  setBounds: (bounds: BrowserBounds) =>
    invoke<void>("browser_set_bounds", { ...bounds }),
  setVisible: (label: string, visible: boolean) =>
    invoke<void>("browser_set_visible", { label, visible }),
  focusTab: (label: string) => invoke<void>("browser_focus_tab", { label }),
  navigate: (label: string, url: string) =>
    invoke<void>("browser_navigate", { label, url }),
  goBack: (label: string) => invoke<void>("browser_go_back", { label }),
  goForward: (label: string) => invoke<void>("browser_go_forward", { label }),
  reload: (label: string) => invoke<void>("browser_reload", { label }),
  closeTab: (label: string) => invoke<void>("browser_close_tab", { label }),
};
