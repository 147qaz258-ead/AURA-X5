import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { SettingsOverlay } from "./SettingsOverlay";
import type { AppSettings } from "../types";
import { api } from "../lib/api";
import type { UpdateStatus } from "../types";

const settings: AppSettings = {
  onboardingComplete: true,
  recordingPaused: false,
  captureIntervalSeconds: 60,
  screenshotRetentionDays: 7,
  captureAllMonitors: false,
  iconSafeArea: "left",
  reducedMotion: false,
  launchOnStartup: false,
  activationShortcut: "Ctrl+Alt+T",
  provider: {
    kind: "openai_responses",
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
    hasApiKey: false,
    capabilities: {
      imageInput: true,
      structuredOutput: true,
      storageControl: true,
      maxImages: 10,
      maxBytes: 10_000_000,
      timeoutSeconds: 60,
    },
  },
  privacyRules: [{ id: "rule-1", kind: "process", pattern: "password-manager.exe", enabled: true }],
};

describe("SettingsOverlay", () => {
  it("shows local source changes and starts an in-app update", async () => {
    const user = userEvent.setup();
    const status: UpdateStatus = {
      currentVersion: "0.1.0",
      installedVersion: "0.1.0",
      sourceRoot: "E:/C_Projects/日历",
      sourceAvailable: true,
      manifestAvailable: true,
      updateAvailable: true,
      changedFileCount: 2,
      changedFiles: ["src/App.tsx", "src-tauri/src/update.rs"],
      message: "检测到 2 个源码文件变化，可以构建更新",
    };
    const statusSpy = vi.spyOn(api, "getUpdateStatus").mockResolvedValue(status);
    const startSpy = vi.spyOn(api, "startUpdate").mockResolvedValue("更新任务已启动");
    render(<SettingsOverlay settings={settings} onClose={vi.fn()} onSave={vi.fn()} onDataChanged={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: /软件更新/ }));
    expect(await screen.findByText("检测到的变化")).toBeInTheDocument();
    expect(screen.getByText("src/App.tsx")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /构建并安装更新/ }));
    expect(startSpy).toHaveBeenCalledTimes(1);
    expect(statusSpy).toHaveBeenCalled();
    statusSpy.mockRestore();
    startSpy.mockRestore();
  });

  it("keeps settings draft local and emits the saved settings", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(
      <SettingsOverlay
        settings={settings}
        onClose={vi.fn()}
        onSave={onSave}
        onDataChanged={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /桌面应用/ }));
    await user.click(screen.getByText("减少动态效果"));
    await user.click(screen.getByRole("button", { name: /保存设置/ }));

    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave.mock.calls[0][0].reducedMotion).toBe(true);
    expect(onSave.mock.calls[0][0].captureAllMonitors).toBe(false);
  });
});
