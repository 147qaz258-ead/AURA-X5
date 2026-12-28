import { useCallback, useEffect, useState } from "react";
import {
  ExternalLink,
  LoaderCircle,
  MessageSquareText,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import type { MemoryExtractionReport, SourceRecordDetail, SourceRecordSummary } from "../types";
import { ModalFrame } from "./ModalFrame";
import { ArchiveMessages } from "./ArchiveMessages";
import type { ArchiveProgress } from "../types";
import "./chatArchive.css";

const INSTALL_COMMAND =
  "powershell -NoProfile -ExecutionPolicy Bypass -File .\\apps\\desktop-console\\scripts\\install-browser-extension.ps1";
const EXTENSION_ID = "npgjncgcifmaejpbelabchcmbafamdgo";

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function ArchiveDirectory({
  job,
  onOpen,
}: {
  job: ArchiveProgress["jobs"][number];
  onOpen: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [page, setPage] = useState(0);
  const [failed, setFailed] = useState(false);
  const [rows, setRows] = useState<Awaited<ReturnType<typeof api.archiveDirectory>>>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!expanded) return;
    let active = true;
    setError("");
    void api
      .archiveDirectory(job.id, page * 50, failed)
      .then((data) => {
        if (active) setRows(data);
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [expanded, page, failed, job.id, job.done, job.failed, job.total]);
  return (
    <details onToggle={(e) => setExpanded(e.currentTarget.open)}>
      <summary>查看历史目录 · {job.total}</summary>
      <label>
        <input
          type="checkbox"
          checked={failed}
          onChange={(e) => {
            setFailed(e.target.checked);
            setPage(0);
          }}
        />
        仅看失败
      </label>
      {error && <span role="alert">{error}</span>}
      <ol start={page * 50 + 1}>
        {rows.map((r) => (
          <li key={r.id}>
            <button
              disabled={!r.record}
              onClick={() => {
                if (r.record) onOpen(r.record);
              }}
            >
              {r.title}
            </button>
            <small>
              {r.state === "done" ? "已处理" : r.state === "failed" ? "失败 · " + r.reason : "待处理"}
            </small>
          </li>
        ))}
      </ol>
      {page > 0 && <button onClick={() => setPage(page - 1)}>上一页</button>}
      {(page + 1) * 50 < (failed ? job.failed : job.total) && (
        <button onClick={() => setPage(page + 1)}>下一页</button>
      )}
    </details>
  );
}

export function ChatArchivePanel({
  initialRecordId,
  onClose,
  onOpenSourceUrl,
  onOpenMemoryQueue,
  embedded = false,
}: {
  initialRecordId?: string | null;
  onClose: () => void;
  onOpenSourceUrl: (url: string) => void;
  onOpenMemoryQueue?: () => void;
  embedded?: boolean;
}) {
  const [progress, setProgress] = useState<ArchiveProgress>();
  const [page, setPage] = useState(0);
  const [query, setQuery] = useState("");
  const [records, setRecords] = useState<SourceRecordSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<SourceRecordDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [extractionReport, setExtractionReport] = useState<MemoryExtractionReport | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadRecords = useCallback(
    async (search: string, announce = false) => {
      setLoading(true);
      setError("");
      try {
        const nextRecords = page
          ? await api.searchSourceRecords(search, undefined, page * 100)
          : await api.searchSourceRecords(search);
        setRecords(nextRecords);
        if (api.archiveProgress) setProgress(await api.archiveProgress());
        if (announce) {
          setNotice(`已刷新本地归档：当前共 ${nextRecords.length} 条记录（${new Date().toLocaleTimeString()}）。`);
        }
        return nextRecords;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "读取对话归档失败。");
        return null;
      } finally {
        setLoading(false);
      }
    },
    [page],
  );

  useEffect(() => {
    const timer = window.setTimeout(() => void loadRecords(query), 180);
    return () => window.clearTimeout(timer);
  }, [loadRecords, query]);

  useEffect(() => {
    const timer = window.setInterval(() => void loadRecords(query), 5000);
    return () => window.clearInterval(timer);
  }, [loadRecords, query]);

  const openRecord = useCallback(async (id: string) => {
    setSelectedId(id);
    setDetail(null);
    setExtractionReport(null);
    setDetailLoading(true);
    setError("");
    try {
      setDetail(await api.getSourceRecord(id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取对话详情失败。");
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (initialRecordId) {
      void openRecord(initialRecordId);
    }
  }, [initialRecordId, openRecord]);

  useEffect(() => {
    if (!selectedId || !detail) return;
    const latest = records.find((item) => item.id === selectedId);
    if (
      latest &&
      (latest.contentHash !== detail.record.contentHash || latest.itemCount !== detail.record.itemCount)
    ) {
      void api
        .getSourceRecord(selectedId)
        .then((fresh) => {
          setDetail(fresh);
          setNotice(`已收到浏览器最新更新：「${fresh.record.title}」（${fresh.items.length} 条消息）。`);
        })
        .catch(() => {});
    }
  }, [records, selectedId, detail]);

  const extractCandidates = async () => {
    if (!detail) return;
    setExtracting(true);
    setError("");
    try {
      const report = await api.extractMemoryCandidates(detail.record.id);
      setExtractionReport(report);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "提炼记忆候选失败。");
    } finally {
      setExtracting(false);
    }
  };

  const copyInstallCommand = async () => {
    try {
      await navigator.clipboard.writeText(INSTALL_COMMAND);
      setNotice("安装命令已复制。请在 AURA 项目根目录的 PowerShell 中运行。");
    } catch {
      setNotice("复制失败。请手动执行页面显示的安装命令。");
    }
  };

  const deleteRecord = async () => {
    if (!detail) return;
    if (!window.confirm("删除这段本地对话归档及其消息证据？不会删除原始网站内容。")) return;
    try {
      await api.deleteSourceRecord(detail.record.id);
      setSelectedId(null);
      setDetail(null);
      setNotice("本地对话归档已删除；源网站内容未受影响。");
      await loadRecords(query);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除归档失败。");
    }
  };

  const inner = (
    <>
      {!embedded && (
        <header className="chat-archive-header">
          <div>
            <span className="chat-archive-eyebrow">AURA · 对话归档</span>
            <h2>AI 对话归档</h2>
            <p>统一收藏来自多个 AI 平台的对话记录、原文链接与逐条消息证据。</p>
          </div>
          <button className="chat-archive-close" onClick={onClose} aria-label="关闭">
            <X size={19} />
          </button>
        </header>
      )}

      <div className="chat-archive-content">
        <aside className="chat-archive-sidebar">
          <section className="chat-archive-setup">
            <div className="chat-archive-setup-heading">
              <MessageSquareText size={17} />
              <strong>浏览器连接</strong>
              <span className="chat-archive-status">4 个网站适配器</span>
            </div>
            <p>从插件启动历史同步，按账号归档。网页遍历范围和原件缺失情况可在详情中核对。</p>
            {progress && (
              <div className="archive-progress">
                {progress.jobs.map((j) => (
                  <div key={j.id}>
                    <strong>
                      {j.provider} · {j.account}
                    </strong>{" "}
                    ·{" "}
                    {j.state === "running"
                      ? "同步中"
                      : j.state === "paused"
                        ? "已暂停"
                        : j.state === "finished"
                          ? "已结束"
                          : "已取消"}
                    <div>
                      {j.done} / {j.total} 已处理 · {j.failed} 失败 · 目录未核实
                    </div>
                    {j.total > 0 && <progress value={j.done} max={j.total} />}
                    {j.state === "running" && (
                      <button
                        onClick={() =>
                          void api
                            .archiveProgress(j.id)
                            .then(setProgress)
                            .catch((e) => setError(String(e)))
                        }
                      >
                        暂停同步
                      </button>
                    )}
                    {j.reason && <small>{j.reason}</small>}
                    {j.total > 0 && <ArchiveDirectory job={j} onOpen={openRecord} />}
                  </div>
                ))}
                <small>
                  附件 {(progress.bytes / 1048576).toFixed(1)} MB · {progress.missing.length} 段对话待补原件
                </small>
                {progress.missing.length > 0 && (
                  <button
                    onClick={() =>
                      void openRecord(
                        progress.missing[
                          (progress.missing.indexOf(selectedId || "") + 1) % progress.missing.length
                        ],
                      )
                    }
                  >
                    查看下一处缺失
                  </button>
                )}
              </div>
            )}
            <details>
              <summary>安装扩展</summary>
              <button className="chat-archive-install" onClick={() => void copyInstallCommand()}>
                复制扩展安装命令
              </button>
              <code className="chat-archive-command">{INSTALL_COMMAND}</code>
              <small>扩展 ID：{EXTENSION_ID}</small>
              <small>解压/加载目录：%LOCALAPPDATA%\AURA\browser-extension</small>
            </details>
            {notice && (
              <div className="chat-archive-notice" role="status">
                {notice}
              </div>
            )}
          </section>

          <label className="chat-archive-search">
            <Search size={16} />
            <input
              value={query}
              onChange={(event) => {
                setPage(0);
                setQuery(event.target.value);
              }}
              placeholder="搜索标题或对话内容"
            />
            <button
              onClick={() => {
                void loadRecords(query, true);
                if (selectedId) {
                  void api.getSourceRecord(selectedId).then(setDetail).catch(() => {});
                }
              }}
              aria-label="刷新归档"
            >
              <RefreshCw size={14} />
            </button>
          </label>

          <div className="chat-archive-list-heading">
            <strong>已归档对话</strong>
            <span>
              {records.length} 条 · 第 {page + 1} 页
            </span>
            {page > 0 && <button onClick={() => setPage(page - 1)}>上一页</button>}
            {records.length === 100 && <button onClick={() => setPage(page + 1)}>下一页</button>}
          </div>

          <div className="chat-archive-record-list" aria-busy={loading}>
            {loading && records.length === 0 && (
              <div className="chat-archive-empty">
                <LoaderCircle className="spin" size={17} />
                正在读取本地归档…
              </div>
            )}
            {!loading && records.length === 0 && (
              <div className="chat-archive-empty">
                <MessageSquareText size={22} />
                <strong>{query ? "没有匹配的对话" : "尚无真实归档"}</strong>
                <span>安装扩展后，在支持的网站对话页点击「收录当前对话」。</span>
              </div>
            )}
            {records.map((record) => (
              <button
                key={record.id}
                className={"chat-archive-record" + (selectedId === record.id ? " selected" : "")}
                onClick={() => void openRecord(record.id)}
              >
                <span className="chat-archive-record-top">
                  <strong>{record.title}</strong>
                  <small>
                    {record.itemCount} 条 · {record.status === "partial" ? "部分归档" : "导出已导入"}
                  </small>
                </span>
                <span className="chat-archive-preview">{record.preview}</span>
                <span className="chat-archive-record-time">
                  {record.accountId} · {formatTime(record.capturedAt)}
                </span>
              </button>
            ))}
          </div>
        </aside>

        <section className="chat-archive-detail">
          {error && (
            <div className="chat-archive-error" role="alert">
              {error}
            </div>
          )}
          {detailLoading && (
            <div className="chat-archive-detail-empty">
              <LoaderCircle className="spin" size={20} />
              正在读取原始消息…
            </div>
          )}
          {!detailLoading && !detail && (
            <div className="chat-archive-detail-empty">
              <MessageSquareText size={34} />
              <strong>选择一段对话</strong>
              <span>这里会展示完整消息顺序、来源链接、采集时间和证据记录。</span>
            </div>
          )}
          {!detailLoading && detail && (
            <>
              <div className="chat-archive-detail-header">
                <div>
                  <span className="chat-archive-source">
                    {detail.record.provider.toUpperCase()} · {detail.record.parserVersion}
                  </span>
                  <h3>{detail.record.title}</h3>
                  <p>
                    {detail.items.length} 条消息 ·{" "}
                    {detail.archive
                      ? "账号 " + detail.record.accountId
                      : detail.record.status === "partial"
                        ? "仅当前已加载内容，尚非完整会话"
                        : "历史归档"}{" "}
                    · 采集于 {formatTime(detail.record.capturedAt)}
                  </p>
                </div>
                <div className="chat-archive-detail-actions">
                  <button
                    className="extract"
                    disabled={extracting}
                    onClick={() => void extractCandidates()}
                    title="按确定性规则从当前对话生成待审核记忆候选"
                  >
                    {extracting ? <LoaderCircle className="spin" size={15} /> : <Sparkles size={15} />}
                    {extracting ? "提炼中…" : "提炼记忆候选"}
                  </button>
                  <button
                    onClick={() => onOpenSourceUrl(detail.record.url)}
                    title="在 AURA 浏览器中打开原始对话"
                  >
                    <ExternalLink size={16} />
                    原始页面
                  </button>
                  <button className="danger" onClick={() => void deleteRecord()} title="删除本地归档">
                    <Trash2 size={16} />
                  </button>
                </div>
              </div>
              {extractionReport && (
                <div className="chat-archive-extract-banner" role="status">
                  <div>
                    <strong>
                      {extractionReport.createdCount > 0
                        ? `已生成 ${extractionReport.createdCount} 条待审核记忆候选`
                        : "本次未发现新的记忆候选"}
                    </strong>
                    <span>
                      {extractionReport.skippedExistingCount > 0
                        ? `跳过已有 ${extractionReport.skippedExistingCount} 条 · `
                        : ""}
                      {extractionReport.duplicateWarningCount > 0
                        ? `${extractionReport.duplicateWarningCount} 条疑似重复 · `
                        : ""}
                      来源：{extractionReport.sourceStatus === "complete" ? "完整归档" : "部分归档"} ·
                      规则版本：{extractionReport.promptVersion}（需审核后才对智能体生效）
                    </span>
                  </div>
                  {onOpenMemoryQueue && <button onClick={onOpenMemoryQueue}>前往待审核队列</button>}
                </div>
              )}
              <ArchiveMessages
                key={detail.record.id}
                detail={detail}
                onChange={() => void openRecord(detail.record.id)}
              />
              <footer className="chat-archive-evidence">
                <strong>来源证据</strong>
                <span>
                  {detail.evidence.length} 条消息级证据 · 内容校验指纹 {detail.record.contentHash.slice(0, 16)}…
                </span>
                <span>原始 URL：{detail.record.url}</span>
              </footer>
            </>
          )}
        </section>
      </div>
    </>
  );

  if (embedded) {
    return <div className="chat-archive-embedded">{inner}</div>;
  }

  return (
    <ModalFrame onClose={onClose} className="chat-archive-modal">
      {inner}
    </ModalFrame>
  );
}
