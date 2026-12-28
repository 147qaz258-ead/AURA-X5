import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DayPanel } from "./DayPanel";
import type { DayRecord } from "../types";

const day: DayRecord = {
  date: "2026-11-18",
  summary: "完成了重要工作",
  density: 1,
  highlights: ["完成事件"],
  pendingCount: 0,
  events: [{
    id: "event-1",
    date: "2026-11-18",
    title: "完成事件",
    summary: "事件摘要",
    start: "09:00",
    end: "10:00",
    confidence: "high",
    importance: 70,
    manual: false,
    evidenceCount: 1,
    evidenceTypes: ["manual"],
  }],
};

describe("DayPanel", () => {
  it("renders the day timeline and forwards event selection", async () => {
    const user = userEvent.setup();
    const onOpenEvent = vi.fn();
    render(
      <DayPanel
        day={day}
        detailContent={null}
        onClose={vi.fn()}
        onOpenEvent={onOpenEvent}
        onCapture={vi.fn()}
        onDeleteDay={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { name: /11月18日/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /完成事件/ }));
    expect(onOpenEvent).toHaveBeenCalledWith("event-1");
  });

  it("renders the supplied detail content without taking ownership of its state", () => {
    render(
      <DayPanel
        day={day}
        detailContent={<div>独立事件详情</div>}
        onClose={vi.fn()}
        onOpenEvent={vi.fn()}
        onCapture={vi.fn()}
        onDeleteDay={vi.fn()}
      />,
    );
    expect(screen.getByText("独立事件详情")).toBeInTheDocument();
    expect(screen.queryByText("当天时间线")).not.toBeInTheDocument();
  });
});
