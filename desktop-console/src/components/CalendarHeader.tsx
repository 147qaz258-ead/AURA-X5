import { ChevronLeft, ChevronRight, Plus, SquarePen } from "lucide-react";
import { fullDateLabel, monthLabel, moveDay, parseIsoDate } from "../lib/calendar";
import type { CalendarViewMode } from "./CalendarGrid";

interface Props {
  focus: string;
  mode: CalendarViewMode;
  onChange: (mode: CalendarViewMode) => void;
  onNavigate: (offset: number) => void;
  onCapture: () => void;
  onSchedule: () => void;
}

const modes = { month: "月", week: "周", day: "日" } as const;
const monthName = new Intl.DateTimeFormat("en", {month: "long"});
const shortDate = new Intl.DateTimeFormat("zh-CN", {month: "numeric", day: "numeric"});

export function CalendarHeader({ focus, mode, onChange, onNavigate, onCapture, onSchedule }: Props) {
  const date = parseIsoDate(focus);
  const year = date.getFullYear();
  const month = date.getMonth() + 1;
  const monday = moveDay(focus, -((date.getDay() + 6) % 7));
  const unit = mode === "month" ? "个月" : mode === "day" ? "一天" : "周";
  return <header className="lake-header">
    <div className="period-heading" key={mode + focus}>
      <div>{monthName.format(date)}<i/>{year}</div>
      <h1 aria-label={mode === "month" ? monthLabel(year, month) : undefined}>
        {mode === "month" ? <>{month}<small>月</small></> :
          mode === "day" ? fullDateLabel(focus) :
          shortDate.format(parseIsoDate(monday)) + " – " + shortDate.format(parseIsoDate(moveDay(monday, 6)))}
      </h1>
    </div>
    <div className="calendar-tools">
      <div className="period-controls" role="group" aria-label="日期导航">
        <button aria-label={"上" + unit} onClick={() => onNavigate(-1)}><ChevronLeft size={17}/></button>
        <button onClick={() => onNavigate(0)}>今天</button>
        <button aria-label={"下" + unit} onClick={() => onNavigate(1)}><ChevronRight size={17}/></button>
      </div>
      <div className="view-switch" role="group" aria-label="日历视图">
        {(Object.keys(modes) as CalendarViewMode[]).map(key =>
          <button key={key} aria-pressed={mode === key} onClick={() => onChange(key)}>{modes[key]}</button>)}
      </div>
      <button className="capture-action" title="快速补记 (Ctrl N)" aria-label="快速补记" onClick={onCapture}>
        <SquarePen size={16}/><span>快速补记</span>
      </button>
      <button className="schedule-action" onClick={onSchedule}><Plus size={18}/>新建日程</button>
    </div>
  </header>;
}
