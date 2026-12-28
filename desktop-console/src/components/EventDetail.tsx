import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Check,
  ChevronRight,
  Clock3,
  FileText,
  FolderOpen,
  Globe2,
  Image as ImageIcon,
  LoaderCircle,
  Merge,
  Monitor,
  Save,
  Split,
  Star,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { fullDateLabel } from "../lib/calendar";
import type { Evidence, EventDetailRecord, TimelineEvent } from "../types";
import { MarkdownContent } from "./MarkdownContent";
import { ModalFrame } from "./ModalFrame";

export interface EventDetailProps {
  detail: EventDetailRecord;
  onBack: () => void;
  onUpdated: (event: TimelineEvent) => void | Promise<void>;
  onDeleted: (id: string) => void;
  onDeleteSource: (source: string) => void;
  onMerged: (id: string) => void;
  onSplit: (id: string, start: string, end?: string) => void;
  onOpenLink: (url: string) => void;
}

export function EventDetail({
  detail,
  onBack,
  onUpdated,
  onDeleted,
  onDeleteSource,
  onMerged,
  onSplit,
  onOpenLink,
}: EventDetailProps) {
  const [editing, setEditing] = useState(false);
  const [metadataSaving, setMetadataSaving] = useState(false);
  const [metadataError, setMetadataError] = useState("");
  const [contentEditing, setContentEditing] = useState(false);
  const [contentSaving, setContentSaving] = useState(false);
  const [contentPreview, setContentPreview] = useState(false);
  const [contentDraft, setContentDraft] = useState(detail.content);
  const [draft, setDraft] = useState(detail.event);
  const [confirming, setConfirming] = useState(false);
  const [preview, setPreview] = useState<{ evidence: Evidence; imageUrl?: string } | null>(null);
  const [previewLoading, setPreviewLoading] = useState<string | null>(null);
  const isSchedule = detail.event.anchor === "日程";

  useEffect(() => {
    setDraft(detail.event);
    setContentDraft(detail.content);
    setContentEditing(false);
    setContentPreview(false);
    setPreview(null);
  }, [detail.event, detail.content]);

  useEffect(() => {
    if (!preview) return;
    const closePreview = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        setPreview(null);
      }
    };
    window.addEventListener("keydown", closePreview, true);
    return () => window.removeEventListener("keydown", closePreview, true);
  }, [preview]);

  const appendContent = (template: string) => {
    setContentDraft((current) => `${current.trimEnd()}${current.trim() ? "\n\n" : ""}${template}`);
  };

  const saveDetails = async () => {
    setMetadataError("");
    setMetadataSaving(true);
    try {
      await onUpdated(await api.updateEvent(draft));
      setEditing(false);
    } catch (error) {
      setMetadataError(error instanceof Error ? error.message : "保存失败，请重试");
    } finally {
      setMetadataSaving(false);
    }
  };
  const confirmPendingEvent = async () => {
    setMetadataError("");
    setConfirming(true);
    try {
      await onUpdated(await api.updateEvent({ ...detail.event, confidence: "high" }));
    } catch (error) {
      setMetadataError(error instanceof Error ? error.message : "确认失败，请重试");
    } finally {
      setConfirming(false);
    }
  };

  const openEvidence = async (evidence: Evidence) => {
    if (evidence.type === "screenshot" && evidence.available) {
      setPreviewLoading(evidence.id);
      try {
        setPreview({ evidence, imageUrl: await api.getEvidenceImage(evidence.id) });
      } catch (error) {
        window.alert(error instanceof Error ? error.message : typeof error === "string" ? error : "无法打开截图证据");
      } finally {
        setPreviewLoading(null);
      }
      return;
    }
    setPreview({ evidence });
  };

  return (
    <>
      <aside className="day-panel event-detail" aria-label="事件详情">
        <header className="panel-header compact">
          <button className="back-button" onClick={onBack}><ArrowLeft size={16} /> {fullDateLabel(detail.event.date)}</button>
          <button className="icon-button" onClick={onBack} aria-label="返回"><X /></button>
        </header>
        <div className="panel-scroll event-scroll">
          {editing ? (
            <div className="edit-form">
              <label>事件标题<input value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} /></label>
              <label>日期<input type="date" value={draft.date} onChange={(event) => setDraft({ ...draft, date: event.target.value })} /></label>
              {isSchedule && <label>开始时间<input type="time" value={draft.start} onChange={(event) => setDraft({ ...draft, start: event.target.value })} /></label>}
              <label>关联项目<input value={draft.project ?? ""} onChange={(event) => setDraft({ ...draft, project: event.target.value })} /></label>
              <label>摘要<textarea value={draft.summary} onChange={(event) => setDraft({ ...draft, summary: event.target.value })} /></label>
              {!isSchedule && <label className="checkbox-label"><input type="checkbox" checked={Boolean(draft.anchor)} onChange={(event) => setDraft({ ...draft, anchor: event.target.checked ? "关键节点" : undefined })} /> 标记为关键节点</label>}
              {metadataError && <p role="alert">{metadataError}</p>}
              <div className="form-actions">
                <button className="secondary-button" disabled={metadataSaving} onClick={() => { setDraft(detail.event); setMetadataError(""); setEditing(false); }}>取消</button>
                <button className="primary-button" disabled={metadataSaving || !draft.title.trim() || !draft.date || !draft.start} onClick={() => void saveDetails()}><Save size={16} /> 保存</button>
              </div>
            </div>
          ) : (
            <>
              <span className="eyebrow">{isSchedule ? "日程安排" : "时间记忆"}</span>
              <h2 className="event-heading">{detail.event.title}</h2>
              {detail.event.anchor && <span className="anchor-chip"><Star size={12} fill="currentColor" /> {detail.event.anchor}</span>}
              {detail.event.confidence !== "high" && (
                <div className="confidence-note confidence-review-box" role="region" aria-label="待确认事件核验">
                  <div className="confidence-review-copy">
                    <strong>需要你确认这条记录</strong>
                    <span>这条事件由系统自动推断，核对下方来源与证据后可一键确认或忽略。</span>
                  </div>
                  <div className="confidence-review-actions">
                    <button
                      type="button"
                      className="primary-button confidence-btn"
                      disabled={confirming}
                      onClick={() => void confirmPendingEvent()}
                    >
                      <Check size={14} /> {confirming ? "确认中…" : "确认无误"}
                    </button>
                    <button
                      type="button"
                      className="secondary-button confidence-btn"
                      disabled={confirming}
                      onClick={() => setEditing(true)}
                    >
                      修改后确认
                    </button>
                    <button
                      type="button"
                      className="danger-button confidence-btn"
                      disabled={confirming}
                      onClick={() => onDeleted(detail.event.id)}
                    >
                      忽略移除
                    </button>
                  </div>
                  {metadataError && <p role="alert">{metadataError}</p>}
                </div>
              )}
              <div className="event-time"><Clock3 size={15} /> {detail.event.start}{detail.event.end ? ` – ${detail.event.end}` : ""}</div>
              <p className="event-description">{detail.event.summary}</p>
              <section className="detail-section content-document-section">
                <div className="content-section-heading">
                  <div className="section-label">详细内容</div>
                  {!contentEditing && <button className="text-button" onClick={() => setContentEditing(true)}>编辑内容</button>}
                </div>
                {contentEditing ? (
                  <div className="content-editor">
                    <p>通用文档正文，不限定事件类型。支持长文、标题、列表、待办、链接、图片、表格、引用和代码块。</p>
                    <div className="content-toolbar">
                      <div className="content-mode-switch">
                        <button type="button" className={!contentPreview ? "active" : ""} onClick={() => setContentPreview(false)}>编辑</button>
                        <button type="button" className={contentPreview ? "active" : ""} onClick={() => setContentPreview(true)}>预览</button>
                      </div>
                      {!contentPreview && (
                        <div className="content-insert-tools">
                          <button type="button" onClick={() => appendContent("## 新章节")}>标题</button>
                          <button type="button" onClick={() => appendContent("- 列表项\n- 列表项")}>列表</button>
                          <button type="button" onClick={() => appendContent("- [ ] 待办事项")}>待办</button>
                          <button type="button" onClick={() => appendContent("| 项目 | 内容 |\n| --- | --- |\n| 名称 | 说明 |")}>表格</button>
                          <button type="button" onClick={() => appendContent("[资料名称](https://)")}>链接</button>
                          <button type="button" onClick={() => appendContent("![图片说明](https://)")}>图片</button>
                          <button type="button" onClick={() => appendContent("> 引用内容")}>引用</button>
                          <button type="button" onClick={() => appendContent("```text\n在这里输入代码\n```")}>代码</button>
                        </div>
                      )}
                    </div>
                    {contentPreview ? (
                      <div className="content-preview">
                        {contentDraft.trim() ? <MarkdownContent source={contentDraft} onOpenLink={onOpenLink} /> : <p className="content-empty">还没有可预览的内容。</p>}
                      </div>
                    ) : (
                      <textarea
                        aria-label="事件详细内容"
                        value={contentDraft}
                        onChange={(event) => setContentDraft(event.target.value)}
                        placeholder={'# 背景\n\n记录完整经过、资料链接、想法、计划和后续进展……'}
                      />
                    )}
                    <div className="form-actions">
                      <button className="secondary-button" disabled={contentSaving} onClick={() => { setContentDraft(detail.content); setContentEditing(false); }}>取消</button>
                      <button className="primary-button" disabled={contentSaving} onClick={async () => {
                        setContentSaving(true);
                        try {
                          await api.updateEventContent(detail.event.id, contentDraft);
                          setContentEditing(false);
                          await onUpdated(detail.event);
                        } catch (error) {
                          window.alert(error instanceof Error ? error.message : "详细内容保存失败");
                        } finally {
                          setContentSaving(false);
                        }
                      }}><Save size={15} /> {contentSaving ? "保存中…" : "保存内容"}</button>
                    </div>
                  </div>
                ) : detail.content.trim() ? (
                  <MarkdownContent source={detail.content} onOpenLink={onOpenLink} />
                ) : (
                  <p className="content-empty">还没有补充详细内容。点击“编辑内容”，可以记录任意长度的背景、过程、资料、想法或后续安排。</p>
                )}
              </section>
              {detail.event.project && (
                <section className="detail-section"><div className="section-label">关联项目</div><span className="project-chip">{detail.event.project}</span></section>
              )}
              <section className="detail-section">
                <div className="section-label">来源与证据</div>
                <div className="evidence-list">
                  {detail.evidence.map((evidence) => (
                    <EvidenceItem evidence={evidence} key={evidence.id} loading={previewLoading === evidence.id} onOpen={openEvidence} onDeleteSource={onDeleteSource} />
                  ))}
                </div>
              </section>
            </>
          )}
        </div>
        {!editing && !contentEditing && (
          <footer className="detail-actions">
            <button className="secondary-button" onClick={() => setEditing(true)}>编辑</button>
            <button className="secondary-button" title="与同一天的另一个事件合并" onClick={() => onMerged(detail.event.id)}><Merge size={15} /> 合并</button>
            <button className="secondary-button" title="按时间拆分事件" onClick={() => onSplit(detail.event.id, detail.event.start, detail.event.end)}><Split size={15} /> 拆分</button>
            <button className="danger-button" onClick={() => onDeleted(detail.event.id)}><Trash2 size={15} /> {isSchedule ? "取消日程" : "删除"}</button>
          </footer>
        )}      </aside>
      {preview && (
        <ModalFrame onClose={() => setPreview(null)} className="evidence-preview-modal">
          <header>
            <div>
              <span className="eyebrow">{preview.imageUrl ? "截图证据" : "来源证据详情"}</span>
              <h2>{preview.imageUrl ? "屏幕截图预览" : preview.evidence.source}</h2>
            </div>
            <button className="icon-button" onClick={() => setPreview(null)} aria-label="关闭证据预览"><X /></button>
          </header>
          {preview.imageUrl ? (
            <div className="evidence-image-frame"><img src={preview.imageUrl} alt={`${preview.evidence.timestamp} 的截图证据`} /></div>
          ) : (
            <div className="evidence-text-frame">
              <div className="evidence-meta-row">
                <span>记录类型：{preview.evidence.source}</span>
                <span>采集时间：{preview.evidence.timestamp.replace("T", " ").slice(0, 19)}</span>
              </div>
              <p>{preview.evidence.snippet || "该来源已记录活动时间与上下文，无额外摘录。"}</p>
            </div>
          )}
          <footer><span>{preview.evidence.timestamp.replace("T", " ").slice(0, 19)}</span><small>{preview.evidence.snippet}</small></footer>
        </ModalFrame>
      )}
    </>
  );
}

function EvidenceItem({
  evidence,
  loading,
  onOpen,
  onDeleteSource,
}: {
  evidence: Evidence;
  loading: boolean;
  onOpen: (evidence: Evidence) => void;
  onDeleteSource: (source: string) => void;
}) {
  const Icon = evidence.type === "screenshot"
    ? ImageIcon
    : evidence.type === "window"
      ? Monitor
      : evidence.type === "file"
        ? FileText
        : evidence.type === "web"
          ? Globe2
          : FolderOpen;
  const canPreviewImage = evidence.type === "screenshot" && evidence.available;
  const actionHint = canPreviewImage
    ? "点击查看截图"
    : evidence.type === "screenshot"
      ? "原图已按隐私策略清理 · 点击查看摘要"
      : "点击查看来源详情";

  return (
    <div className={`evidence-item ${evidence.available ? "" : "unavailable"} previewable`}>
      <button
        type="button"
        className="evidence-open"
        disabled={loading}
        title={actionHint}
        onClick={() => onOpen(evidence)}
      >
        {loading ? <LoaderCircle className="spin" size={17} /> : <Icon size={17} />}
        <span>
          <strong>{evidence.source}</strong>
          <small>{evidence.available ? evidence.snippet : "原图已按保留策略删除"}</small>
          <small className="evidence-action-label">{actionHint}</small>
        </span>
        <ChevronRight size={16} />
      </button>
      <button type="button" className="evidence-delete" onClick={() => onDeleteSource(evidence.source)} aria-label={`删除来源 ${evidence.source}`} title="删除这个来源及其数据"><Trash2 size={14} /></button>
    </div>
  );
}
