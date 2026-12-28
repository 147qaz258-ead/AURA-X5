import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type { MemoryDetail, MemorySummary, SourceRecordDetail, SourceRecordSummary } from "../types";
import { MemoryLibraryPanel } from "./MemoryLibraryPanel";

vi.mock("../lib/api", () => ({
  api: {
    listMemories: vi.fn(),
    memoryCounts: vi.fn(),
    getMemory: vi.fn(),
    createMemory: vi.fn(),
    updateMemory: vi.fn(),
    deleteMemory: vi.fn(),
    linkMemorySource: vi.fn(),
    unlinkMemorySource: vi.fn(),
    reviewMemoryCandidate: vi.fn(),
    searchSourceRecords: vi.fn(),
    getSourceRecord: vi.fn(),
    deleteSourceRecord: vi.fn(),
  },
}));

const summary: MemorySummary = {
  id: "memory-1", title: "PhysicalLink 自动设备发现", memoryType: "decision",
  status: "active", reviewStatus: "user_authored", confidence: "high", projectName: "PhysicalLink",
  extractionMethod: "manual", revision: 1,
  createdAt: "2026-12-13T08:00:00Z", updatedAt: "2026-12-13T08:00:00Z",
  sourceCount: 0, preview: "自动枚举串口和 USB 设备。",
};

const detail: MemoryDetail = {
  memory: { ...summary, content: "优先自动枚举系统端口，并向 Agent 提供可核验的候选信息。" },
  sources: [],
  revisions: [{
    revision: 1, title: summary.title,
    content: "优先自动枚举系统端口，并向 Agent 提供可核验的候选信息。",
    memoryType: "decision", status: "active", reviewStatus: "user_authored", confidence: "high",
    projectName: "PhysicalLink", changedAt: summary.createdAt, changeReason: "创建记忆",
  }],
  possibleDuplicates: [],
};

const sourceRecord: SourceRecordSummary = {
  id: "source-1", sourceType: "conversation", provider: "chatgpt",
  externalId: "conversation-1", url: "https://chatgpt.com/c/conversation-1",
  title: "PhysicalLink 串口发现讨论", parserVersion: "chatgpt-export-v1",
  capturedAt: "2026-12-13T08:00:00Z", status: "complete", itemCount: 2,
  preview: "如何自动发现串口？", contentHash: "source-hash",
};

const sourceDetail: SourceRecordDetail = {
  record: sourceRecord,
  items: [
    { id: "item-1", externalId: "m1", itemType: "message", role: "user", ordinal: 0, content: "如何自动发现串口？", capturedAt: sourceRecord.capturedAt },
    { id: "item-2", externalId: "m2", itemType: "message", role: "assistant", ordinal: 1, content: "枚举系统串口，再做安全探测。", capturedAt: sourceRecord.capturedAt },
  ],
  evidence: [],
};

describe("MemoryLibraryPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.listMemories).mockResolvedValue([]);
    vi.mocked(api.memoryCounts).mockResolvedValue({ pendingReview: 0, active: 0, archived: 0, rejected: 0 });
    vi.mocked(api.getMemory).mockResolvedValue(detail);
    vi.mocked(api.createMemory).mockResolvedValue(detail);
    vi.mocked(api.updateMemory).mockResolvedValue(detail);
    vi.mocked(api.reviewMemoryCandidate).mockResolvedValue({
      ...detail,
      memory: { ...detail.memory, status: "active", reviewStatus: "confirmed", revision: 2 },
    });
    vi.mocked(api.deleteMemory).mockResolvedValue(undefined);
    vi.mocked(api.linkMemorySource).mockResolvedValue({
      ...detail,
      sources: [{
        id: "memory-source-1", sourceRecordId: sourceRecord.id, sourceItemId: "item-2",
        provider: "chatgpt", title: sourceRecord.title, url: sourceRecord.url,
        status: "complete", contentHash: sourceRecord.contentHash,
        locator: "item:source-1:item-2", snippet: "枚举系统串口，再做安全探测。",
        createdAt: sourceRecord.capturedAt,
      }],
    });
    vi.mocked(api.unlinkMemorySource).mockResolvedValue(detail);
    vi.mocked(api.searchSourceRecords).mockResolvedValue([sourceRecord]);
    vi.mocked(api.getSourceRecord).mockResolvedValue(sourceDetail);
    vi.mocked(api.deleteSourceRecord).mockResolvedValue(undefined);
  });

  it("shows an honest empty state rather than fabricated memories", async () => {
    render(<MemoryLibraryPanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    expect(await screen.findByText("记忆库还是空的")).toBeInTheDocument();
    expect(api.listMemories).toHaveBeenCalledWith("", undefined, "active");
  });

  it("creates a structured memory from the editor", async () => {
    vi.mocked(api.listMemories).mockResolvedValueOnce([]).mockResolvedValue([summary]);
    render(<MemoryLibraryPanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    fireEvent.click((await screen.findAllByRole("button", { name: "新建记忆" }))[0]);
    fireEvent.change(screen.getByLabelText("记忆标题"), { target: { value: "PhysicalLink 自动设备发现" } });
    fireEvent.change(screen.getByLabelText("记忆内容"), { target: { value: "自动枚举串口，并向 Agent 提供可核验的信息。" } });
    fireEvent.click(screen.getByRole("button", { name: "保存记忆" }));
    await waitFor(() => expect(api.createMemory).toHaveBeenCalledWith({
      title: "PhysicalLink 自动设备发现",
      content: "自动枚举串口，并向 Agent 提供可核验的信息。",
      memoryType: "manual", confidence: "medium", projectName: undefined,
      sourceRecordId: undefined, sourceItemId: undefined,
    }));
  });

  it("links a selected message as source evidence without deleting the original archive", async () => {
    vi.mocked(api.listMemories).mockResolvedValue([summary]);
    render(<MemoryLibraryPanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    expect(await screen.findByText("优先自动枚举系统端口，并向 Agent 提供可核验的候选信息。")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "关联来源" }));
    fireEvent.click(await screen.findByRole("button", { name: /PhysicalLink 串口发现讨论/ }));
    fireEvent.click(await screen.findByRole("button", { name: /AI · 2/ }));
    fireEvent.click(screen.getByRole("button", { name: "确认关联" }));
    await waitFor(() => expect(api.linkMemorySource).toHaveBeenCalledWith("memory-1", "source-1", "item-2"));
    expect(api.deleteSourceRecord).not.toHaveBeenCalled();
  });

  it("marks a preserved source snapshot when its local archive was deleted", async () => {
    vi.mocked(api.listMemories).mockResolvedValue([summary]);
    vi.mocked(api.getMemory).mockResolvedValue({
      ...detail,
      sources: [{
        id: "orphaned-source", sourceRecordId: null, sourceItemId: null,
        provider: "chatgpt", title: "原始对话", url: sourceRecord.url,
        status: "complete", contentHash: "snapshot-hash", locator: "record:source-1",
        snippet: "来源快照仍然保留。", createdAt: sourceRecord.capturedAt,
      }],
    });
    render(<MemoryLibraryPanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    expect(await screen.findByText("本地归档已删除 · 快照保留")).toBeInTheDocument();
    expect(screen.getByText("来源快照仍然保留。")).toBeInTheDocument();
  });

  it("reviews a pending_review candidate with confirm and duplicate merge controls", async () => {
    const pendingSummary: MemorySummary = {
      ...summary,
      id: "candidate-1",
      title: "待审核：串口自动枚举原则",
      status: "pending_review",
      reviewStatus: "pending_review",
      extractionMethod: "deterministic_rules",
      extractionModel: "aura-memory-rules",
      promptVersion: "m2-rules-v1",
      sourceCount: 1,
    };
    const pendingDetail: MemoryDetail = {
      ...detail,
      memory: { ...pendingSummary, content: "优先自动枚举系统串口，不写死型号清单。" },
      possibleDuplicates: [{
        memoryId: "memory-1",
        title: "PhysicalLink 自动设备发现",
        status: "active",
        reviewStatus: "user_authored",
        projectName: "PhysicalLink",
        reason: "标题与正文高度重合（相似度 85%）",
        similarityPercent: 85,
      }],
    };
    vi.mocked(api.memoryCounts).mockResolvedValue({ pendingReview: 1, active: 1, archived: 0, rejected: 0 });
    vi.mocked(api.listMemories).mockResolvedValue([pendingSummary]);
    vi.mocked(api.getMemory).mockResolvedValue(pendingDetail);

    render(<MemoryLibraryPanel initialStatus="pending_review" onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    expect(await screen.findByText("待审核记忆候选")).toBeInTheDocument();
    expect(screen.getByText(/aura-memory-rules · m2-rules-v1/)).toBeInTheDocument();
    expect(screen.getByText("疑似重复记忆")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "确认入库" }));
    await waitFor(() => expect(api.reviewMemoryCandidate).toHaveBeenCalledWith({
      id: "candidate-1",
      expectedRevision: 1,
      action: "confirm",
      reviewNote: "审核确认入库",
    }));
  });

  it("never overwrites an existing memory when clicking New Memory while listMemories resolves asynchronously", async () => {
    let resolveList!: (items: MemorySummary[]) => void;
    vi.mocked(api.listMemories).mockImplementationOnce(
      () => new Promise<MemorySummary[]>((resolve) => { resolveList = resolve; }),
    );
    render(<MemoryLibraryPanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);

    // Click "+ 新建记忆" immediately before the initial debounced list load completes
    fireEvent.click(screen.getAllByRole("button", { name: "新建记忆" })[0]);
    fireEvent.change(screen.getByLabelText("记忆标题"), { target: { value: "新记录-买咖啡" } });
    fireEvent.change(screen.getByLabelText("记忆内容"), { target: { value: "下午四点买一杯美式咖啡" } });

    // Simulate the initial async list load returning an existing record while user is creating
    await waitFor(() => expect(api.listMemories).toHaveBeenCalled());
    resolveList([summary]);
    await new Promise((r) => setTimeout(r, 40));

    fireEvent.click(screen.getByRole("button", { name: "保存记忆" }));
    await waitFor(() => expect(api.createMemory).toHaveBeenCalledWith(expect.objectContaining({
      title: "新记录-买咖啡",
      content: "下午四点买一杯美式咖啡",
    })));
    expect(api.updateMemory).not.toHaveBeenCalled();
  });
});
