import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { listen } from "@tauri-apps/api/event";
import { api, isTauri } from "../lib/api";
import { ConnectorsPanel } from "./ConnectorsPanel";
import type { ConnectorSyncProgress } from "./ConnectorsPanel";

vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(async () => vi.fn()),
}));

vi.mock("../lib/api", () => ({
  api: {
    listConnectors: vi.fn(),
    setConnectorStatus: vi.fn(),
    deleteConnector: vi.fn(),
    configureObsidianVault: vi.fn(),
    syncObsidianVault: vi.fn(),
    searchObsidianNotes: vi.fn(),
    getObsidianNote: vi.fn(),
    appendObsidianNote: vi.fn(),
    openObsidianNoteInOs: vi.fn(),
    importOfficialAiExport: vi.fn(),
  },
  isTauri: vi.fn(() => false),
}));

describe("ConnectorsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(isTauri).mockReturnValue(false);
    vi.mocked(api.listConnectors).mockResolvedValue([]);
    vi.mocked(api.searchObsidianNotes).mockResolvedValue([]);
    vi.mocked(api.configureObsidianVault).mockResolvedValue({
      id: "vault-1",
      connectorType: "obsidian_vault",
      displayName: "全新知识库",
      config: { vaultPath: "D:\\全新知识库" },
      status: "running",
      lastSyncAt: "2026-12-14T00:10:00Z",
      syncedCount: 12,
      createdAt: "2026-12-14T00:10:00Z",
      updatedAt: "2026-12-14T00:10:00Z",
    });
    vi.mocked(api.syncObsidianVault).mockResolvedValue({
      connectorId: "vault-1",
      vaultPath: "D:\\全新知识库",
      indexedCount: 12,
      updatedCount: 12,
      unchangedCount: 0,
      removedCount: 0,
      syncedAt: "2026-12-14T00:10:00Z",
    });
    vi.mocked(api.importOfficialAiExport).mockResolvedValue({
      provider: "chatgpt",
      parserVersion: "chatgpt-export-v1",
      filePath: "C:\\Downloads\\conversations.json",
      importedConversations: 3,
      importedMessages: 28,
      skippedConversations: 0,
      records: [],
    });
  });

  it("configures an explicit Obsidian Vault path and triggers incremental indexing", async () => {
    render(<ConnectorsPanel onClose={vi.fn()} />);
    expect(await screen.findByText("尚未添加本地笔记库。")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("本地笔记库路径"), {
      target: { value: "D:\\全新知识库" },
    });
    fireEvent.click(screen.getByRole("button", { name: /连接并同步笔记/ }));

    await waitFor(() =>
      expect(api.configureObsidianVault).toHaveBeenCalledWith({
        vaultPath: "D:\\全新知识库",
        displayName: undefined,
      }),
    );
    expect(api.syncObsidianVault).toHaveBeenCalledWith("vault-1", false);
  });

  it("imports a verified complete official AI export and jumps to chat archive", async () => {
    const openChats = vi.fn();
    render(<ConnectorsPanel initialTab="export" onClose={vi.fn()} onOpenChatArchive={openChats} />);

    fireEvent.change(screen.getByLabelText("官方导出文件路径"), {
      target: { value: "C:\\Downloads\\conversations.json" },
    });
    fireEvent.click(screen.getByRole("button", { name: /开始完整导入/ }));

    expect(await screen.findByText(/导入完成 · CHATGPT/)).toBeInTheDocument();
    expect(api.importOfficialAiExport).toHaveBeenCalledWith({
      filePath: "C:\\Downloads\\conversations.json",
      providerHint: undefined,
    });
    fireEvent.click(screen.getByRole("button", { name: "查看 AI 对话归档" }));
    expect(openChats).toHaveBeenCalled();
  });

  it("renders live vault sync progress from connector_sync_progress events in Tauri mode", async () => {
    vi.mocked(isTauri).mockReturnValue(true);
    const unlisten = vi.fn();
    vi.mocked(listen).mockResolvedValue(unlisten);
    let releaseSync: (() => void) | undefined;
    vi.mocked(api.syncObsidianVault).mockImplementation(
      () =>
        new Promise((resolve) => {
          releaseSync = () =>
            resolve({
              connectorId: "vault-1",
              vaultPath: "D:\\全新知识库",
              indexedCount: 12,
              updatedCount: 12,
              unchangedCount: 0,
              removedCount: 0,
              syncedAt: "2026-12-14T00:10:00Z",
            });
        }),
    );

    render(<ConnectorsPanel onClose={vi.fn()} />);
    expect(await screen.findByText("尚未添加本地笔记库。")).toBeInTheDocument();
    expect(listen).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("本地笔记库路径"), {
      target: { value: "D:\\全新知识库" },
    });
    fireEvent.click(screen.getByRole("button", { name: /连接并同步笔记/ }));

    await waitFor(() =>
      expect(listen).toHaveBeenCalledWith("connector_sync_progress", expect.any(Function)),
    );
    expect(screen.getByText("正在同步 Obsidian Vault…")).toBeInTheDocument();

    const handler = vi.mocked(listen).mock.calls[0]![1] as unknown as (
      event: { payload: ConnectorSyncProgress },
    ) => void;
    act(() => handler({ payload: { connectorId: "vault-1", phase: "scan", processed: 0, total: null } }));
    expect(screen.getByText("正在扫描 Vault 文件…")).toBeInTheDocument();

    act(() => handler({ payload: { connectorId: "vault-1", phase: "index", processed: 5, total: 120 } }));
    expect(screen.getByText("正在索引：已处理 5 篇（共 120 篇）")).toBeInTheDocument();

    act(() => handler({ payload: { connectorId: "vault-1", phase: "index", processed: 9, total: null } }));
    expect(screen.getByText("正在索引：已处理 9 篇")).toBeInTheDocument();

    act(() => handler({ payload: { connectorId: "vault-1", phase: "finalize", processed: 120, total: 120 } }));
    expect(screen.getByText("正在写入索引…")).toBeInTheDocument();

    releaseSync!();
    expect(await screen.findByText(/已接入「全新知识库」/)).toBeInTheDocument();
    await waitFor(() => expect(unlisten).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.queryByText(/正在同步 Obsidian Vault…|正在扫描 Vault 文件…|正在索引：|正在写入索引…/),
      ).not.toBeInTheDocument(),
    );
  });

  it("never subscribes to connector events in browser preview mode", async () => {
    render(<ConnectorsPanel onClose={vi.fn()} />);
    expect(await screen.findByText("尚未添加本地笔记库。")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("本地笔记库路径"), {
      target: { value: "D:\\全新知识库" },
    });
    fireEvent.click(screen.getByRole("button", { name: /连接并同步笔记/ }));

    expect(await screen.findByText(/已接入「全新知识库」/)).toBeInTheDocument();
    expect(listen).not.toHaveBeenCalled();
  });

  it("shows the static parsing hint during official export import without subscribing", async () => {
    vi.mocked(isTauri).mockReturnValue(true);
    let releaseImport: (() => void) | undefined;
    vi.mocked(api.importOfficialAiExport).mockImplementation(
      () =>
        new Promise((resolve) => {
          releaseImport = () =>
            resolve({
              provider: "chatgpt",
              parserVersion: "chatgpt-export-v1",
              filePath: "C:\\Downloads\\conversations.json",
              importedConversations: 3,
              importedMessages: 28,
              skippedConversations: 0,
              records: [],
            });
        }),
    );

    render(<ConnectorsPanel initialTab="export" onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("官方导出文件路径"), {
      target: { value: "C:\\Downloads\\conversations.json" },
    });
    fireEvent.click(screen.getByRole("button", { name: /开始完整导入/ }));

    expect(
      await screen.findByText("正在解析官方导出文件，大文件可能需要数分钟，期间窗口保持可操作…"),
    ).toBeInTheDocument();

    releaseImport!();
    expect(await screen.findByText(/导入完成 · CHATGPT/)).toBeInTheDocument();
    expect(listen).not.toHaveBeenCalled();
  });
});
