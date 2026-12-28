import { useEffect, useRef, useState } from "react";
import { Moon, Star } from "lucide-react";
import { buildCalendar, parseIsoDate } from "../lib/calendar";
import type { DayRecord, TimelineEvent } from "../types";
import { opportunityMilestone as radarKind, opportunityFormat, opportunityFormatLabels as formatLabels, opportunityMilestoneLabels as dateLabels } from "../lib/calendarOpportunity";
import "./calendarRadar.css";

export type CalendarViewMode = "month" | "week" | "day";

export interface CalendarGridProps {
  year: number;
  month: number;
  days: DayRecord[];
  today: string;
  selectedDate: string | null;
  focusDate?: string;
  viewMode?: CalendarViewMode;
  onSelect: (date: string) => void;
  onOpenOpportunity?: (id: string) => void;
}

const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

const dateKinds = ["registration_start", "deadline", "waiting", "accepted"] as const;



const categories = {
  memory: "时间记忆", schedule: "日程", anchor: "关键节点",
  registration_start: "报名开始", deadline: "报名截止", waiting: "结果公布", accepted: "已入选",
};
type Category = keyof typeof categories;
function category(event: TimelineEvent): Category {
  return radarKind(event) ?? (event.anchor === "日程" ? "schedule" : event.anchor ? "anchor" : "memory");
}

const lunar = new Intl.DateTimeFormat("zh-CN-u-ca-chinese", {month: "long", day: "numeric"});
const digits = "一二三四五六七八九十";
function lunarLabel(date: string) {
  if (lunar.resolvedOptions().calendar !== "chinese") return "";
  const parts = lunar.formatToParts(parseIsoDate(date));
  const day = Number(parts.find(p => p.type === "day")?.value);
  if (day === 1) return parts.find(p => p.type === "month")?.value;
  if (day === 20 || day === 30) return day === 20 ? "二十" : "三十";
  return (day <= 10 ? "初" : day < 20 ? "十" : "廿") + digits[(day - 1) % 10];
}

export function CalendarGrid({
  year,
  month,
  days,
  today,
  selectedDate,
  focusDate,
  viewMode = "month",
  onSelect,
  onOpenOpportunity,
}: CalendarGridProps) {
  const [hidden, setHidden] = useState<Category[]>([]);
  const [showLunar, setShowLunar] = useState(() => localStorage.getItem("aura.lunar") !== "off");
  const gridRef = useRef<HTMLDivElement | null>(null);
  const [monthMaxVisible, setMonthMaxVisible] = useState(4);
  const cells = buildCalendar(year, month, days);
  const anchorDate = focusDate ?? selectedDate;
  const selectedIndex = cells.findIndex((cell) => cell.date === anchorDate);
  const weekStart = selectedIndex >= 0 ? Math.floor(selectedIndex / 7) * 7 : 0;
  const monthRows = cells.slice(35).some(cell => cell.inMonth) ? 6 : cells.slice(28, 35).some(cell => cell.inMonth) ? 5 : 4;

  useEffect(() => {
    if (viewMode !== "month") return;
    const node = gridRef.current;
    if (!node) return;
    const measure = () => {
      const gridHeight = node.clientHeight;
      if (!gridHeight) {
        setMonthMaxVisible(4);
        return;
      }
      const cellHeight = gridHeight / Math.max(monthRows, 1);
      if (cellHeight >= 132) setMonthMaxVisible(4);
      else if (cellHeight >= 104) setMonthMaxVisible(3);
      else if (cellHeight >= 78) setMonthMaxVisible(2);
      else if (cellHeight >= 52) setMonthMaxVisible(1);
      else setMonthMaxVisible(0);
    };
    measure();
    if (typeof ResizeObserver === "function") {
      const ro = new ResizeObserver(measure);
      ro.observe(node);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [viewMode, monthRows]);

  const visibleCells = viewMode === "month"
    ? cells.slice(0, monthRows * 7)
    : viewMode === "week"
      ? cells.slice(weekStart, weekStart + 7)
      : cells.filter((cell) => cell.date === anchorDate);

  return (
    <>
      {viewMode !== "day" && (
        <div className="weekday-row">
          {weekdays.map((weekday) => <span key={weekday}>{weekday}</span>)}
        </div>
      )}
      <div
        ref={gridRef}
        className={`calendar-grid ${viewMode}-grid`}
        role="grid"
        style={viewMode === "month" ? { gridTemplateRows: `repeat(${monthRows}, minmax(0, 1fr))` } : undefined}
        aria-label={viewMode === "month" ? `${year}年${month}月` : viewMode === "week" ? `${anchorDate ?? "当前日期"}所在周` : `${anchorDate ?? "当前日期"}日视图`}
      >
        {visibleCells.map((cell) => {
          const allEvents = (cell.record?.events ?? []).filter(event =>
            !hidden.includes(category(event)) && event.applicationStatus !== "rejected" && (event.project !== "赛事计划" || !!radarKind(event)) && (event.confidence !== "low" || !!radarKind(event)));
          const radarEvents = allEvents.filter(event => !!radarKind(event)).sort((a,b) => ({offline:0,hybrid:1,online:2,unknown:3}[opportunityFormat(a)] - {offline:0,hybrid:1,online:2,unknown:3}[opportunityFormat(b)]));
          const kinds = dateKinds.filter(kind => radarEvents.some(event => radarKind(event) === kind));
          const orderedEvents = [...radarEvents, ...allEvents.filter(event => !radarKind(event))];
          const events = viewMode === "month" ? orderedEvents.slice(0, monthMaxVisible) : orderedEvents;
          const radarDescription = kinds.map(kind => dateLabels[kind]).join("、");
          const formatCounts = ([
            ["offline", "线下"], ["online", "线上"], ["hybrid", "混合"], ["unknown", "待核实"],
          ] as const).map(([format, label]) => ({label, count: radarEvents.filter(event => opportunityFormat(event) === format).length})).filter(item => item.count > 0);
          const hiddenCount = Math.max(0, allEvents.length - events.length);
          const anchor = events.find((event) => category(event) === "anchor");
          const isToday = cell.date === today;
          return (
            <button
              key={cell.date}
              className={`calendar-cell${cell.inMonth ? "" : " outside"}${isToday ? " today" : ""}${selectedDate === cell.date ? " selected" : ""}${viewMode === "day" ? " day-focus-cell" : ""}${kinds.length ? " calendar-radar-day" : ""}${kinds.length === 1 ? " calendar-radar-" + kinds[0] : ""}`}
              onClick={() => onSelect(cell.date)}
              role="gridcell"
              aria-current={isToday ? "date" : undefined}
              aria-selected={selectedDate === cell.date}
              aria-label={`${cell.date}，${allEvents.length}个事件${anchor ? "，1个关键节点" : ""}${radarDescription ? "，" + radarDescription : ""}`}
              data-date={cell.date}
            >
              <span className="calendar-date-heading">
                <span className="date-number">{cell.day}</span>
                {allEvents.length > 1 && <small className="event-total">{allEvents.length} 条</small>}
                {showLunar && <span className="lunar">{lunarLabel(cell.date)}</span>}
                {kinds.length > 0 && <span className="calendar-radar-markers" title={radarDescription} aria-label={radarDescription}>
                  {kinds.map(kind => <i key={kind} className={"calendar-radar-marker marker-" + kind} />)}
                </span>}
              </span>
              {radarEvents.length > 0 && <span className="calendar-format-counts" aria-label={formatCounts.map(item => `${item.label}${item.count}场`).join("、")}>{formatCounts.map(item => `${item.label} ${item.count}`).join(" · ")}</span>}
              <div className="cell-events">
                {events.map((event, index) => {
                  const kind = radarKind(event);
                  const format = opportunityFormat(event);
                  const title = kind ? event.title.replace(/^(报名开始|报名截止|结果公布|等待结果|已入选)\s*[·：:]\s*/, "") : event.title;
                  return (
                    <span key={event.id} className={`entry cat-${category(event)} ${category(event) === "anchor" ? "anchor-event" : ""}${index > 0 ? " secondary-event" : ""}${kind ? " calendar-radar-event event-" + kind : ""}`}
                      onClick={event.radarOpportunityId && onOpenOpportunity ? e => { e.stopPropagation(); onOpenOpportunity(event.radarOpportunityId!); } : undefined}
                      title={kind ? dateLabels[kind] + " · " + formatLabels[format] + " · " + title : event.title}>
                      {viewMode !== "month" && <time>{event.start}</time>}
                      {category(event) === "anchor" && <Star size={11} fill="currentColor" />}
                      {kind && <span className={"calendar-kind-tag kind-" + kind}>{dateLabels[kind]}</span>}
                      {kind && <span className={"calendar-format-tag format-" + format}>{formatLabels[format]}</span>}
                      <span className="calendar-event-title">{title}</span>
                    </span>
                  );
                })}
                {hiddenCount > 0 && <span className="calendar-more-events">另有 {hiddenCount} 条</span>}
              </div>
              {viewMode === "day" && !events.length && <p className="day-focus-summary">
                {hidden.length ? "当前筛选下没有记录" : "这一天暂无记录，点击查看详情或补记。"}
              </p>}
              {viewMode === "day" && !hidden.length && cell.record?.summary && (
                <p className="day-focus-summary">{cell.record.summary}</p>
              )}
            </button>
          );
        })}
      </div>
      <footer className="calendar-legend" aria-label="日历显示选项">
        {(Object.keys(categories) as Category[]).map(key =>
          <button key={key} className={"cat-" + key} aria-pressed={!hidden.includes(key)}
            title={(hidden.includes(key) ? "显示" : "隐藏") + categories[key]}
            onClick={() => setHidden(prev => prev.includes(key) ? prev.filter(k => k !== key) : [...prev, key])}>
            {key === "anchor" ? <Star size={12} fill="currentColor"/> : <i/>}{categories[key]}
          </button>)}
        <button aria-pressed={showLunar} className="lunar-toggle" onClick={() => {
          setShowLunar(!showLunar);
          localStorage.setItem("aura.lunar", showLunar ? "off" : "on");
        }}><Moon size={13}/>农历</button>
      </footer>
    </>
  );
}

export function Density({ value }: { value: number }) {
  return (
    <span className="density" aria-hidden="true">
      {[1, 2, 3].map((level) => <i key={level} className={level <= value ? "active" : ""} />)}
    </span>
  );
}
