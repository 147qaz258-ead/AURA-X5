import type { DayRecord, TimelineEvent } from "../types";

export interface CalendarCell {
  date: string;
  day: number;
  inMonth: boolean;
  record?: DayRecord;
}

export function isoDate(date: Date): string {
  const year = date.getFullYear();
  const month = `${date.getMonth() + 1}`.padStart(2, "0");
  const day = `${date.getDate()}`.padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function parseIsoDate(value: string): Date {
  const [year, month, day] = value.split("-").map(Number);
  return new Date(year, month - 1, day);
}

export function eventTimeRangeForDay(event: TimelineEvent, day: string): string {
  if (!event.startAtUtc) return event.start;
  const dayStart = parseIsoDate(day);
  const dayEnd = new Date(dayStart);
  dayEnd.setDate(dayEnd.getDate() + 1);
  const start = new Date(event.startAtUtc);
  const end = event.endAtUtc ? new Date(event.endAtUtc) : start;
  const clippedStart = start < dayStart ? dayStart : start;
  const clippedEnd = end > dayEnd ? dayEnd : end;
  const format = (value: Date) =>
    new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false }).format(value);
  const startLabel = start < dayStart ? "00:00" : format(clippedStart);
  const endLabel = end > dayEnd ? "24:00" : format(clippedEnd);
  return event.endAtUtc ? `${startLabel} – ${endLabel}` : startLabel;
}

export function buildCalendar(year: number, month: number, days: DayRecord[]): CalendarCell[] {
  const first = new Date(year, month - 1, 1);
  const mondayOffset = (first.getDay() + 6) % 7;
  const gridStart = new Date(year, month - 1, 1 - mondayOffset);
  const records = new Map(days.map((day) => [day.date, day]));
  return Array.from({ length: 42 }, (_, index) => {
    const date = new Date(gridStart);
    date.setDate(gridStart.getDate() + index);
    const key = isoDate(date);
    return {
      date: key,
      day: date.getDate(),
      inMonth: date.getMonth() === month - 1,
      record: records.get(key),
    };
  });
}

export function moveDay(value: string, amount: number): string {
  const date = parseIsoDate(value);
  date.setDate(date.getDate() + amount);
  return isoDate(date);
}

export function monthLabel(year: number, month: number): string {
  return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "long" }).format(
    new Date(year, month - 1, 1),
  );
}

export function fullDateLabel(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    month: "long",
    day: "numeric",
    weekday: "long",
  }).format(parseIsoDate(value));
}
