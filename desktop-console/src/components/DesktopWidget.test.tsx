import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DesktopWidget } from "./DesktopWidget";
import { api } from "../lib/api";
import type { BootstrapPayload } from "../types";

vi.mock("../lib/api", () => ({
  api: {
    bootstrap: vi.fn(),
    setRecordingPaused: vi.fn(),
    activateWidget: vi.fn(),
  },
}));

vi.mock("@tauri-apps/api/event", () => ({ listen: vi.fn(async () => vi.fn()) }));

vi.mock("@tauri-apps/api/window", () => ({
  getCurrentWindow: () => ({ hide: vi.fn() }),
}));

const payload: BootstrapPayload = {
  today: "2026-11-18",
  online: true,
  wallpaperAttached: true,
  captureStatus: "active",
  settings: {
    onboardingComplete: true,
    recordingPaused: false,
    captureIntervalSeconds: 60,
    screenshotRetentionDays: 7,
    captureAllMonitors: false,
    iconSafeArea: "left",
    reducedMotion: false,
    launchOnStartup: true,
    activationShortcut: "Ctrl+Alt+T",
    provider: {
      kind: "openai_responses",
      baseUrl: "https://api.openai.com/v1",
      model: "gpt-4.1-mini",
      hasApiKey: true,
      capabilities: {
        imageInput: true,
        structuredOutput: true,
        storageControl: true,
        maxImages: 6,
        maxBytes: 20_000_000,
        timeoutSeconds: 90,
      },
    },
    privacyRules: [],
  },
};

describe("DesktopWidget", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.bootstrap).mockResolvedValue(structuredClone(payload));
    vi.mocked(api.setRecordingPaused).mockResolvedValue(undefined);
    vi.mocked(api.activateWidget).mockResolvedValue(undefined);
  });

  it("shows the current recording state and pauses capture", async () => {
    const user = userEvent.setup();
    render(<DesktopWidget />);
    expect(await screen.findByText("2026-11-18")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "暂停记录" }));
    expect(api.setRecordingPaused).toHaveBeenCalledWith(true);
    expect(await screen.findByRole("button", { name: "继续记录" })).toBeInTheDocument();
  });

  it("opens the existing timeline, note and search surfaces", async () => {
    const user = userEvent.setup();
    render(<DesktopWidget />);
    await screen.findByText("2026-11-18");
    await user.click(screen.getByRole("button", { name: /快速补记/ }));
    await user.click(screen.getByRole("button", { name: /搜索/ }));
    expect(api.activateWidget).toHaveBeenNthCalledWith(1, "capture");
    expect(api.activateWidget).toHaveBeenNthCalledWith(2, "search");
  });
});
