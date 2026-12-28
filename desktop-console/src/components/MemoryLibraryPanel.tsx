import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle, ArrowLeft, Brain, Check, Cpu, ExternalLink, FileText, GitMerge,
  History, Link2, LoaderCircle, Pencil, Plus, RefreshCw, Search, ShieldAlert, Trash2, X,
} from "lucide-react";
import { useAuraDevice } from "../context/AuraDeviceContext";
import { api } from "../lib/api";
import { fetchBoardMemories, syncMemoriesToBoard } from "../lib/auraConsole";
import type {
  MemoryConfidence, MemoryCounts, MemoryDetail, MemoryDuplicateMatch,
  MemoryReviewStatus, MemoryStatus, MemorySummary, MemoryType,
  SourceRecordDetail, SourceRecordSummary,
} from "../types";
import { ModalFrame } from "./ModalFrame";
import "./memoryLibrary.css";

type StatusFilter = MemoryStatus | "rejected" | "all";

type Draft = {
  title: string;
  content: string;
  memoryType: MemoryType;
  status: MemoryStatus;
  confidence: MemoryConfidence;
  projectName: string;
};

type SelectedSource = {
  record: SourceRecordSummary;
  itemId?: string;
  snippet: string;
};

const TYPE_OPTIONS: Array<{ value: MemoryType; label: string }> = [
  { value: "fact", label: "个人事实" },
  { value: "project", label: "项目" },
  { value: "conversation", label: "对话结论" },
  { value: "decision", label: "决策" },
  { value: "task", label: "任务" },
  { value: "schedule", label: "日程" },
  { value: "activity", label: "活动记录" },
  { value: "device_observation", label: "设备观察" },
  { value: "manual", label: "其他" },
];

const blankDraft = (): Draft => ({
  title: "",
  content: "",
  memoryType: "manual",
  status: "active",
  confidence: "medium",
  projectName: "",
});

const typeLabel = (value: MemoryType) =>
  TYPE_OPTIONS.find((item) => item.value === value)?.label ?? "其他";

const reviewStatusLabel = (value?: MemoryReviewStatus) => {
  switch (value) {
    case "pending_review":
      return "待审核";
    case "confirmed":
      return "已确认";
    case "rejected":
      return "已拒绝";
    default:
      return "人工创建";
  }
};

const lifecycleStatusLabel = (status: MemoryStatus, reviewStatus?: MemoryReviewStatus) => {
  if (reviewStatus === "rejected") return "已拒绝";
  if (status === "pending_review") return "待审核候选";
  return status === "active" ? "有效" : "已归档";
};

const formatTime = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
};

type EditorMode = "create" | "edit" | "review_edit" | null;

export function MemoryLibraryPanel({
  onClose,
  onOpenSourceUrl,
  initialStatus = "active",
  initialSelectedId = null,
  embedded = false,
}: {
  onClose: () => void;
  onOpenSourceUrl: (url: string) => void;
  initialStatus?: StatusFilter;
  initialSelectedId?: string | null;
  embedded?: boolean;
}) {
  const device = useAuraDevice();
  const [sourceScope, setSourceScope] = useState<"local" | "board">("local");
  const [boardMemories, setBoardMemories] = useState<
    Array<{ id: string; source_type: string; title: string; summary: string; anchored_memory: string; category: string; created_at: string }>
  >([]);
  const [boardLoading, setBoardLoading] = useState(false);
  const [syncingToBoard, setSyncingToBoard] = useState(false);
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<MemoryType | "all">("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(initialStatus);
  const [counts, setCounts] = useState<MemoryCounts>({ pendingReview: 0, active: 0, archived: 0, rejected: 0 });
  const [records, setRecords] = useState<MemorySummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedId);
  const [detail, setDetail] = useState<MemoryDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editorMode, setEditorMode] = useState<EditorMode>(null);
  const editorModeRef = useRef<EditorMode>(null);
  editorModeRef.current = editorMode;
  const editing = editorMode !== null;
  const reviewEditMode = editorMode === "review_edit";
  const [draft, setDraft] = useState<Draft>(blankDraft);
  const [selectedSource, setSelectedSource] = useState<SelectedSource | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [sourceQuery, setSourceQuery] = useState("");
  const [sourceRecords, setSourceRecords] = useState<SourceRecordSummary[]>([]);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [sourceDetail, setSourceDetail] = useState<SourceRecordDetail | null>(null);
  const [sourceItemId, setSourceItemId] = useState<string | undefined>();
  const [mergeTarget, setMergeTarget] = useState<MemoryDuplicateMatch | null>(null);
  const [mergeContentDraft, setMergeContentDraft] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const refreshCounts = useCallback(async () => {
    try {
      if (typeof api.memoryCounts === "function") {
        setCounts(await api.memoryCounts());
      }
    } catch {
      // Counts are informational; list query surfaces real errors.
    }
  }, []);

  const loadRecords = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await api.listMemories(
        query,
        typeFilter === "all" ? undefined : typeFilter,
        statusFilter,
      );
      setRecords(result);
      setSelectedId((current) => {
        // Creating a brand-new memory must never be hijacked by an async list reload.
        if (editorModeRef.current === "create") return null;
        if (current && result.some((record) => record.id === current)) return current;
        return result[0]?.id ?? null;
      });
      void refreshCounts();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取记忆库失败。");
    } finally {
      setLoading(false);
    }
  }, [query, typeFilter, statusFilter, refreshCounts]);

  const loadBoardMemories = useCallback(async () => {
    if (device.connectionState !== "online") {
      setBoardMemories([]);
      return;
    }
    setBoardLoading(true);
    try {
      const items = await fetchBoardMemories(query, 30, device.hubUrl);
      setBoardMemories(items);
    } finally {
      setBoardLoading(false);
    }
  }, [device.connectionState, device.hubUrl, query]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadRecords();
      void loadBoardMemories();
    }, 160);
    return () => window.clearTimeout(timer);
  }, [loadRecords, loadBoardMemories]);

  const handleSyncLocalToBoard = async () => {
    if (device.connectionState !== "online") return;
    setSyncingToBoard(true);
    setError("");
    try {
      const activeLocal = await api.listMemories("", undefined, "active");
      const details = await Promise.all(activeLocal.slice(0, 30).map((m) => api.getMemory(m.id).catch(() => null)));
      const payload = details
        .filter((d): d is MemoryDetail => Boolean(d))
        .map((d) => ({
          id: d.memory.id,
          title: d.memory.title,
          content: d.memory.content,
          category: d.memory.memoryType,
          project: d.memory.projectName || "",
        }));
      const res = await syncMemoriesToBoard(payload, device.hubUrl);
      if (res.ok) {
        setNotice(`已与 AURA-X5 同步：新增同步 ${res.added ?? 0} 条本机记忆。`);
        await loadBoardMemories();
      } else {
        setError(res.error || "同步到 AURA-X5 失败。");
      }
    } finally {
      setSyncingToBoard(false);
    }
  };

  const handleImportBoardMemory = async (item: (typeof boardMemories)[number]) => {
    setSaving(true);
    setError("");
    try {
      const created = await api.createMemory({
        title: (item.title || item.anchored_memory || "AURA-X5 记忆").slice(0, 120),
        content: item.anchored_memory || item.summary || item.title,
        memoryType: "device_observation",
        confidence: "high",
        projectName: "AURA-X5 硬件同步",
      });
      setSourceScope("local");
      setSelectedId(created.memory.id);
      setDetail(created);
      setNotice("已将这条硬件记忆纳入本机正式记忆库。");
      await loadRecords();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "纳入本机记忆失败。");
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setMergeTarget(null);
      return;
    }
    let current = true;
    setDetailLoading(true);
    setMergeTarget(null);
    setError("");
    void api.getMemory(selectedId).then((value) => {
      if (current) setDetail(value);
    }).catch((cause) => {
      if (current) setError(cause instanceof Error ? cause.message : "读取记忆详情失败。");
    }).finally(() => {
      if (current) setDetailLoading(false);
    });
    return () => { current = false; };
  }, [selectedId]);

  useEffect(() => {
    if (!pickerOpen) return;
    let current = true;
    setSourceLoading(true);
    void api.searchSourceRecords(sourceQuery).then((items) => {
      if (current) setSourceRecords(items);
    }).catch((cause) => {
      if (current) setError(cause instanceof Error ? cause.message : "读取对话来源失败。");
    }).finally(() => {
      if (current) setSourceLoading(false);
    });
    return () => { current = false; };
  }, [pickerOpen, sourceQuery]);

  useEffect(() => {
    if (initialSelectedId) {
      setEditorMode(null);
      setSelectedId(initialSelectedId);
    }
  }, [initialSelectedId]);

  const beginCreate = () => {
    editorModeRef.current = "create";
    setEditorMode("create");
    setSelectedId(null);
    setDetail(null);
    setDraft(blankDraft());
    setSelectedSource(null);
    setNotice("");
    setError("");
  };

  const beginEdit = (asReviewConfirm = false) => {
    if (!detail) return;
    const memory = detail.memory;
    const nextMode: EditorMode = asReviewConfirm ? "review_edit" : "edit";
    editorModeRef.current = nextMode;
    setEditorMode(nextMode);
    setDraft({
      title: memory.title,
      content: memory.content,
      memoryType: memory.memoryType,
      status: memory.status,
      confidence: memory.confidence,
      projectName: memory.projectName ?? "",
    });
    setSelectedSource(null);
    setError("");
  };

  const exitEditor = () => {
    editorModeRef.current = null;
    setEditorMode(null);
    setSelectedSource(null);
  };

  const saveMemory = async () => {
    if (!draft.title.trim() || !draft.content.trim()) {
      setError("标题和记忆内容都不能为空。");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const mode = editorModeRef.current;
      if (mode === "review_edit" && detail?.memory.id) {
        const confirmed = await api.reviewMemoryCandidate({
          id: detail.memory.id,
          expectedRevision: detail.memory.revision,
          action: "edit_and_confirm",
          title: draft.title.trim(),
          content: draft.content.trim(),
          memoryType: draft.memoryType,
          confidence: draft.confidence,
          projectName: draft.projectName.trim(),
          reviewNote: "在审核队列编辑后确认",
        });
        setDetail(confirmed);
        setSelectedId(confirmed.memory.id);
        setNotice("候选记忆已编辑并确认入库，原始提取版本已保留。");
      } else if (mode === "edit" && detail?.memory.id) {
        let updated = await api.updateMemory({
          id: detail.memory.id,
          expectedRevision: detail.memory.revision,
          title: draft.title.trim(),
          content: draft.content.trim(),
          memoryType: draft.memoryType,
          status: draft.status,
          confidence: draft.confidence,
          projectName: draft.projectName.trim() || undefined,
          changeReason: "在记忆库中编辑",
        });
        if (selectedSource) {
          updated = await api.linkMemorySource(
            updated.memory.id,
            selectedSource.record.id,
            selectedSource.itemId,
          );
        }
        setDetail(updated);
        setSelectedId(updated.memory.id);
        setNotice("记忆已保存，历史版本已保留。");
      } else {
        const created = await api.createMemory({
          title: draft.title.trim(),
          content: draft.content.trim(),
          memoryType: draft.memoryType,
          confidence: draft.confidence,
          projectName: draft.projectName.trim() || undefined,
          sourceRecordId: selectedSource?.record.id,
          sourceItemId: selectedSource?.itemId,
        });
        editorModeRef.current = null;
        setEditorMode(null);
        setSelectedId(created.memory.id);
        setDetail(created);
        setNotice("已新增一条记忆到个人记忆库。");
        setSelectedSource(null);
        if (device.connectionState === "online") {
          void syncMemoriesToBoard(
            [
              {
                id: created.memory.id,
                title: created.memory.title,
                content: created.memory.content,
                category: created.memory.memoryType,
                project: created.memory.projectName || "",
              },
            ],
            device.hubUrl,
          ).then(() => void loadBoardMemories());
        }
        await loadRecords();
        return;
      }
      exitEditor();
      await loadRecords();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存记忆失败。");
    } finally {
      setSaving(false);
    }
  };

  const reviewCandidate = async (action: "confirm" | "reject") => {
    if (!detail) return;
    setSaving(true);
    setError("");
    try {
      const updated = await api.reviewMemoryCandidate({
        id: detail.memory.id,
        expectedRevision: detail.memory.revision,
        action,
        reviewNote: action === "confirm" ? "审核确认入库" : "审核拒绝",
      });
      setDetail(updated);
      setNotice(
        action === "confirm"
          ? "候选已确认入库，现已作为有效记忆生效。"
          : "候选已拒绝并归档，不会作为有效记忆提供给智能体。",
      );
      await loadRecords();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "审核操作失败。");
    } finally {
      setSaving(false);
    }
  };

  const submitMerge = async () => {
    if (!detail || !mergeTarget) return;
    setSaving(true);
    setError("");
    try {
      const merged = await api.reviewMemoryCandidate({
        id: detail.memory.id,
        expectedRevision: detail.memory.revision,
        action: "merge_into",
        targetMemoryId: mergeTarget.memoryId,
        mergedContent: mergeContentDraft.trim() || undefined,
        reviewNote: `合并至已有记忆：${mergeTarget.title}`,
      });
      setMergeTarget(null);
      setMergeContentDraft("");
      setDetail(merged);
      setSelectedId(merged.memory.id);
      setNotice(`已合并至「${merged.memory.title}」，原有历史版本与来源快照均已保留。`);
      await loadRecords();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "合并记忆候选失败。");
    } finally {
      setSaving(false);
    }
  };

  const chooseSource = async (record: SourceRecordSummary) => {
    setSourceDetail(null);
    setSourceItemId(undefined);
    setSourceLoading(true);
    try {
      setSourceDetail(await api.getSourceRecord(record.id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取对话消息失败。");
    } finally {
      setSourceLoading(false);
    }
  };

  const confirmSource = async () => {
    if (!sourceDetail) return;
    const record = sourceDetail.record;
    const item = sourceDetail.items.find((candidate) => candidate.id === sourceItemId);
    const selection: SelectedSource = {
      record,
      itemId: sourceItemId,
      snippet: item?.content ?? sourceDetail.items[0]?.content ?? record.preview,
    };
    if (detail && selectedId && !editing) {
      setSaving(true);
      setError("");
      try {
        const updated = await api.linkMemorySource(detail.memory.id, record.id, sourceItemId);
        setDetail(updated);
        setNotice("来源已关联到这条记忆。");
        setPickerOpen(false);
        setSourceDetail(null);
        await loadRecords();
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "关联来源失败。");
      } finally {
        setSaving(false);
      }
    } else {
      setSelectedSource(selection);
      setPickerOpen(false);
      setSourceDetail(null);
    }
  };

  const unlinkSource = async (sourceId: string) => {
    if (!detail || !window.confirm("只移除这条来源关联，不会删除原始对话。是否继续？")) return;
    setSaving(true);
    try {
      setDetail(await api.unlinkMemorySource(detail.memory.id, sourceId));
      setNotice("来源关联已移除，原始对话未受影响。");
      await loadRecords();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "移除来源失败。");
    } finally {
      setSaving(false);
    }
  };

  const deleteMemory = async () => {
    if (!detail || !window.confirm("确定永久删除这条记忆及其版本记录吗？原始对话归档不会被删除。")) return;
    setSaving(true);
    try {
      await api.deleteMemory(detail.memory.id);
      setDetail(null);
      setSelectedId(null);
      setNotice("记忆已删除，原始对话归档保留。");
      await loadRecords();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除记忆失败。");
    } finally {
      setSaving(false);
    }
  };

  const isPendingCandidate = detail?.memory.reviewStatus === "pending_review";
  const duplicates = detail?.possibleDuplicates ?? [];

  const inner = (
    <>
      <header className="memory-library-header">
        <div className="memory-library-heading">
          {!embedded && <span className="memory-library-mark"><Brain size={22} /></span>}
          <div>
            <h2>个人记忆库</h2>
            <p>沉淀长期事实、项目决策与偏好，所有记录支持溯源与版本回看</p>
          </div>
        </div>
        <div className="memory-library-header-actions">
          {device.connectionState === "online" && (
            <>
              <button
                type="button"
                className={"memory-queue-pill" + (sourceScope === "board" ? " active" : "")}
                onClick={() => {
                  exitEditor();
                  setSourceScope((s) => (s === "board" ? "local" : "board"));
                }}
              >
                <Cpu size={14} />
                AURA-X5 硬件记忆
                <span className="memory-queue-badge">{boardMemories.length}</span>
              </button>
              <button
                type="button"
                className="memory-secondary-button"
                disabled={syncingToBoard}
                onClick={() => void handleSyncLocalToBoard()}
                title="将本机有效记忆同步到已连接的 AURA-X5 统一记忆库"
              >
                <RefreshCw size={13} className={syncingToBoard ? "spin" : undefined} />
                {syncingToBoard ? "同步中…" : "同步至硬件"}
              </button>
            </>
          )}
          <button
            type="button"
            className={"memory-queue-pill" + (sourceScope === "local" && statusFilter === "pending_review" ? " active" : "")}
            onClick={() => { exitEditor(); setSourceScope("local"); setStatusFilter(statusFilter === "pending_review" ? "active" : "pending_review"); }}
          >
            <ShieldAlert size={14} />
            待审核队列
            <span className="memory-queue-badge">{counts.pendingReview}</span>
          </button>
          <button type="button" className="memory-primary-button" onClick={() => { setSourceScope("local"); beginCreate(); }}><Plus size={15} />新建记忆</button>
          {!embedded && <button type="button" className="memory-icon-button" onClick={onClose} aria-label="关闭记忆库"><X size={18} /></button>}
        </div>
      </header>

      <div className="memory-library-toolbar">
        <label className="memory-search">
          <Search size={16} />
          <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索记忆、项目、来源内容…" />
        </label>
        <select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value as MemoryType | "all")} aria-label="记忆类型">
          <option value="all">全部类型</option>
          {TYPE_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
        <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as StatusFilter)} aria-label="记忆状态">
          <option value="active">有效记忆 ({counts.active})</option>
          <option value="pending_review">待审核候选 ({counts.pendingReview})</option>
          <option value="archived">已归档 ({counts.archived})</option>
          <option value="rejected">已拒绝 ({counts.rejected})</option>
          <option value="all">全部状态</option>
        </select>
      </div>

      {(error || notice) && (
        <div className={error ? "memory-feedback error" : "memory-feedback"} role="status">
          <span>{error || notice}</span>
          <button onClick={() => { setError(""); setNotice(""); }} aria-label="关闭提示"><X size={14} /></button>
        </div>
      )}

      {sourceScope === "board" ? (
        <div className="memory-board-view" style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: "16px 20px", display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
            <div>
              <strong style={{ fontSize: 14 }}>AURA-X5 硬件统一记忆库（共 {boardMemories.length} 条）</strong>
              <p style={{ margin: "4px 0 0", fontSize: 12, opacity: 0.72 }}>
                以下记忆实时读取自已连接的 AURA-X5 设备；点击「纳入本机正式记忆」可永久沉淀至本机记忆库并参与项目图谱。
              </p>
            </div>
            <button type="button" className="memory-secondary-button" onClick={() => setSourceScope("local")}>
              <ArrowLeft size={14} /> 返回本机记忆库
            </button>
          </div>
          {boardLoading ? (
            <div className="memory-empty"><LoaderCircle className="spin" size={20} />正在读取 AURA-X5 硬件记忆…</div>
          ) : boardMemories.length === 0 ? (
            <div className="memory-empty">
              <Cpu size={24} />
              <strong>暂未检索到匹配的硬件记忆</strong>
              <span>与 AURA 对话、记录偏好或点击右上角「同步至硬件」后，这里会实时展示端侧统一记忆。</span>
            </div>
          ) : (
            <div style={{ display: "grid", gap: 10 }}>
              {boardMemories.map((item) => (
                <article
                  key={item.id}
                  style={{
                    padding: "13px 15px",
                    borderRadius: 11,
                    border: "1px solid var(--divider)",
                    background: "var(--canvas)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 6,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span className="memory-type-tag">来自 AURA-X5</span>
                      <strong style={{ fontSize: 13.5 }}>{item.title || "硬件沉淀记忆"}</strong>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <small style={{ opacity: 0.65, fontSize: 11 }}>{formatTime(item.created_at)}</small>
                      <button
                        type="button"
                        className="memory-secondary-button"
                        disabled={saving}
                        onClick={() => void handleImportBoardMemory(item)}
                      >
                        <Plus size={13} /> 纳入本机正式记忆
                      </button>
                    </div>
                  </div>
                  <p style={{ margin: 0, fontSize: 12.5, lineHeight: 1.6, opacity: 0.9 }}>
                    {item.anchored_memory || item.summary}
                  </p>
                </article>
              ))}
            </div>
          )}
        </div>
      ) : (
      <div className="memory-library-body">
        <aside className="memory-list-pane">
          <div className="memory-list-caption">
            <span>{statusFilter === "pending_review" ? "待审核候选" : "记忆条目"}</span>
            <small>{records.length} 条</small>
          </div>
          {loading ? (
            <div className="memory-empty"><LoaderCircle className="spin" size={20} />正在读取记忆…</div>
          ) : records.length === 0 ? (
            <div className="memory-empty">
              <Brain size={24} />
              <strong>
                {query
                  ? "没有匹配的记忆"
                  : statusFilter === "pending_review"
                    ? "当前没有待审核候选"
                    : "记忆库还是空的"}
              </strong>
              <span>
                {query
                  ? "尝试其他关键词或筛选条件。"
                  : statusFilter === "pending_review"
                    ? "可在「AI 对话归档」中对已收录对话点击「提炼记忆候选」。"
                    : "可以从一条重要结论开始，逐步建立可追溯的个人知识库。"}
              </span>
              {!query && statusFilter !== "pending_review" && (
                <button className="memory-text-button" onClick={beginCreate}><Plus size={14} />创建第一条记忆</button>
              )}
            </div>
          ) : records.map((record) => (
            <button
              key={record.id}
              className={"memory-list-item" + (selectedId === record.id ? " selected" : "")}
              onClick={() => { exitEditor(); setSelectedId(record.id); }}
            >
              <div className="memory-list-item-top">
                <div className="memory-list-tags">
                  <span className="memory-type-tag">{typeLabel(record.memoryType)}</span>
                  {record.reviewStatus === "pending_review" && (
                    <span className="memory-review-tag pending_review">待审核</span>
                  )}
                  {record.reviewStatus === "rejected" && (
                    <span className="memory-review-tag rejected">已拒绝</span>
                  )}
                </div>
                <time>{formatTime(record.updatedAt)}</time>
              </div>
              <strong>{record.title}</strong>
              <p>{record.preview}</p>
              <div className="memory-list-item-bottom">
                {record.projectName && <span>{record.projectName}</span>}
                <span><Link2 size={12} />{record.sourceCount} 个来源</span>
                <span>v{record.revision}</span>
              </div>
            </button>
          ))}
        </aside>

        <section className="memory-detail-pane">
          {editing ? (
            <div className="memory-editor">
              <div className="memory-editor-heading">
                <button className="memory-back-button" onClick={exitEditor}><ArrowLeft size={15} />返回</button>
                <span>{editorMode === "review_edit" ? "编辑并审核确认候选" : editorMode === "edit" ? "编辑记忆" : "新建记忆"}</span>
              </div>
              <label>记忆标题<input autoFocus value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} placeholder="用一句话概括这条记忆" maxLength={512} /></label>
              <label>记忆内容<textarea value={draft.content} onChange={(event) => setDraft({ ...draft, content: event.target.value })} rows={9} placeholder="记录事实、结论、决策依据或项目进展…" /></label>
              <div className="memory-editor-grid">
                <label>类型<select value={draft.memoryType} onChange={(event) => setDraft({ ...draft, memoryType: event.target.value as MemoryType })}>{TYPE_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
                <label>可信度<select value={draft.confidence} onChange={(event) => setDraft({ ...draft, confidence: event.target.value as MemoryConfidence })}><option value="high">高</option><option value="medium">中</option><option value="low">低 / 待核实</option></select></label>
                <label>所属项目<input value={draft.projectName} onChange={(event) => setDraft({ ...draft, projectName: event.target.value })} placeholder="例如 AURA 项目" /></label>
                {editorMode === "edit" && (
                  <label>状态<select value={draft.status} onChange={(event) => setDraft({ ...draft, status: event.target.value as MemoryStatus })}><option value="active">有效</option><option value="archived">归档</option></select></label>
                )}
              </div>
              {!reviewEditMode && (
                <div className="memory-source-selection">
                  <div><strong>来源证据</strong><small>将结论关联到原始对话，方便日后核对。</small></div>
                  <button className="memory-secondary-button" onClick={() => { setPickerOpen(true); setSourceQuery(""); setSourceDetail(null); }}><Link2 size={14} />{selectedSource ? "更换来源" : "关联 AI 对话"}</button>
                  {selectedSource && (
                    <div className="memory-selected-source">
                      <span>{selectedSource.record.provider} · {selectedSource.record.title}</span>
                      <small>{selectedSource.itemId ? "已选择具体消息" : "关联整段对话"} · {selectedSource.snippet.slice(0, 100)}</small>
                      <button onClick={() => setSelectedSource(null)} aria-label="移除待保存来源"><X size={14} /></button>
                    </div>
                  )}
                </div>
              )}
              <div className="memory-editor-actions">
                <button className="memory-secondary-button" onClick={exitEditor}>取消</button>
                <button className="memory-primary-button" disabled={saving} onClick={() => void saveMemory()}>
                  {saving ? <LoaderCircle className="spin" size={15} /> : <Check size={15} />}
                  {saving ? "保存中…" : reviewEditMode ? "保存并确认入库" : "保存记忆"}
                </button>
              </div>
            </div>
          ) : detailLoading ? (
            <div className="memory-empty"><LoaderCircle className="spin" size={20} />正在读取详情…</div>
          ) : detail ? (
            <div className="memory-detail">
              <div className="memory-detail-topline">
                <span className="memory-type-tag">{typeLabel(detail.memory.memoryType)}</span>
                <span className={"memory-status-tag " + detail.memory.status}>
                  {lifecycleStatusLabel(detail.memory.status, detail.memory.reviewStatus)}
                </span>
                <span className={"memory-review-tag " + (detail.memory.reviewStatus ?? "user_authored")}>
                  审核：{reviewStatusLabel(detail.memory.reviewStatus)}
                </span>
                <span className="memory-confidence">
                  可信度：{detail.memory.confidence === "high" ? "高" : detail.memory.confidence === "medium" ? "中" : "低"}
                </span>
                <span className="memory-revision-number">版本 v{detail.memory.revision}</span>
              </div>

              {isPendingCandidate && (
                <div className="memory-review-banner" role="region" aria-label="候选审核操作">
                  <div className="memory-review-banner-text">
                    <strong><ShieldAlert size={15} />待审核记忆候选</strong>
                    <span>未经你确认前，该候选不会作为有效记忆提供给智能体（高置信度也不自动生效）。</span>
                  </div>
                  <div className="memory-review-banner-actions">
                    <button className="memory-primary-button" disabled={saving} onClick={() => void reviewCandidate("confirm")}>
                      <Check size={14} />确认入库
                    </button>
                    <button className="memory-secondary-button" disabled={saving} onClick={() => beginEdit(true)}>
                      <Pencil size={14} />编辑后确认
                    </button>
                    <button className="memory-secondary-button danger" disabled={saving} onClick={() => void reviewCandidate("reject")}>
                      <X size={14} />拒绝
                    </button>
                  </div>
                </div>
              )}

              <h3>{detail.memory.title}</h3>
              <div className="memory-detail-meta">
                {detail.memory.projectName && <span>项目：{detail.memory.projectName}</span>}
                {detail.memory.extractionMethod && detail.memory.extractionMethod !== "manual" && (
                  <span>
                    提取来源：{detail.memory.extractionModel ?? detail.memory.extractionMethod}
                    {detail.memory.promptVersion ? ` · ${detail.memory.promptVersion}` : ""}
                  </span>
                )}
                <span>更新于 {formatTime(detail.memory.updatedAt)}</span>
                <span>创建于 {formatTime(detail.memory.createdAt)}</span>
              </div>
              <article className="memory-content">{detail.memory.content}</article>

              {!isPendingCandidate && (
                <div className="memory-detail-actions">
                  <button className="memory-primary-button" onClick={() => beginEdit(false)}><Pencil size={14} />编辑</button>
                  <button className="memory-secondary-button" onClick={() => { setPickerOpen(true); setSourceQuery(""); setSourceDetail(null); }}><Link2 size={14} />关联来源</button>
                  <button className="memory-secondary-button danger" onClick={() => void deleteMemory()} disabled={saving}><Trash2 size={14} />删除记忆</button>
                </div>
              )}

              {duplicates.length > 0 && (
                <section className="memory-section memory-duplicates-section">
                  <div className="memory-section-heading">
                    <h4><AlertTriangle size={15} />疑似重复记忆</h4>
                    <span>{duplicates.length} 条相似条目 · 合并需人工确认</span>
                  </div>
                  {duplicates.map((dup) => (
                    <div className="memory-duplicate-card" key={dup.memoryId}>
                      <div>
                        <strong>{dup.title}</strong>
                        <small>
                          {dup.reason} · {dup.projectName ? `项目 ${dup.projectName} · ` : ""}
                          状态：{reviewStatusLabel(dup.reviewStatus)}
                        </small>
                      </div>
                      {isPendingCandidate && dup.status === "active" && (
                        <button
                          className="memory-secondary-button"
                          disabled={saving}
                          onClick={() => {
                            setMergeTarget(dup);
                            setMergeContentDraft("");
                          }}
                        >
                          <GitMerge size={14} />合并到此记忆
                        </button>
                      )}
                    </div>
                  ))}
                  {mergeTarget && isPendingCandidate && (
                    <div className="memory-merge-box">
                      <strong>确认合并至「{mergeTarget.title}」</strong>
                      <small>留空将保留目标原文并追加本条候选内容，同时把消息级来源证据合并至目标记忆（不静默覆盖）。</small>
                      <textarea
                        rows={4}
                        value={mergeContentDraft}
                        onChange={(event) => setMergeContentDraft(event.target.value)}
                        placeholder="可选：输入合并后的最终正文；留空则自动追加保留双方内容"
                      />
                      <div className="memory-editor-actions">
                        <button className="memory-secondary-button" onClick={() => setMergeTarget(null)}>取消</button>
                        <button className="memory-primary-button" disabled={saving} onClick={() => void submitMerge()}>
                          <GitMerge size={14} />确认合并
                        </button>
                      </div>
                    </div>
                  )}
                </section>
              )}

              <section className="memory-section">
                <div className="memory-section-heading"><h4><Link2 size={15} />来源证据</h4><span>{detail.sources.length} 个来源</span></div>
                {detail.sources.length === 0 ? (
                  <div className="memory-section-empty">暂无来源证据。建议关联原始对话，避免结论失去上下文。</div>
                ) : detail.sources.map((source) => (
                  <div className="memory-source-card" key={source.id}>
                    <div className="memory-source-card-main">
                      <div><span className="memory-provider">{source.provider}</span><span className="memory-source-status">{source.sourceRecordId ? (source.status === "complete" ? "完整归档" : "部分归档") : "本地归档已删除 · 快照保留"}</span></div>
                      <strong>{source.title}</strong>
                      <p>{source.snippet || "来源已关联，但没有可展示的消息摘录。"}</p>
                      <small>内容校验指纹：{source.contentHash.slice(0, 16)}… · {formatTime(source.createdAt)}</small>
                    </div>
                    <div className="memory-source-card-actions">
                      {source.url && <button onClick={() => onOpenSourceUrl(source.url)} title="打开原始对话"><ExternalLink size={14} /></button>}
                      <button onClick={() => void unlinkSource(source.id)} title="移除来源关联"><X size={14} /></button>
                    </div>
                  </div>
                ))}
              </section>

              <section className="memory-section">
                <div className="memory-section-heading"><h4><History size={15} />版本历史</h4><span>保留最近 30 个版本</span></div>
                {detail.revisions.length === 0 ? <div className="memory-section-empty">暂无版本记录。</div> : detail.revisions.map((revision) => (
                  <div className="memory-revision-row" key={revision.revision}>
                    <span>v{revision.revision}</span>
                    <div><strong>{revision.title}</strong><small>{revision.changeReason} · {reviewStatusLabel(revision.reviewStatus)} · {formatTime(revision.changedAt)}</small></div>
                    {revision.revision === detail.memory.revision && <span className="memory-current-revision">当前</span>}
                  </div>
                ))}
              </section>
            </div>
          ) : (
            <div className="memory-detail-empty">
              <FileText size={30} />
              <strong>选择一条记忆，查看完整内容</strong>
              <span>记忆会保留自己的版本和来源证据，不会覆盖原始对话。</span>
              <button className="memory-primary-button" onClick={beginCreate}><Plus size={15} />新建记忆</button>
            </div>
          )}
        </section>
      </div>
      )}

      <footer className="memory-library-footer">
        <span><Check size={13} />本地加密数据库 · 待审核候选与有效记忆严格隔离</span>
        <span>当前检索：本地全文与关键词检索</span>
      </footer>

      {pickerOpen && (
        <div className="memory-picker-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setPickerOpen(false); }}>
          <section className="memory-picker" role="dialog" aria-modal="true" aria-label="关联对话来源">
            <header><div><strong>选择来源对话</strong><small>从已经归档的真实对话中选择证据</small></div><button onClick={() => setPickerOpen(false)} aria-label="关闭来源选择"><X size={17} /></button></header>
            <label className="memory-search"><Search size={15} /><input value={sourceQuery} onChange={(event) => { setSourceQuery(event.target.value); setSourceDetail(null); }} placeholder="搜索标题、平台或对话内容…" /></label>
            <div className="memory-picker-body">
              <div className="memory-picker-records">
                {sourceLoading && !sourceDetail ? <div className="memory-empty"><LoaderCircle className="spin" size={18} />读取中…</div> :
                  sourceRecords.length === 0 ? <div className="memory-empty">没有找到已归档的对话。</div> :
                  sourceRecords.map((record) => (
                    <button key={record.id} className={"memory-picker-record" + (sourceDetail?.record.id === record.id ? " selected" : "")} onClick={() => void chooseSource(record)}>
                      <span>{record.provider} · {record.status === "complete" ? "完整" : "部分"}</span>
                      <strong>{record.title}</strong>
                      <small>{record.itemCount} 条消息 · {formatTime(record.capturedAt)}</small>
                    </button>
                  ))}
              </div>
              <div className="memory-picker-messages">
                {!sourceDetail ? <div className="memory-detail-empty compact"><MessageIcon /><strong>选择左侧对话</strong><span>然后选择整段对话或具体消息作为证据。</span></div> : (
                  <>
                    <div className="memory-picker-source-title">{sourceDetail.record.title}</div>
                    <button className={"memory-picker-message" + (!sourceItemId ? " selected" : "")} onClick={() => setSourceItemId(undefined)}>
                      <strong>整段对话</strong><small>将此归档作为整体来源。</small>
                    </button>
                    {sourceDetail.items.map((item) => (
                      <button key={item.id} className={"memory-picker-message" + (sourceItemId === item.id ? " selected" : "")} onClick={() => setSourceItemId(item.id)}>
                        <strong>{item.role === "user" ? "用户" : "AI"} · {item.ordinal + 1}</strong>
                        <small>{item.content.slice(0, 240)}</small>
                      </button>
                    ))}
                  </>
                )}
              </div>
            </div>
            <footer><span>{sourceDetail ? (sourceItemId ? "已选择一条消息证据" : "已选择整段对话") : "尚未选择来源"}</span><button className="memory-primary-button" disabled={!sourceDetail || sourceLoading || saving} onClick={() => void confirmSource()}><Check size={14} />确认关联</button></footer>
          </section>
        </div>
      )}
    </>
  );

  if (embedded) {
    return <div className="memory-library-embedded">{inner}</div>;
  }

  return (
    <ModalFrame onClose={onClose} className="memory-library-modal">
      {inner}
    </ModalFrame>
  );
}

function MessageIcon() {
  return <FileText size={28} />;
}
