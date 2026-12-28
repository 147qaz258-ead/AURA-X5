import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import { ChatArchivePanel } from "./ChatArchivePanel";

vi.mock("../lib/api", () => ({
  api: {
    searchSourceRecords: vi.fn(),
    getSourceRecord: vi.fn(),
    deleteSourceRecord: vi.fn(),
    extractMemoryCandidates: vi.fn(),
  },
}));

const record = {
  id: "record-1",
  sourceType: "conversation",
  provider: "chatgpt",
  externalId: "conversation-123",
  url: "https://chatgpt.com/c/conversation-123",
  title: "PhysicalLink 接口设计",
  parserVersion: "chatgpt-dom-v1",
  capturedAt: "2026-12-12T03:00:00Z",
  status: "complete" as const,
  itemCount: 2,
  preview: "请解释设备发现流程。",
  contentHash: "abcdef0123456789abcdef0123456789",
};

const detail = {
  record,
  items: [
    {
      id: "item-1",
      externalId: "message-1",
      itemType: "message",
      role: "user" as const,
      ordinal: 0,
      content: "请解释设备发现流程。",
      capturedAt: record.capturedAt,
    },
    {
      id: "item-2",
      externalId: "message-2",
      itemType: "message",
      role: "assistant" as const,
      ordinal: 1,
      content: "先发现设备，再读取能力清单。",
      capturedAt: record.capturedAt,
    },
  ],
  evidence: [
    {
      id: "evidence-1",
      itemId: "item-1",
      evidenceType: "chat_message",
      locator: "message:message-1",
      snippet: "请解释设备发现流程。",
      contentHash: "evidence-hash-1",
      createdAt: record.capturedAt,
    },
    {
      id: "evidence-2",
      itemId: "item-2",
      evidenceType: "chat_message",
      locator: "message:message-2",
      snippet: "先发现设备，再读取能力清单。",
      contentHash: "evidence-hash-2",
      createdAt: record.capturedAt,
    },
  ],
};

describe("ChatArchivePanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.searchSourceRecords).mockResolvedValue([]);
    vi.mocked(api.getSourceRecord).mockResolvedValue(detail);
    vi.mocked(api.deleteSourceRecord).mockResolvedValue(undefined);
    vi.mocked(api.extractMemoryCandidates).mockResolvedValue({
      sourceRecordId: record.id,
      sourceTitle: record.title,
      sourceProvider: record.provider,
      sourceStatus: "partial",
      extractionMethod: "deterministic_rules",
      extractionModel: "aura-memory-rules",
      promptVersion: "m2-rules-v1",
      createdCount: 2,
      skippedExistingCount: 0,
      duplicateWarningCount: 1,
      candidates: [],
    });
  });

  it("shows a truthful empty state instead of sample conversations", async () => {
    render(<ChatArchivePanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    expect(await screen.findByText("尚无真实归档")).toBeInTheDocument();
    expect(api.searchSourceRecords).toHaveBeenCalledWith("");
  });

  it("labels visible-window captures as partial rather than complete", async () => {
    const partialRecord = { ...record, provider: "gemini", status: "partial" as const };
    vi.mocked(api.searchSourceRecords).mockResolvedValue([partialRecord]);
    vi.mocked(api.getSourceRecord).mockResolvedValue({ ...detail, record: partialRecord });
    render(<ChatArchivePanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);

    expect(await screen.findByText(/部分归档/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /PhysicalLink 接口设计/ }));
    expect(await screen.findByText(/仅当前已加载内容，尚非完整会话/)).toBeInTheDocument();
  });

  it("opens a captured conversation and follows its original source URL", async () => {
    vi.mocked(api.searchSourceRecords).mockResolvedValue([record]);
    const openSource = vi.fn();
    render(<ChatArchivePanel onClose={vi.fn()} onOpenSourceUrl={openSource} />);

    fireEvent.click(await screen.findByRole("button", { name: /PhysicalLink 接口设计/ }));
    expect(await screen.findByText("先发现设备，再读取能力清单。")).toBeInTheDocument();
    expect(screen.getByText(/2 条消息级证据/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /原始页面/ }));
    expect(openSource).toHaveBeenCalledWith(record.url);
  });
  it("deletes only the local archive after explicit confirmation", async () => {
    vi.mocked(api.searchSourceRecords).mockResolvedValue([record]);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<ChatArchivePanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: /PhysicalLink 接口设计/ }));
    await screen.findByText("先发现设备，再读取能力清单。");
    fireEvent.click(screen.getByTitle("删除本地归档"));

    await waitFor(() => expect(api.deleteSourceRecord).toHaveBeenCalledWith(record.id));
    expect(confirm).toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("extracts memory candidates from an archived conversation and jumps to the review queue", async () => {
    vi.mocked(api.searchSourceRecords).mockResolvedValue([record]);
    const openQueue = vi.fn();
    render(<ChatArchivePanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} onOpenMemoryQueue={openQueue} />);

    fireEvent.click(await screen.findByRole("button", { name: /PhysicalLink 接口设计/ }));
    await screen.findByText("先发现设备，再读取能力清单。");
    fireEvent.click(screen.getByRole("button", { name: /提炼记忆候选/ }));

    expect(await screen.findByText("已生成 2 条待审核记忆候选")).toBeInTheDocument();
    expect(api.extractMemoryCandidates).toHaveBeenCalledWith(record.id);
    fireEvent.click(screen.getByRole("button", { name: "前往待审核队列" }));
    expect(openQueue).toHaveBeenCalled();
  });
});

it("switches between archived branches and shows version and attachment gaps", async () => {
  vi.mocked(api.searchSourceRecords).mockResolvedValue([record]);
  vi.mocked(api.getSourceRecord).mockResolvedValue({
    ...detail,
    items: [
      ...detail.items,
      { ...detail.items[1], id: "other", externalId: "message-3", ordinal: 2, content: "另一个方案" },
    ],
    archive: {
      edges: {
        "message-1": { active: true },
        "message-2": { parent: "message-1", active: true },
        "message-3": { parent: "message-1", active: false },
      },
      versions: { "message-3": [{ content: "旧版本", at: record.capturedAt }] },
      coverage: { body: "observed", images: "partial" },
      assets: {
        "message-3": [{ id: "a", kind: "image", name: "图1.png", mime: "image/png", reason: "链接过期" }],
      },
    },
  });
  render(<ChatArchivePanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: /PhysicalLink 接口设计/ }));
  const select = await screen.findByLabelText("切换回答分支");
  expect(screen.queryByText("另一个方案")).not.toBeInTheDocument();
  fireEvent.change(select, { target: { value: "message-3" } });
  expect(screen.getByText("另一个方案")).toBeInTheDocument();
  expect(screen.getByText(/图1.png · 链接过期/)).toBeInTheDocument();
  expect(screen.getByText(/其他版本/)).toBeInTheDocument();
  expect(screen.queryByText("先发现设备，再读取能力清单。")).not.toBeInTheDocument();
});
