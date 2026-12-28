import {
  CalendarDays,
  ChevronRight,
  CircleHelp,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import type { ReactNode } from "react";
import { eventTimeRangeForDay, fullDateLabel } from "../lib/calendar";
import type { DayRecord } from "../types";
import { opportunityMilestone, opportunityFormat, opportunityFormatLabels, opportunityMilestoneLabels } from "../lib/calendarOpportunity";

export interface DayPanelProps {
  day: DayRecord;
  detailContent: ReactNode;
  onClose: () => void;
  onOpenEvent: (id: string) => void;
  onCapture: () => void;
  onDeleteDay: (date: string) => void;
}

export function DayPanel({
  day,
  detailContent,
  onClose,
  onOpenEvent,
  onCapture,
  onDeleteDay,
}: DayPanelProps) {
  if (detailContent) return <>{detailContent}</>;

  return (
    <aside className="day-panel" aria-label={`${day.date}日详情`}>
      <header className="panel-header">
        <div>
          <span className="eyebrow">当日记忆</span>
          <h2>{fullDateLabel(day.date)}</h2>
        </div>
        <button className="icon-button" onClick={onClose} aria-label="关闭日详情"><X /></button>
      </header>
      <div className="panel-scroll">
        {day.events.length === 0 ? (
          <div className="empty-day">
            <CalendarDays size={30} />
            <h3>这一天还很安静</h3>
            <p>开始记录后，这里会慢慢形成你的时间记忆。也可以先补记一件真实发生的事。</p>
            <button className="secondary-button" onClick={onCapture}><Plus size={16} /> 快速补记</button>
          </div>
        ) : (
          <>
            <section className="day-summary">
              <p>{day.summary}</p>
            </section>

            <section className="timeline-section">
              <div className="section-label">当天时间线</div>
              <div className="timeline-list">
                {day.events.map((event) => (
                  <button className="event-row" key={event.id} onClick={() => onOpenEvent(event.id)}>
                    <div className={`timeline-dot ${event.anchor && !event.radarOpportunityId ? "anchor" : ""}${event.radarOpportunityId ? " radar-dot radar-" + (event.radarEventKind ?? "deadline") + " radar-status-" + (event.applicationStatus ?? "not_applied") : ""}`} />
                    <time>{eventTimeRangeForDay(event, day.date)}</time>
                    <div className="event-copy">
                      <strong>{event.title}</strong>
                      <p>{event.summary}</p>
                      <div className="event-meta">
                        {opportunityMilestone(event) && <><span className={"calendar-kind-tag kind-" + opportunityMilestone(event)}>{opportunityMilestoneLabels[opportunityMilestone(event)!]}</span><span className={"calendar-format-tag format-" + opportunityFormat(event)}>{opportunityFormatLabels[opportunityFormat(event)]}</span></>}
                        {event.confidence !== "high" && <span className="pending-chip">可能 · 待确认</span>}                        <span>{event.evidenceCount} 个来源</span>
                        {event.project && <span>{event.project}</span>}
                      </div>
                    </div>
                    <ChevronRight size={17} />
                  </button>
                ))}
              </div>
            </section>
            {day.pendingCount > 0 && (
              <div className="pending-group"><CircleHelp size={16} /> 待确认 {day.pendingCount} 条</div>
            )}
          </>
        )}
      </div>
      <footer className="panel-footer">
        <button className="primary-button" onClick={onCapture}><Plus size={17} /> 快速补记</button>
        {day.events.length > 0 && <button className="danger-button" onClick={() => onDeleteDay(day.date)}><Trash2 size={16} /> 删除当天</button>}
      </footer>
    </aside>
  );
}
