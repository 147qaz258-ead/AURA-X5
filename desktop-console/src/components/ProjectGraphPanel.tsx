import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle, Brain, CalendarDays, Check, Cpu, ExternalLink, FolderKanban,
  GitBranch, Link2, LoaderCircle, MessagesSquare, Plus, RefreshCw, ShieldAlert,
  Trash2, UserRound, X,
} from "lucide-react";
import { api } from "../lib/api";
import type {
  EntityType, MemoryConflictDetail, MemoryConflictStatus, ProjectGraphDetail,
  ProjectStatus, ProjectSummary, SourceRecordSummary, MemorySummary,
} from "../types";
import { ModalFrame } from "./ModalFrame";
import "./projectGraph.css";

type ProjectTab = "timeline" | "memories" | "sources" | "entities";

const STATUS_LABELS: Record<ProjectStatus, string> = {
  active: "进行中",
  paused: "暂停",
  completed: "已完成",
  archived: "已归档",
};

const MEMORY_TYPE_LABELS: Record<string, string> = {
  fact: "个人事实",
  project: "项目",
  conversation: "对话结论",
  decision: "决策",
  task: "任务",
  schedule: "日程",
  activity: "活动记录",
  device_observation: "设备观察",
  manual: "其他",
};

const REVIEW_STATUS_LABELS: Record<string, string> = {
  pending_review: "待审核",
  confirmed: "已确认",
  rejected: "已拒绝",
  user_authored: "人工创建",
};

const ENTITY_OPTIONS: Array<{ value: EntityType; label: string }> = [
  { value: "device", label: "硬件设备" },
  { value: "person", label: "相关人物" },
  { value: "organization", label: "组织 / 机构" },
  { value: "product", label: "产品 / 模块" },
  { value: "location", label: "地点" },
];

const formatTime = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
};

export function ProjectGraphPanel({
  onClose,
  onOpenSourceUrl,
  onOpenDate,
  embedded = false,
}: {
  onClose: () => void;
  onOpenSourceUrl: (url: string) => void;
  onOpenDate?: (date: string) => void;
  embedded?: boolean;
}) {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [graph, setGraph] = useState<ProjectGraphDetail | null>(null);
  const [tab, setTab] = useState<ProjectTab>("timeline");
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newAliases, setNewAliases] = useState("");
  const [newGoal, setNewGoal] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [entityType, setEntityType] = useState<EntityType>("device");
  const [entityName, setEntityName] = useState("");
  const [entityNotes, setEntityNotes] = useState("");
  const [linkDrawer, setLinkDrawer] = useState<"memory" | "source_record" | null>(null);
  const [candidateMemories, setCandidateMemories] = useState<MemorySummary[]>([]);
  const [candidateSources, setCandidateSources] = useState<SourceRecordSummary[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const list = await api.listProjects("all");
      setProjects(list);
      setSelectedId((current) =>
        current && list.some((item) => item.id === current)
          ? current
          : list[0]?.id ?? null,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取项目列表失败。");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  const loadGraph = useCallback(async (projectId: string) => {
    setDetailLoading(true);
    setError("");
    try {
      setGraph(await api.getProjectGraph(projectId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取项目图谱失败。");
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setGraph(null);
      return;
    }
    void loadGraph(selectedId);
  }, [selectedId, loadGraph]);

  const submitCreateProject = async () => {
    if (!newName.trim()) {
      setError("项目名称不能为空。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const aliases = newAliases
        .split(/[,，\n]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const created = await api.createProject({
        name: newName.trim(),
        aliases,
        goal: newGoal.trim() || undefined,
        description: newDesc.trim() || undefined,
      });
      setCreating(false);
      setNewName("");
      setNewAliases("");
      setNewGoal("");
      setNewDesc("");
      setSelectedId(created.project.id);
      setGraph(created);
      setNotice(`项目「${created.project.name}」已创建。`);
      await loadProjects();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "创建项目失败。");
    } finally {
      setBusy(false);
    }
  };

  const scanConflicts = async () => {
    if (!graph) return;
    setBusy(true);
    setError("");
    try {
      const conflicts = await api.detectProjectConflicts(graph.project.id);
      const openCount = conflicts.filter((c) => c.status === "open").length;
      setGraph((current) => (current ? { ...current, conflicts } : current));
      setTab("memories");
      setNotice(
        openCount > 0
          ? `检测到 ${openCount} 组待处理的记忆冲突，已保留双方来源与时间戳供人工裁决。`
          : "已完成冲突扫描，当前项目未发现新的有效记忆冲突。",
      );
      await loadProjects();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "扫描记忆冲突失败。");
    } finally {
      setBusy(false);
    }
  };

  const resolveConflict = async (
    conflict: MemoryConflictDetail,
    resolution: Exclude<MemoryConflictStatus, "open">,
  ) => {
    setBusy(true);
    setError("");
    try {
      await api.resolveMemoryConflict({
        conflictId: conflict.id,
        resolution,
      });
      if (graph) {
        await loadGraph(graph.project.id);
      }
      await loadProjects();
      setNotice("冲突裁决已保存，原有来源证据与历史版本均已保留。");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存冲突处理结果失败。");
    } finally {
      setBusy(false);
    }
  };

  const addEntity = async () => {
    if (!graph || !entityName.trim()) {
      setError("实体名称不能为空。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const updated = await api.upsertProjectEntity({
        projectId: graph.project.id,
        entityType,
        canonicalName: entityName.trim(),
        notes: entityNotes.trim() || undefined,
      });
      setGraph(updated);
      setEntityName("");
      setEntityNotes("");
      setNotice("实体关系已关联并持久化。");
      await loadProjects();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "添加项目实体失败。");
    } finally {
      setBusy(false);
    }
  };

  const openLinkDrawer = async (kind: "memory" | "source_record") => {
    setLinkDrawer(kind);
    setError("");
    try {
      if (kind === "memory") {
        setCandidateMemories(await api.listMemories("", undefined, "active"));
      } else {
        setCandidateSources(await api.searchSourceRecords(""));
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取可关联列表失败。");
    }
  };

  const linkTarget = async (targetType: "memory" | "source_record", targetId: string) => {
    if (!graph) return;
    setBusy(true);
    setError("");
    try {
      const updated = await api.linkProjectItem({
        projectId: graph.project.id,
        targetType,
        targetId,
      });
      setGraph(updated);
      setLinkDrawer(null);
      setNotice("关联已锁定保存（用户修正关系不会被后续自动同步覆盖）。");
      await loadProjects();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "关联失败。");
    } finally {
      setBusy(false);
    }
  };

  const unlinkTarget = async (targetType: "memory" | "source_record" | "event" | "entity", targetId: string) => {
    if (!graph) return;
    setBusy(true);
    try {
      setGraph(await api.unlinkProjectItem(graph.project.id, targetType, targetId));
      setNotice("已解除项目关联，原始对象未被删除。");
      await loadProjects();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "解除关联失败。");
    } finally {
      setBusy(false);
    }
  };

  const deleteCurrentProject = async () => {
    if (!graph || !window.confirm(`确定删除项目「${graph.project.name}」吗？关联的对话、记忆和日程本体都会保留。`)) return;
    setBusy(true);
    try {
      await api.deleteProject(graph.project.id);
      setGraph(null);
      setSelectedId(null);
      setNotice("项目已删除，原始对话、记忆与日程未受影响。");
      await loadProjects();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除项目失败。");
    } finally {
      setBusy(false);
    }
  };

  const openConflicts = graph?.conflicts.filter((c) => c.status === "open") ?? [];

  const inner = (
    <>
      <header className="project-graph-header">
        <div className="project-graph-heading">
          {!embedded && <span className="project-graph-mark"><FolderKanban size={22} /></span>}
          <div>
            <h2>项目图谱</h2>
            <p>按项目聚合相关对话、记忆、日程、人物与设备，并检测信息冲突</p>
          </div>
        </div>
        <div className="project-graph-header-actions">
          <button type="button" className="project-primary-btn" onClick={() => setCreating(true)}>
            <Plus size={15} />新建项目
          </button>
          {!embedded && (
            <button type="button" className="project-icon-btn" onClick={onClose} aria-label="关闭项目图谱">
              <X size={18} />
            </button>
          )}
        </div>
      </header>

      {(error || notice) && (
        <div className={error ? "project-feedback error" : "project-feedback"} role="status">
          <span>{error || notice}</span>
          <button onClick={() => { setError(""); setNotice(""); }} aria-label="关闭提示"><X size={14} /></button>
        </div>
      )}

      <div className="project-graph-body">
        <aside className="project-list-pane">
          <div className="project-list-caption">
            <span>全部项目</span>
            <small>{projects.length} 个</small>
          </div>
          {loading ? (
            <div className="project-empty"><LoaderCircle className="spin" size={20} />读取项目中…</div>
          ) : projects.length === 0 ? (
            <div className="project-empty">
              <GitBranch size={24} />
              <strong>还没有创建项目</strong>
              <span>创建一个项目后，可以把分散的 AI 对话、记忆、日程和硬件设备聚合到同一条时间线上。</span>
              <button className="project-primary-btn" onClick={() => setCreating(true)}><Plus size={14} />创建第一个项目</button>
            </div>
          ) : (
            projects.map((item) => (
              <button
                key={item.id}
                className={"project-list-card" + (selectedId === item.id ? " selected" : "")}
                onClick={() => { setCreating(false); setSelectedId(item.id); }}
              >
                <div className="project-list-card-top">
                  <strong>{item.name}</strong>
                  <span className={"project-status-pill " + item.status}>{STATUS_LABELS[item.status]}</span>
                </div>
                {item.goal && <p>{item.goal}</p>}
                <div className="project-list-stats">
                  <span><Brain size={11} />{item.memoryCount}</span>
                  <span><MessagesSquare size={11} />{item.sourceRecordCount}</span>
                  <span><CalendarDays size={11} />{item.eventCount}</span>
                  <span><Cpu size={11} />{item.entityCount}</span>
                  {item.openConflictCount > 0 && (
                    <span className="conflict-count"><AlertTriangle size={11} />{item.openConflictCount} 冲突</span>
                  )}
                </div>
              </button>
            ))
          )}
        </aside>

        <section className="project-detail-pane">
          {creating ? (
            <div className="project-create-form">
              <h3>新建项目</h3>
              <label>项目名称<input autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="例如 AURA-X5" /></label>
              <label>别名（逗号分隔，仅做精确匹配）<input value={newAliases} onChange={(e) => setNewAliases(e.target.value)} placeholder="例如 AURA, 地瓜派桌宠" /></label>
              <label>项目目标<input value={newGoal} onChange={(e) => setNewGoal(e.target.value)} placeholder="一句话定义当前阶段目标" /></label>
              <label>项目简介<textarea rows={4} value={newDesc} onChange={(e) => setNewDesc(e.target.value)} placeholder="记录背景、范围与关键边界…" /></label>
              <div className="project-form-actions">
                <button className="project-secondary-btn" onClick={() => setCreating(false)}>取消</button>
                <button className="project-primary-btn" disabled={busy} onClick={() => void submitCreateProject()}>
                  <Check size={14} />创建项目
                </button>
              </div>
            </div>
          ) : detailLoading ? (
            <div className="project-empty"><LoaderCircle className="spin" size={20} />加载项目图谱…</div>
          ) : !graph ? (
            <div className="project-empty full">
              <FolderKanban size={30} />
              <strong>选择一个项目查看跨来源关系图谱</strong>
              <span>支持关联 AI 对话、记忆、日程和硬件/人物实体，并检测同项目记忆冲突。</span>
            </div>
          ) : (
            <div className="project-detail">
              <div className="project-detail-header">
                <div>
                  <div className="project-title-row">
                    <h3>{graph.project.name}</h3>
                    <span className={"project-status-pill " + graph.project.status}>{STATUS_LABELS[graph.project.status]}</span>
                  </div>
                  {graph.project.goal && <p className="project-goal">目标：{graph.project.goal}</p>}
                  {graph.project.description && <p className="project-desc">{graph.project.description}</p>}
                  {graph.project.aliases.length > 0 && (
                    <div className="project-aliases">别名：{graph.project.aliases.join(" · ")}</div>
                  )}
                </div>
                <div className="project-detail-actions">
                  <button className="project-secondary-btn" disabled={busy} onClick={() => void scanConflicts()}>
                    <RefreshCw size={14} />扫描记忆冲突
                  </button>
                  <button className="project-secondary-btn" disabled={busy} onClick={() => void openLinkDrawer("source_record")}>
                    <Link2 size={14} />关联对话
                  </button>
                  <button className="project-secondary-btn" disabled={busy} onClick={() => void openLinkDrawer("memory")}>
                    <Brain size={14} />关联记忆
                  </button>
                  <button className="project-secondary-btn danger" disabled={busy} onClick={() => void deleteCurrentProject()} title="删除项目">
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>

              <div className="project-tabs" role="tablist">
                <button role="tab" aria-selected={tab === "timeline"} className={tab === "timeline" ? "active" : ""} onClick={() => setTab("timeline")}>
                  综合时间线 ({graph.timeline.length})
                </button>
                <button role="tab" aria-selected={tab === "memories"} className={tab === "memories" ? "active" : ""} onClick={() => setTab("memories")}>
                  记忆与冲突 ({graph.memories.length}{openConflicts.length > 0 ? ` · ${openConflicts.length} 冲突` : ""})
                </button>
                <button role="tab" aria-selected={tab === "sources"} className={tab === "sources" ? "active" : ""} onClick={() => setTab("sources")}>
                  关联对话 ({graph.sources.length})
                </button>
                <button role="tab" aria-selected={tab === "entities"} className={tab === "entities" ? "active" : ""} onClick={() => setTab("entities")}>
                  日程与实体 ({graph.events.length + graph.entities.length})
                </button>
              </div>

              {tab === "timeline" && (
                <div className="project-section-list">
                  {graph.timeline.length === 0 ? (
                    <div className="project-section-empty">当前项目还没有关联记录。可点击右上角关联 AI 对话或记忆。</div>
                  ) : (
                    graph.timeline.map((entry) => (
                      <article className="project-timeline-card" key={entry.id}>
                        <div className="project-timeline-top">
                          <span className="project-badge">{entry.badge}</span>
                          {entry.locked && <span className="project-locked-tag">人工确认关联</span>}
                          <time>{formatTime(entry.timestamp)}</time>
                        </div>
                        <strong>{entry.title}</strong>
                        {entry.summary && <p>{entry.summary}</p>}
                        <div className="project-timeline-actions">
                          {entry.sourceUrl && (
                            <button onClick={() => onOpenSourceUrl(entry.sourceUrl!)}>
                              <ExternalLink size={13} />打开原始来源
                            </button>
                          )}
                          {entry.targetType === "event" && entry.date && onOpenDate && (
                            <button onClick={() => onOpenDate(entry.date!)}>
                              <CalendarDays size={13} />跳转日历 {entry.date}
                            </button>
                          )}
                        </div>
                      </article>
                    ))
                  )}
                </div>
              )}

              {tab === "memories" && (
                <div className="project-section-list">
                  {graph.conflicts.length > 0 && (
                    <div className="project-conflicts-block">
                      <h4><ShieldAlert size={15} />记忆冲突治理（{openConflicts.length} 待处理 / 共 {graph.conflicts.length} 组）</h4>
                      {graph.conflicts.map((conflict) => (
                        <div className={"project-conflict-card " + conflict.status} key={conflict.id}>
                          <div className="project-conflict-header">
                            <strong><AlertTriangle size={14} />{conflict.conflictReason}</strong>
                            <span>{conflict.status === "open" ? "待裁决" : `已处理：${conflict.status}`}</span>
                          </div>
                          <div className="project-conflict-sides">
                            <div className="conflict-side">
                              <small>记忆 A · 更新于 {formatTime(conflict.memoryA.updatedAt)}</small>
                              <strong>{conflict.memoryA.title}</strong>
                              <p>{conflict.memoryA.content}</p>
                              <div className="conflict-sources">来源：{conflict.memoryA.sources.length} 条</div>
                            </div>
                            <div className="conflict-side">
                              <small>记忆 B · 更新于 {formatTime(conflict.memoryB.updatedAt)}</small>
                              <strong>{conflict.memoryB.title}</strong>
                              <p>{conflict.memoryB.content}</p>
                              <div className="conflict-sources">来源：{conflict.memoryB.sources.length} 条</div>
                            </div>
                          </div>
                          {conflict.status === "open" && (
                            <div className="project-conflict-actions">
                              <button disabled={busy} onClick={() => void resolveConflict(conflict, "resolved_keep_both")}>保留双方</button>
                              <button disabled={busy} onClick={() => void resolveConflict(conflict, "resolved_keep_a")}>保留 A（归档 B）</button>
                              <button disabled={busy} onClick={() => void resolveConflict(conflict, "resolved_keep_b")}>保留 B（归档 A）</button>
                              <button disabled={busy} onClick={() => void resolveConflict(conflict, "dismissed")}>标记非冲突</button>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {graph.memories.length === 0 ? (
                    <div className="project-section-empty">该项目下暂无记忆。</div>
                  ) : (
                    graph.memories.map((mem) => (
                      <article className="project-item-card" key={mem.id}>
                        <div>
                          <div className="project-timeline-top">
                            <span className="project-badge">{MEMORY_TYPE_LABELS[mem.memoryType] ?? mem.memoryType}</span>
                            <span className="project-sub-pill">{REVIEW_STATUS_LABELS[mem.reviewStatus ?? "user_authored"] ?? "人工创建"}</span>
                            <time>{formatTime(mem.updatedAt)}</time>
                          </div>
                          <strong>{mem.title}</strong>
                          <p>{mem.preview}</p>
                        </div>
                        <button className="project-icon-btn" onClick={() => void unlinkTarget("memory", mem.id)} title="解除项目关联"><X size={14} /></button>
                      </article>
                    ))
                  )}
                </div>
              )}

              {tab === "sources" && (
                <div className="project-section-list">
                  {graph.sources.length === 0 ? (
                    <div className="project-section-empty">该项目尚未关联 AI 对话或网页来源。</div>
                  ) : (
                    graph.sources.map((src) => (
                      <article className="project-item-card" key={src.id}>
                        <div>
                          <div className="project-timeline-top">
                            <span className="project-badge">{src.provider.toUpperCase()}</span>
                            <span className="project-sub-pill">{src.status === "complete" ? "完整归档" : "部分归档"}</span>
                            <time>{formatTime(src.capturedAt)}</time>
                          </div>
                          <strong>{src.title}</strong>
                          <p>{src.preview}</p>
                        </div>
                        <div className="project-item-btns">
                          <button className="project-icon-btn" onClick={() => onOpenSourceUrl(src.url)} title="打开原始页面"><ExternalLink size={14} /></button>
                          <button className="project-icon-btn" onClick={() => void unlinkTarget("source_record", src.id)} title="解除关联"><X size={14} /></button>
                        </div>
                      </article>
                    ))
                  )}
                </div>
              )}

              {tab === "entities" && (
                <div className="project-section-list">
                  <div className="project-entity-form">
                    <select value={entityType} onChange={(e) => setEntityType(e.target.value as EntityType)} aria-label="实体类型">
                      {ENTITY_OPTIONS.map((opt) => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
                    </select>
                    <input value={entityName} onChange={(e) => setEntityName(e.target.value)} placeholder="实体名称（如 RDK X5 8GB / 张三）" />
                    <input value={entityNotes} onChange={(e) => setEntityNotes(e.target.value)} placeholder="备注（可选）" />
                    <button className="project-primary-btn" disabled={busy} onClick={() => void addEntity()}><Plus size={14} />添加实体</button>
                  </div>

                  <h4>关联实体（{graph.entities.length}）</h4>
                  {graph.entities.length === 0 ? (
                    <div className="project-section-empty">暂无人物、硬件设备或组织实体。</div>
                  ) : (
                    graph.entities.map((ent) => (
                      <article className="project-item-card" key={ent.id}>
                        <div>
                          <div className="project-timeline-top">
                            <span className="project-badge"><UserRound size={11} /> {ENTITY_OPTIONS.find((o) => o.value === ent.entityType)?.label ?? ent.entityType}</span>
                          </div>
                          <strong>{ent.canonicalName}</strong>
                          {ent.notes && <p>{ent.notes}</p>}
                        </div>
                        <button className="project-icon-btn" onClick={() => void unlinkTarget("entity", ent.id)} title="解除实体关联"><X size={14} /></button>
                      </article>
                    ))
                  )}

                  <h4>关联日程（{graph.events.length}）</h4>
                  {graph.events.length === 0 ? (
                    <div className="project-section-empty">暂无关联日程事件。</div>
                  ) : (
                    graph.events.map((ev) => (
                      <article className="project-item-card" key={ev.id}>
                        <div>
                          <div className="project-timeline-top">
                            <span className="project-badge">{ev.date} {ev.start}</span>
                          </div>
                          <strong>{ev.title}</strong>
                          {ev.summary && <p>{ev.summary}</p>}
                        </div>
                        {onOpenDate && (
                          <button className="project-secondary-btn" onClick={() => onOpenDate(ev.date)}>查看日程</button>
                        )}
                      </article>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      {linkDrawer && graph && (
        <div className="project-drawer-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setLinkDrawer(null); }}>
          <section className="project-drawer" role="dialog" aria-modal="true" aria-label="关联项目对象">
            <header>
              <strong>{linkDrawer === "memory" ? `关联记忆到「${graph.project.name}」` : `关联对话到「${graph.project.name}」`}</strong>
              <button onClick={() => setLinkDrawer(null)} aria-label="关闭"><X size={16} /></button>
            </header>
            <div className="project-drawer-list">
              {linkDrawer === "memory" ? (
                candidateMemories.length === 0 ? <div className="project-empty">暂无可关联的有效记忆。</div> :
                candidateMemories.map((m) => (
                  <button key={m.id} className="project-drawer-item" onClick={() => void linkTarget("memory", m.id)}>
                    <strong>{m.title}</strong>
                    <small>{MEMORY_TYPE_LABELS[m.memoryType] ?? m.memoryType} · {m.projectName ?? "未分配项目"}</small>
                  </button>
                ))
              ) : (
                candidateSources.length === 0 ? <div className="project-empty">暂无已归档的对话。</div> :
                candidateSources.map((s) => (
                  <button key={s.id} className="project-drawer-item" onClick={() => void linkTarget("source_record", s.id)}>
                    <strong>{s.title}</strong>
                    <small>{s.provider} · {s.itemCount} 条消息</small>
                  </button>
                ))
              )}
            </div>
          </section>
        </div>
      )}
    </>
  );

  if (embedded) {
    return <div className="project-graph-embedded">{inner}</div>;
  }

  return (
    <ModalFrame onClose={onClose} className="project-graph-modal">
      {inner}
    </ModalFrame>
  );
}
