import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type { MemoryConflictDetail, ProjectGraphDetail, ProjectSummary } from "../types";
import { ProjectGraphPanel } from "./ProjectGraphPanel";

vi.mock("../lib/api", () => ({
  api: {
    listProjects: vi.fn(),
    createProject: vi.fn(),
    getProjectGraph: vi.fn(),
    detectProjectConflicts: vi.fn(),
    resolveMemoryConflict: vi.fn(),
    upsertProjectEntity: vi.fn(),
    linkProjectItem: vi.fn(),
    unlinkProjectItem: vi.fn(),
    deleteProject: vi.fn(),
    listMemories: vi.fn(),
    searchSourceRecords: vi.fn(),
  },
}));

const projectSummary: ProjectSummary = {
  id: "proj-1",
  name: "AURA-X5",
  aliases: ["AURA"],
  status: "active",
  description: "具身桌面智能体平台",
  goal: "打通多源记忆与项目图谱",
  createdAt: "2026-12-13T09:00:00Z",
  updatedAt: "2026-12-13T10:00:00Z",
  memoryCount: 2,
  sourceRecordCount: 1,
  eventCount: 1,
  entityCount: 1,
  openConflictCount: 1,
};

const conflict: MemoryConflictDetail = {
  id: "conf-1",
  projectId: "proj-1",
  conflictReason: "同一主题存在相反决策/约束表述",
  status: "open",
  detectedAt: "2026-12-13T10:00:00Z",
  memoryA: {
    id: "m1",
    title: "32 号引脚给舵机",
    content: "物理 32 号引脚必须专用于舵机 PWM。",
    memoryType: "decision",
    status: "active",
    reviewStatus: "confirmed",
    confidence: "high",
    updatedAt: "2026-12-13T09:30:00Z",
    sources: [],
  },
  memoryB: {
    id: "m2",
    title: "32 号引脚给风扇",
    content: "禁止物理 32 号引脚用于舵机 PWM。",
    memoryType: "decision",
    status: "active",
    reviewStatus: "user_authored",
    confidence: "medium",
    updatedAt: "2026-12-13T09:40:00Z",
    sources: [],
  },
};

const graphDetail: ProjectGraphDetail = {
  project: projectSummary,
  memories: [],
  sources: [{
    id: "src-1",
    sourceType: "conversation",
    provider: "deepseek",
    externalId: "conv-1",
    url: "https://chat.deepseek.com/a/chat/s/conv-1",
    title: "引脚冲突讨论",
    parserVersion: "deepseek-dom-v1",
    capturedAt: "2026-12-13T09:00:00Z",
    status: "partial",
    itemCount: 2,
    preview: "32 号引脚如何分配？",
    contentHash: "hash-1",
  }],
  events: [],
  entities: [{
    id: "ent-1",
    entityType: "device",
    canonicalName: "RDK X5 8GB",
    notes: "主控板",
    relationType: "runs_on",
    createdAt: "2026-12-13T09:00:00Z",
  }],
  conflicts: [conflict],
  timeline: [{
    id: "src:src-1",
    targetType: "source_record",
    targetId: "src-1",
    title: "引脚冲突讨论",
    summary: "32 号引脚如何分配？",
    timestamp: "2026-12-13T09:00:00Z",
    date: "2026-12-13",
    badge: "对话 · deepseek",
    sourceUrl: "https://chat.deepseek.com/a/chat/s/conv-1",
    locked: true,
  }],
};

describe("ProjectGraphPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.listProjects).mockResolvedValue([]);
    vi.mocked(api.getProjectGraph).mockResolvedValue(graphDetail);
    vi.mocked(api.createProject).mockResolvedValue(graphDetail);
    vi.mocked(api.detectProjectConflicts).mockResolvedValue([conflict]);
    vi.mocked(api.resolveMemoryConflict).mockResolvedValue({ ...conflict, status: "resolved_keep_a" });
    vi.mocked(api.upsertProjectEntity).mockResolvedValue(graphDetail);
    vi.mocked(api.linkProjectItem).mockResolvedValue(graphDetail);
    vi.mocked(api.unlinkProjectItem).mockResolvedValue(graphDetail);
    vi.mocked(api.deleteProject).mockResolvedValue(undefined);
    vi.mocked(api.listMemories).mockResolvedValue([]);
    vi.mocked(api.searchSourceRecords).mockResolvedValue([]);
  });

  it("shows an honest empty state when no projects exist", async () => {
    render(<ProjectGraphPanel onClose={vi.fn()} onOpenSourceUrl={vi.fn()} />);
    expect(await screen.findByText("还没有创建项目")).toBeInTheDocument();
  });

  it("renders multi-source project timeline, opens original source, and resolves memory conflicts", async () => {
    vi.mocked(api.listProjects).mockResolvedValue([projectSummary]);
    const openUrl = vi.fn();
    render(<ProjectGraphPanel onClose={vi.fn()} onOpenSourceUrl={openUrl} />);

    expect(await screen.findByText("引脚冲突讨论")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /打开原始来源/ }));
    expect(openUrl).toHaveBeenCalledWith("https://chat.deepseek.com/a/chat/s/conv-1");

    fireEvent.click(screen.getByRole("tab", { name: /记忆与冲突/ }));
    expect(await screen.findByText("同一主题存在相反决策/约束表述")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "保留 A（归档 B）" }));

    await waitFor(() =>
      expect(api.resolveMemoryConflict).toHaveBeenCalledWith({
        conflictId: "conf-1",
        resolution: "resolved_keep_a",
      }),
    );
  });
});
