import { describe, expect, it } from "vitest";
import { buildCalendar, eventTimeRangeForDay, moveDay } from "./calendar";

describe("calendar helpers", () => {
  it("creates a six-week Monday-first grid", () => {
    const cells = buildCalendar(2026, 10, []);
    expect(cells).toHaveLength(42);
    expect(cells[0].date).toBe("2026-09-28");
    expect(cells[41].date).toBe("2026-11-08");
  });

  it("clips a UTC event spanning midnight to each local calendar day", () => {
    const event = {
      id: "overnight", date: "2026-10-05", title: "Overnight", summary: "Crosses midnight",
      start: "23:30", end: "00:30", startAtUtc: new Date(2026, 9, 5, 23, 30).toISOString(),
      endAtUtc: new Date(2026, 9, 6, 0, 30).toISOString(), confidence: "high" as const,
      importance: 50, manual: false, evidenceCount: 0, evidenceTypes: [],
    };
    expect(eventTimeRangeForDay(event, "2026-10-05")).toBe("23:30 – 24:00");
    expect(eventTimeRangeForDay(event, "2026-10-06")).toBe("00:00 – 00:30");
  });

  it("moves across month boundaries", () => {
    expect(moveDay("2026-10-01", -1)).toBe("2026-09-30");
    expect(moveDay("2026-10-31", 1)).toBe("2026-11-01");
  });
});

