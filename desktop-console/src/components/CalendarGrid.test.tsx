import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CalendarGrid } from "./CalendarGrid";
import type { DayRecord } from "../types";

const day: DayRecord = {
  date: "2026-11-18",
  summary: "完成工作",
  density: 1,
  highlights: [],
  events: [{
    id: "event-1",
    date: "2026-11-18",
    title: "完成事件",
    summary: "摘要",
    start: "09:00",
    confidence: "high",
    importance: 60,
    manual: false,
    evidenceCount: 0,
    evidenceTypes: [],
  }],
  pendingCount: 0,
};

describe("CalendarGrid", () => {
  it("renders the selected date and forwards calendar selection", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(
      <CalendarGrid
        year={2026}
        month={11}
        days={[day]}
        today="2026-11-18"
        selectedDate="2026-11-18"
        onSelect={onSelect}
      />,
    );

    const cell = screen.getByRole("gridcell", { name: /2026-11-18/ });
    expect(cell).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("完成事件")).toBeInTheDocument();
    await user.click(cell);
    expect(onSelect).toHaveBeenCalledWith("2026-11-18");
  });

  it("colors dates and keeps radar milestones visible ahead of ordinary events", () => {
    const common = day.events[0];
    const deadline = {...common, id:"deadline", title:"报名截止 · 机器人赛", radarOpportunityId:"r1", radarEventKind:"deadline" as const, deliveryFormat:"offline" as const};
    const result = {...common, id:"result", title:"结果公布 · AI赛", radarOpportunityId:"r2", radarEventKind:"result_date" as const, deliveryFormat:"online" as const, applicationStatus:"applied_pending" as const};
    const archived = {...deadline, id:"archived", title:"未入选赛事", applicationStatus:"rejected" as const};
    const busy = {...day, events:[common, {...common,id:"normal2"}, {...common,id:"normal3"}, deadline, result, archived]};
    const next = {...day,date:"2026-11-19",events:[{...deadline,date:"2026-11-19"}]};
    render(<CalendarGrid year={2026} month={11} days={[busy,next]} today="2026-11-18" selectedDate="2026-11-18" onSelect={vi.fn()} />);
    const mixed = screen.getByRole("gridcell", {name:/2026-11-18/});
    expect(mixed).toHaveClass("calendar-radar-day");
    expect(mixed.querySelector(".marker-deadline")).toBeInTheDocument();
    expect(mixed.querySelector(".marker-waiting")).toBeInTheDocument();
    expect(mixed.querySelector(".format-offline")).toHaveTextContent("线下");
    expect(mixed.querySelector(".format-online")).toHaveTextContent("线上");
    expect(mixed).toHaveTextContent("另有 1 条");
    expect(screen.queryByText("未入选赛事")).not.toBeInTheDocument();
    expect(screen.getByRole("gridcell",{name:/2026-11-19/})).toHaveClass("calendar-radar-deadline");
  });

  it("opens the linked opportunity directly from the calendar", async () => {
    const user = userEvent.setup();
    const onOpenOpportunity = vi.fn();
    const onSelect = vi.fn();
    const event = {...day.events[0], title:"关联机器人活动", radarOpportunityId:"radar-1", radarEventKind:"deadline" as const};
    render(<CalendarGrid year={2026} month={11} days={[{...day,events:[event]}]} today="2026-11-18" selectedDate={null} onSelect={onSelect} onOpenOpportunity={onOpenOpportunity}/>);
    await user.click(screen.getByText("关联机器人活动"));
    expect(onOpenOpportunity).toHaveBeenCalledWith("radar-1");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("labels legacy competition formats and hides non-action dates", () => {
    const base = day.events[0];
    const oldEvents = [
      {...base, id:"old-offline", project:"赛事计划", anchor:"报名截止", title:"机器人赛报名截止", summary:"深圳线下硬件黑客松"},
      {...base, id:"old-online", project:"赛事计划", anchor:"报名截止", title:"AI赛报名截止", summary:"全球线上黑客松"},
      {...base, id:"old-opening", project:"赛事计划", anchor:"开营", title:"机器人赛开营"},
      {...base, id:"old-unknown", project:"赛事计划", anchor:"报名截止", title:"赛事报名截止", summary:"线上报名"},
    ];
    render(<CalendarGrid year={2026} month={11} days={[{...day, events:oldEvents}]} today="2026-11-18" selectedDate={null} onSelect={vi.fn()} />);
    const cell = screen.getByRole("gridcell", {name:/2026-11-18/});
    expect(cell.querySelector(".format-offline")).toHaveTextContent("线下");
    expect(cell.querySelector(".format-online")).toHaveTextContent("线上");
    expect(cell.querySelector(".format-unknown")).toHaveTextContent("待核实");
    expect(cell).not.toHaveTextContent("机器人赛开营");
  });

  it("shows only the selected week in week view", () => {
    render(
      <CalendarGrid
        year={2026}
        month={11}
        days={[day]}
        today="2026-11-18"
        selectedDate="2026-11-18"
        viewMode="week"
        onSelect={vi.fn()}
      />,
    );

    expect(screen.getByRole("grid")).toHaveClass("week-grid");
    expect(screen.getAllByRole("gridcell")).toHaveLength(7);
    expect(screen.getByText("完成事件")).toBeInTheDocument();
  });

  it("focuses one day and shows its summary in day view", () => {
    render(
      <CalendarGrid
        year={2026}
        month={11}
        days={[day]}
        today="2026-11-18"
        selectedDate="2026-11-18"
        viewMode="day"
        onSelect={vi.fn()}
      />,
    );

    expect(screen.getByRole("grid")).toHaveClass("day-grid");
    expect(screen.getAllByRole("gridcell")).toHaveLength(1);
    expect(screen.getByText("完成工作")).toBeInTheDocument();
  });
});
