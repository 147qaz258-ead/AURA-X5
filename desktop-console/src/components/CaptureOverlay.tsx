import { useEffect, useRef, useState } from "react";
import { LoaderCircle, Star, X } from "lucide-react";
import { api } from "../lib/api";
import { fullDateLabel } from "../lib/calendar";
import type { TimelineEvent } from "../types";
import { ModalFrame } from "./ModalFrame";

export interface CaptureOverlayProps {
  date: string;
  schedule?: boolean;
  onClose: () => void;
  onSaved: (event: TimelineEvent) => void;
}

export function CaptureOverlay({ date, schedule = false, onClose, onSaved }: CaptureOverlayProps) {
  const [content, setContent] = useState("");
  const [scheduleDate, setScheduleDate] = useState(date);
  const [start, setStart] = useState("");
  const [error, setError] = useState("");
  const [isAnchor, setAnchor] = useState(false);
  const [saving, setSaving] = useState(false);
  const titleRef = useRef<HTMLInputElement>(null);
  const noteRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => { (schedule ? titleRef.current : noteRef.current)?.focus(); }, [schedule]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!content.trim()) return;
    setError("");
    setSaving(true);
    try {
      const saved = schedule
        ? await api.createSchedule({ date: scheduleDate, start, title: content.trim() })
        : await api.createManualNote({ date, content: content.trim(), isAnchor });
      onSaved(saved);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "保存失败，请重试");
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalFrame onClose={onClose} className="capture-modal">
      <form onSubmit={submit}>
        <header><h2>{schedule ? "新建日程" : "快速补记"}</h2><button type="button" className="icon-button" aria-label="关闭" onClick={onClose}><X /></button></header>
        {schedule ? (
          <div className="schedule-fields">
            <label>日程标题<input ref={titleRef} value={content} onChange={(event) => setContent(event.target.value)} required maxLength={120} /></label>
            <label>日期<input type="date" value={scheduleDate} onChange={(event) => setScheduleDate(event.target.value)} required /></label>
            <label>开始时间<input type="time" value={start} onChange={(event) => setStart(event.target.value)} required /></label>
          </div>
        ) : <textarea ref={noteRef} value={content} onChange={(event) => setContent(event.target.value)} placeholder="记一下，今天正式决定……" maxLength={500} />}
        {error && <p role="alert">{error}</p>}
        <footer>
          {!schedule && <><button type="button" className={`anchor-toggle ${isAnchor ? "active" : ""}`} onClick={() => setAnchor(!isAnchor)}><Star size={14} fill={isAnchor ? "currentColor" : "none"} /> 关键节点</button>
          <span>{fullDateLabel(date)}</span></>}
          <button className="primary-button" disabled={!content.trim() || saving || (schedule && (!scheduleDate || !start))}>{saving ? <LoaderCircle className="spin" size={16} /> : schedule ? "保存日程" : "记录"}</button>
        </footer>
      </form>
    </ModalFrame>
  );
}
