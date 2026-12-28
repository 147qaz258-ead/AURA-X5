import { useCallback, useEffect, useState } from "react";
import {
  Check, Database, ExternalLink, FileUp, FolderOpen, Link2, LoaderCircle,
  Pause, Play, Plus, RefreshCw, Search, Trash2, X,
} from "lucide-react";
import { listen } from "@tauri-apps/api/event";
import { api, isTauri } from "../lib/api";
import { humanizeError } from "../lib/errorTranslator";
import type {
  ConnectorRecord, ObsidianNoteDetail, ObsidianNoteSummary,
  OfficialExportImportReport,
} from "../types";
import { ModalFrame } from "./ModalFrame";
import "./connectorsPanel.css";

type ConnectorTab = "obsidian" | "export";

/** Rust 侧 connector_sync_progress 事件的 payload（字段名与后端契约锁定，勿改）。 */
export interface ConnectorSyncProgress {
  connectorId: string;
  phase: "scan" | "index" | "finalize";
  processed: number;
  total: number | null;
}

const OFFICIAL_IMPORT_BUSY_HINT =
  "正在解析官方导出文件，大文件可能需要数分钟，期间窗口保持可操作…";

const formatSyncProgress = (progress: ConnectorSyncProgress) => {
  if (progress.phase === "scan") return "正在扫描 Vault 文件…";
  if (progress.phase === "finalize") return "正在写入索引…";
  return progress.total == null
    ? `正在索引：已处理 ${progress.processed} 篇`
    : `正在索引：已处理 ${progress.processed} 篇（共 ${progress.total} 篇）`;
};

const CONNECTOR_STATUS_LABEL: Record<string, string> = {
  running: "正常运行",
  paused: "已暂停",
  unavailable: "连接不可用",
  partial_failed: "部分失败",
  disconnected: "未连接",
  initializing: "初始化中",
  revoked: "已撤销",
};

const formatTime = (value?: string | null) => {
  if (!value) return "尚未同步";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
};

export function ConnectorsPanel({
  onClose,
  onOpenChatArchive,
  initialTab = "obsidian",
  embedded = false,
}: {
  onClose: () => void;
  onOpenChatArchive?: () => void;
  initialTab?: ConnectorTab;
  embedded?: boolean;
}) {
  const [tab, setTab] = useState<ConnectorTab>(initialTab);
  const [connectors, setConnectors] = useState<ConnectorRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [busyFlow, setBusyFlow] = useState<"" | "vault" | "official">("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [syncProgressText, setSyncProgressText] = useState("");

  // Obsidian state
  const [vaultPath, setVaultPath] = useState("");
  const [vaultName, setVaultName] = useState("");
  const [activeConnectorId, setActiveConnectorId] = useState<string | null>(null);
  const [noteQuery, setNoteQuery] = useState("");
  const [notes, setNotes] = useState<ObsidianNoteSummary[]>([]);
  const [selectedNote, setSelectedNote] = useState<ObsidianNoteDetail | null>(null);
  const [appendHeading, setAppendHeading] = useState("");
  const [appendBody, setAppendBody] = useState("");

  // Official AI Export state
  const [exportAccount, setExportAccount] = useState("");
  const [exportPath, setExportPath] = useState("");
  const [providerHint, setProviderHint] = useState<"" | "chatgpt" | "deepseek" | "claude">("");
  const [exportReport, setExportReport] = useState<OfficialExportImportReport | null>(null);

  const loadConnectors = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.listConnectors();
      setConnectors(list);
      const firstVault = list.find((c) => c.connectorType === "obsidian_vault");
      setActiveConnectorId((curr) =>
        curr && list.some((c) => c.id === curr) ? curr : firstVault?.id ?? null,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取数据源连接器失败。");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadConnectors();
  }, [loadConnectors]);

  const loadNotes = useCallback(async () => {
    if (!activeConnectorId) {
      setNotes([]);
      return;
    }
    try {
      setNotes(await api.searchObsidianNotes(noteQuery, activeConnectorId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "搜索 Obsidian 笔记失败。");
    }
  }, [activeConnectorId, noteQuery]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadNotes(), 140);
    return () => window.clearTimeout(timer);
  }, [loadNotes]);

  // 仅在 Vault 同步类流程 busy 期间订阅进度事件；非 Tauri 环境（浏览器预览/demo）零副作用。
  useEffect(() => {
    if (busyFlow !== "vault" || !isTauri()) return;
    let disposed = false;
    const subscription = listen<ConnectorSyncProgress>("connector_sync_progress", (event) => {
      if (!disposed) setSyncProgressText(formatSyncProgress(event.payload));
    });
    return () => {
      disposed = true;
      void subscription.then((unlisten) => unlisten()).catch(() => undefined);
    };
  }, [busyFlow]);

  const connectObsidian = async () => {
    if (!vaultPath.trim()) {
      setError("请手动输入本地 Obsidian Vault 文件夹路径（AURA 不会猜测默认路径）。");
      return;
    }
    setBusy(true);
    setBusyFlow("vault");
    setError("");
    try {
      const created = await api.configureObsidianVault({
        vaultPath: vaultPath.trim(),
        displayName: vaultName.trim() || undefined,
      });
      const report = await api.syncObsidianVault(created.id, false);
      setVaultPath("");
      setVaultName("");
      setActiveConnectorId(created.id);
      setNotice(
        `已接入「${created.displayName}」并完成首次索引：共 ${report.indexedCount} 篇笔记（新增/更新 ${report.updatedCount} 篇）。`,
      );
      await loadConnectors();
      await loadNotes();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "连接 Obsidian Vault 失败。");
    } finally {
      setBusy(false);
      setBusyFlow("");
      setSyncProgressText("");
    }
  };

  const syncVault = async (connectorId: string, forceRebuild: boolean) => {
    setBusy(true);
    setBusyFlow("vault");
    setError("");
    try {
      const report = await api.syncObsidianVault(connectorId, forceRebuild);
      setNotice(
        `${forceRebuild ? "索引重建完成" : "增量同步完成"}：共 ${report.indexedCount} 篇（更新 ${report.updatedCount}、未变化跳过 ${report.unchangedCount}、已移除 ${report.removedCount}）。`,
      );
      await loadConnectors();
      await loadNotes();
      if (selectedNote) {
        try {
          setSelectedNote(await api.getObsidianNote(selectedNote.note.id));
        } catch {
          setSelectedNote(null);
        }
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "同步 Obsidian Vault 失败。");
    } finally {
      setBusy(false);
      setBusyFlow("");
      setSyncProgressText("");
    }
  };

  const toggleVaultPause = async (connector: ConnectorRecord) => {
    setBusy(true);
    setError("");
    try {
      const next = connector.status === "paused" ? "running" : "paused";
      await api.setConnectorStatus(connector.id, next);
      setNotice(next === "paused" ? "已暂停该 Vault 同步。" : "已恢复该 Vault 同步。");
      await loadConnectors();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "切换连接器状态失败。");
    } finally {
      setBusy(false);
    }
  };

  const disconnectVault = async (connector: ConnectorRecord) => {
    if (!window.confirm(`确定断开「${connector.displayName}」吗？只清除 AURA 本地索引，绝不删除你的原始笔记文件。`)) return;
    setBusy(true);
    try {
      await api.deleteConnector(connector.id);
      if (activeConnectorId === connector.id) {
        setActiveConnectorId(null);
        setSelectedNote(null);
      }
      setNotice("已断开连接器，原始 Obsidian 笔记文件完好保留。");
      await loadConnectors();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "断开连接器失败。");
    } finally {
      setBusy(false);
    }
  };

  const openNote = async (noteId: string) => {
    setError("");
    try {
      setSelectedNote(await api.getObsidianNote(noteId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取笔记内容失败。");
    }
  };

  const submitAppendNote = async () => {
    if (!selectedNote) return;
    if (!appendHeading.trim() || !appendBody.trim()) {
      setError("追加标题和内容都不能为空。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const updated = await api.appendObsidianNote({
        noteId: selectedNote.note.id,
        expectedContentHash: selectedNote.liveContentHash,
        heading: appendHeading.trim(),
        body: appendBody.trim(),
      });
      setSelectedNote(updated);
      setAppendHeading("");
      setAppendBody("");
      setNotice("已通过内容哈希防覆盖校验，安全追加至原笔记末尾。");
      await loadNotes();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "安全追加失败。");
    } finally {
      setBusy(false);
    }
  };

  const runOfficialExportImport = async () => {
    if (!exportPath.trim()) {
      setError("请输入 ChatGPT / DeepSeek / Claude 官方导出 JSON 文件路径。");
      return;
    }
    setBusy(true);
    setBusyFlow("official");
    setError("");
    try {
      const report = await api.importOfficialAiExport({
        filePath: exportPath.trim(),
        ...(exportAccount.trim() ? {account:exportAccount.trim()} : {}),
        providerHint: providerHint || undefined,
      });
      setExportReport(report);
      setNotice(
        `已完成 ${report.provider.toUpperCase()} 官方完整导入（${report.parserVersion}）：导入 ${report.importedConversations} 段会话、${report.importedMessages} 条消息。`,
      );
      await loadConnectors();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "导入官方导出文件失败。");
    } finally {
      setBusy(false);
      setBusyFlow("");
    }
  };

  const browseVaultFolder = async () => {
    setError("");
    try {
      const picked = await api.pickLocalFolder("选择 Obsidian 笔记库文件夹");
      if (picked) {
        setVaultPath(picked);
        if (!vaultName.trim()) {
          const leaf = picked.split(/[\\/]/).filter(Boolean).pop();
          if (leaf) setVaultName(leaf);
        }
      }
    } catch (cause) {
      setError(humanizeError(cause, { action: "选择文件夹" }));
    }
  };

  const browseExportFile = async () => {
    setError("");
    try {
      const picked = await api.pickLocalFile("选择 AI 官方导出文件（JSON 或 ZIP）", ["json", "zip"]);
      if (picked) setExportPath(picked);
    } catch (cause) {
      setError(humanizeError(cause, { action: "选择导出文件" }));
    }
  };

  const vaultConnectors = connectors.filter((c) => c.connectorType === "obsidian_vault");
  const exportConnectors = connectors.filter((c) => c.connectorType === "ai_official_export");
  const desktopNative = isTauri();

  const inner = (
    <>
      {!embedded && (
        <header className="connectors-header">
          <div className="connectors-heading">
            <span className="connectors-mark"><Database size={21} /></span>
            <div>
              <h2>数据源与知识库</h2>
              <p>接入本地 Obsidian 笔记库，或导入 ChatGPT / DeepSeek / Claude 官方聊天记录</p>
            </div>
          </div>
          <button className="connectors-icon-btn" onClick={onClose} aria-label="关闭数据源面板">
            <X size={18} />
          </button>
        </header>
      )}

      <div className="connectors-tabs" role="tablist">
        <button role="tab" aria-selected={tab === "obsidian"} className={tab === "obsidian" ? "active" : ""} onClick={() => setTab("obsidian")}>
          <FolderOpen size={14} />本地笔记库（{vaultConnectors.length}）
        </button>
        <button role="tab" aria-selected={tab === "export"} className={tab === "export" ? "active" : ""} onClick={() => setTab("export")}>
          <FileUp size={14} />AI 聊天记录导入（{exportConnectors.length}）
        </button>
      </div>

      {!desktopNative && (
        <div className="connectors-feedback" role="status">
          <span>当前为浏览器体验模式；读取本地文件夹与导入大体积导出包需在 AURA 桌面端执行。</span>
        </div>
      )}

      {busy && busyFlow && (
        <div className="connectors-feedback progress" role="status">
          <span className="connectors-progress-line">
            <LoaderCircle className="spin" size={13} />
            {busyFlow === "official"
              ? OFFICIAL_IMPORT_BUSY_HINT
              : syncProgressText || "正在同步 Obsidian Vault…"}
          </span>
        </div>
      )}

      {(error || notice) && (
        <div className={error ? "connectors-feedback error" : "connectors-feedback"} role="status">
          <span>{error || notice}</span>
          <button onClick={() => { setError(""); setNotice(""); }} aria-label="关闭提示"><X size={14} /></button>
        </div>
      )}

      {tab === "obsidian" ? (
        <div className="connectors-obsidian-layout">
          <aside className="connectors-sidebar">
            <div className="connectors-card">
              <strong>添加本地笔记库（支持 Obsidian / Markdown）</strong>
              <small>由你主动选择本地笔记文件夹，AURA 仅在本地建立检索目录，绝不擅自扫描其他目录。</small>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  aria-label="本地笔记库路径"
                  value={vaultPath}
                  onChange={(e) => setVaultPath(e.target.value)}
                  placeholder="点击右侧选择文件夹，或粘贴本地路径"
                  style={{ flex: 1, minWidth: 0 }}
                />
                <button
                  type="button"
                  className="connectors-secondary-btn"
                  disabled={busy}
                  onClick={() => void browseVaultFolder()}
                  title="打开系统文件夹选择窗口"
                >
                  <FolderOpen size={14} />选择
                </button>
              </div>
              <input
                aria-label="知识库显示名称"
                value={vaultName}
                onChange={(e) => setVaultName(e.target.value)}
                placeholder="显示名称（可选）"
              />
              <button className="connectors-primary-btn" disabled={busy} onClick={() => void connectObsidian()}>
                {busy ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />}
                连接并同步笔记
              </button>
            </div>

            <div className="connectors-list-heading">
              <strong>已接入笔记库</strong>
              <span>{vaultConnectors.length}</span>
            </div>
            {loading ? (
              <div className="connectors-empty"><LoaderCircle className="spin" size={18} />加载中…</div>
            ) : vaultConnectors.length === 0 ? (
              <div className="connectors-empty">尚未添加本地笔记库。</div>
            ) : (
              vaultConnectors.map((conn) => (
                <div
                  key={conn.id}
                  className={"connectors-vault-card" + (activeConnectorId === conn.id ? " selected" : "")}
                >
                  <button className="connectors-vault-select" onClick={() => { setActiveConnectorId(conn.id); setSelectedNote(null); }}>
                    <div>
                      <strong>{conn.displayName}</strong>
                      <span className={"conn-status " + conn.status}>{CONNECTOR_STATUS_LABEL[conn.status] ?? conn.status}</span>
                    </div>
                    <small>{String(conn.config.vaultPath ?? "")}</small>
                    <small>{conn.syncedCount} 篇笔记 · 上次同步 {formatTime(conn.lastSyncAt)}</small>
                  </button>
                  <div className="connectors-vault-actions">
                    <button disabled={busy} onClick={() => void syncVault(conn.id, false)} title="增量同步"><RefreshCw size={13} />增量同步</button>
                    <button disabled={busy} onClick={() => void syncVault(conn.id, true)} title="重建全量索引">重建</button>
                    <button disabled={busy} onClick={() => void toggleVaultPause(conn)} title={conn.status === "paused" ? "恢复同步" : "暂停同步"}>
                      {conn.status === "paused" ? <Play size={13} /> : <Pause size={13} />}
                    </button>
                    <button className="danger" disabled={busy} onClick={() => void disconnectVault(conn)} title="断开连接（不删除文件）">
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
              ))
            )}
          </aside>

          <section className="connectors-main">
            <label className="connectors-search">
              <Search size={15} />
              <input
                value={noteQuery}
                onChange={(e) => setNoteQuery(e.target.value)}
                placeholder="搜索笔记标题、正文、标签或关联链接…"
              />
            </label>

            <div className="connectors-obsidian-split">
              <div className="connectors-note-list">
                {notes.length === 0 ? (
                  <div className="connectors-empty">
                    {activeConnectorId ? "没有匹配的笔记。" : "请先选择或添加一个本地笔记库。"}
                  </div>
                ) : (
                  notes.map((note) => (
                    <button
                      key={note.id}
                      className={"connectors-note-item" + (selectedNote?.note.id === note.id ? " selected" : "")}
                      onClick={() => void openNote(note.id)}
                    >
                      <strong>{note.title}</strong>
                      <small>{note.relativePath}</small>
                      <p>{note.preview}</p>
                      <div className="connectors-note-meta">
                        {note.tags.slice(0, 3).map((t) => <span key={t}>#{t}</span>)}
                        <span><Link2 size={11} />{note.wikilinks.length} 双链</span>
                      </div>
                    </button>
                  ))
                )}
              </div>

              <div className="connectors-note-detail">
                {!selectedNote ? (
                  <div className="connectors-empty">选择一篇笔记查看正文、双链、反向链接与原文件定位。</div>
                ) : (
                  <>
                    <div className="connectors-note-header">
                      <div>
                        <h3>{selectedNote.note.title}</h3>
                        <small>{selectedNote.note.absolutePath}</small>
                      </div>
                      <button className="connectors-secondary-btn" onClick={() => void api.openObsidianNoteInOs(selectedNote.note.id)}>
                        <ExternalLink size={14} />打开原笔记
                      </button>
                    </div>
                    <div className="connectors-note-chips">
                      {selectedNote.note.tags.map((t) => <span key={t} className="chip">#{t}</span>)}
                      {selectedNote.note.wikilinks.map((l) => <span key={l} className="chip link">[[{l}]]</span>)}
                    </div>
                    {selectedNote.backlinks.length > 0 && (
                      <div className="connectors-backlinks">
                        <strong>反向链接（{selectedNote.backlinks.length}）</strong>
                        <div>
                          {selectedNote.backlinks.map((bl) => (
                            <button key={bl.id} onClick={() => void openNote(bl.id)}>← {bl.title}</button>
                          ))}
                        </div>
                      </div>
                    )}
                    <pre className="connectors-note-body">{selectedNote.content}</pre>

                    <div className="connectors-append-box">
                      <strong>安全追加摘要到本笔记（写入前自动校验文件内容，绝不覆盖外部修改）</strong>
                      <input value={appendHeading} onChange={(e) => setAppendHeading(e.target.value)} placeholder="追加小节标题" />
                      <textarea rows={3} value={appendBody} onChange={(e) => setAppendBody(e.target.value)} placeholder="要追加的摘要或结论…" />
                      <button className="connectors-primary-btn" disabled={busy} onClick={() => void submitAppendNote()}>
                        <Check size={14} />校验版本并安全追加
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </section>
        </div>
      ) : (
        <div className="connectors-export-pane">
          <div className="connectors-card wide">
            <strong>导入 ChatGPT / DeepSeek / Claude 官方导出（JSON 或 ZIP）</strong>
            <small>
              从对应平台设置页导出历史记录后，点击「选择文件」导入。可选填账号分组名称以便区分多账号记录。
            </small>
            <label>账号分组名称（可选） <input value={exportAccount} maxLength={40} placeholder="默认分组" onChange={e=>setExportAccount(e.target.value)} /></label>
            <div className="connectors-export-form">
              <input
                aria-label="官方导出文件路径"
                value={exportPath}
                onChange={(e) => setExportPath(e.target.value)}
                placeholder="点击右侧选择导出文件，或粘贴本地路径"
              />
              <button
                type="button"
                className="connectors-secondary-btn"
                disabled={busy}
                onClick={() => void browseExportFile()}
              >
                <FileUp size={14} />选择文件
              </button>
              <select
                aria-label="来源平台"
                value={providerHint}
                onChange={(e) => setProviderHint(e.target.value as "" | "chatgpt" | "deepseek" | "claude")}
              >
                <option value="">自动识别平台</option>
                <option value="chatgpt">ChatGPT 官方导出</option>
                <option value="deepseek">DeepSeek 官方导出</option>
                <option value="claude">Claude 官方导出</option>
              </select>
              <button className="connectors-primary-btn" disabled={busy} onClick={() => void runOfficialExportImport()}>
                {busy ? <LoaderCircle className="spin" size={14} /> : <FileUp size={14} />}
                开始完整导入
              </button>
            </div>

            {exportReport && (
              <div className="connectors-export-report" role="status">
                <div>
                  <strong>导入完成 · {exportReport.provider.toUpperCase()}（请核对覆盖范围）</strong>
                  <span>
                    解析器 {exportReport.parserVersion} · 导入 {exportReport.importedConversations} 段会话 / {exportReport.importedMessages} 条消息
                    {exportReport.skippedConversations > 0 ? ` · 跳过空会话 ${exportReport.skippedConversations} 段` : ""}
                  </span>
                </div>
                {onOpenChatArchive && (
                  <button className="connectors-secondary-btn" onClick={onOpenChatArchive}>查看 AI 对话归档</button>
                )}
              </div>
            )}
          </div>

          <div className="connectors-card wide">
            <strong>近期官方导出导入记录</strong>
            {exportConnectors.length === 0 ? (
              <div className="connectors-empty">尚未导入官方导出文件。</div>
            ) : (
              exportConnectors.map((conn) => (
                <div className="connectors-export-row" key={conn.id}>
                  <div>
                    <strong>{conn.displayName}</strong>
                    <small>{String(conn.config.lastFilePath ?? "")}</small>
                  </div>
                  <span>{conn.syncedCount} 段会话 · {formatTime(conn.lastSyncAt)}</span>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </>
  );

  if (embedded) {
    return <div className="connectors-embedded">{inner}</div>;
  }

  return (
    <ModalFrame onClose={onClose} className="connectors-modal">
      {inner}
    </ModalFrame>
  );
}
