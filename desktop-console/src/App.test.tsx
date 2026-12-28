import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import App from "./App";
import { resetPreviewStore } from "./lib/previewStore";
import { STUDY_KEY } from "./lib/studyPlan";

describe("AURA Workspace", () => {
  beforeEach(() => {
    localStorage.clear();
    resetPreviewStore();
    localStorage.setItem("timeline-onboarded", "1");
  });

  it("opens with the calendar as the primary surface and unified AURA brand", async () => {
    render(<App />);
    expect(await screen.findByRole("grid")).toBeInTheDocument();
    expect(screen.getByText("AURA")).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: /日详情/ })).not.toBeInTheDocument();
    expect(screen.getByText("仅桌面端")).toBeInTheDocument();
  });

  it("opens the unified knowledge workspace and creates memories & projects in browser preview mode", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("grid");
    await user.click(screen.getByRole("button", { name: /打开记忆库、项目图谱/ }));
    expect(await screen.findByText("个人记忆库")).toBeInTheDocument();

    // Create a memory in preview mode without failing with desktop_required
    await user.click(screen.getAllByRole("button", { name: /新建记忆/ })[0]);
    await user.type(screen.getByPlaceholderText("用一句话概括这条记忆"), "测试偏好记忆");
    await user.type(screen.getByPlaceholderText(/记录事实、结论/), "习惯先制定计划再执行开发。");
    await user.click(screen.getByRole("button", { name: /保存记忆/ }));
    expect((await screen.findAllByText("测试偏好记忆")).length).toBeGreaterThan(0);

    // Switch to Project Graph tab and create a project
    await user.click(screen.getByRole("tab", { name: /项目图谱/ }));
    await user.click(screen.getAllByRole("button", { name: /新建项目/ })[0]);
    await user.type(screen.getByPlaceholderText("例如 AURA-X5"), "AURA 升级计划");
    await user.click(screen.getByRole("button", { name: "创建项目" }));
    expect((await screen.findAllByText("AURA 升级计划")).length).toBeGreaterThan(0);
  });

  it("syncs calendar month/day grid immediately when creating a schedule for another date", async () => {
    const user = userEvent.setup();
    render(<App />);
    const grid = await screen.findByRole("grid");
    const todayCell = grid.querySelector(".today")!;
    const todayIso = todayCell.getAttribute("data-date")!;
    const otherCell = Array.from(grid.querySelectorAll<HTMLButtonElement>(".calendar-cell:not(.outside)"))
      .find((el) => el.getAttribute("data-date") !== todayIso)!;
    const otherIso = otherCell.getAttribute("data-date")!;

    // Select today first, then create a schedule targeting another date in the same month.
    await user.click(todayCell);
    expect(await screen.findByRole("complementary", { name: /日详情/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /新建日程/ }));
    const dialog = screen.getByRole("dialog");
    const dateInput = within(dialog).getByLabelText("日期");
    await user.clear(dateInput);
    await user.type(dateInput, otherIso);
    const timeInput = within(dialog).getByLabelText("开始时间");
    await user.clear(timeInput);
    await user.type(timeInput, "15:30");
    await user.type(within(dialog).getByLabelText("日程标题"), "跨日同步测试会议");
    await user.click(within(dialog).getByRole("button", { name: /保存日程/ }));

    // Both the main month grid cell and the right-hand DayPanel must reflect the newly saved schedule.
    expect(await within(grid).findByText("跨日同步测试会议")).toBeInTheDocument();
    expect(await screen.findByText("跨日同步测试会议", { selector: ".event-row strong" })).toBeInTheDocument();
  });

  it("opens day details only after a date is selected and switches calendar views", async () => {
    const user = userEvent.setup();
    render(<App />);
    expect(await screen.findByRole("grid")).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: /日详情/ })).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("gridcell")[0]);
    expect(await screen.findByRole("complementary", { name: /日详情/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "周" }));
    expect(screen.getByRole("grid")).toHaveClass("week-grid");
    await user.click(screen.getByRole("button", { name: "日" }));
    expect(screen.getByRole("grid")).toHaveClass("day-grid");
    expect(screen.getAllByRole("gridcell")).toHaveLength(1);
  });

  it("moves by the selected period and resets the cursor with Today", async () => {
    const user = userEvent.setup();
    render(<App />);
    const grid = await screen.findByRole("grid");
    const today = grid.querySelector(".today")!.getAttribute("data-date");
    await user.click(screen.getByRole("button", { name: "日" }));
    await user.click(screen.getByRole("button", { name: "下一天" }));
    expect(screen.getByRole("gridcell").getAttribute("data-date")).not.toEqual(today);
    await user.click(screen.getByRole("button", { name: "今天" }));
    expect(screen.getByRole("gridcell")).toHaveAttribute("data-date", today);
    await user.click(screen.getByRole("button", { name: "周" }));
    await user.click(screen.getByRole("button", { name: "下周" }));
    expect(screen.getAllByRole("gridcell")).toHaveLength(7);
    expect(grid.querySelector(".today")).toBeNull();
  });

  it("filters memories while keeping the original day intact", async () => {
    const user = userEvent.setup();
    render(<App />);
    const grid = await screen.findByRole("grid");
    const toggle = screen.getByRole("button", { name: "时间记忆" });
    await user.click(toggle);
    expect(within(grid).queryByText("完成交互壁纸原型")).toBeNull();
    await user.click(grid.querySelector(".today")!);
    expect(await screen.findByText("完成交互壁纸原型", { selector: ".event-row strong" })).toBeVisible();
  });

  it("opens the in-app browser beside the calendar and supports resizing", async () => {
    const user = userEvent.setup();
    render(<App />);
    expect(await screen.findByRole("grid")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "打开内置浏览器" }));
    expect(screen.getByRole("grid")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "内置浏览器" })).toBeInTheDocument();
    expect(document.querySelector(".content-layout")).toHaveClass("browser-open");

    const splitter = screen.getByRole("separator", { name: "调整浏览器宽度" });
    expect(splitter).toHaveAttribute("aria-valuenow", "62");
    splitter.focus();
    await user.keyboard("{ArrowLeft}");
    expect(splitter).toHaveAttribute("aria-valuenow", "64");

    await user.click(screen.getByRole("button", { name: "展开浏览器" }));
    expect(screen.queryByRole("separator", { name: "调整浏览器宽度" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "恢复分栏浏览" }));
    expect(screen.getByRole("separator", { name: "调整浏览器宽度" })).toBeInTheDocument();
    await user.click(within(screen.getByRole("region", { name: "内置浏览器" })).getByRole("button", { name: "返回日历" }));
    expect(screen.queryByRole("region", { name: "内置浏览器" })).not.toBeInTheDocument();
  });

  it("routes ordinary external links into the in-app browser without navigating the calendar", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("grid");

    const originalLocation = window.location.href;
    const anchor = document.createElement("a");
    anchor.href = "https://example.com/docs";
    anchor.textContent = "Open external documentation";
    document.body.append(anchor);

    await user.click(anchor);

    expect(await screen.findByRole("region", { name: "内置浏览器" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "网址或搜索内容" })).toHaveValue("https://example.com/docs");
    expect(window.location.href).toBe(originalLocation);
    anchor.remove();
  });

  it("opens generic goal planning, applies a template and persists daily task completion", async () => {
    const user = userEvent.setup();
    localStorage.removeItem(STUDY_KEY);
    render(<App />);
    await screen.findByRole("grid");

    await user.click(screen.getByRole("button", { name: "打开个人目标与每日计划" }));
    const goalsPage = screen.getByRole("region", { name: "目标与计划" });
    expect(within(goalsPage).getByText("创建你的第一个目标计划")).toBeInTheDocument();

    await user.click(within(goalsPage).getByRole("button", { name: /项目研发冲刺/ }));
    const item = within(goalsPage).getByRole("checkbox", { name: /梳理今日核心目标/ });
    await user.click(item);
    expect(item).toBeChecked();

    const stored = JSON.parse(localStorage.getItem(STUDY_KEY)!);
    expect(stored.goals).toHaveLength(1);
    expect(Object.values(stored.completed)).toContain(true);
    // Navigating directly back to calendar works without any modal close barrier
    await user.click(screen.getByRole("button", { name: "时间日历" }));
    expect(await screen.findByRole("grid")).toBeInTheDocument();
  });

  it("opens search from the sidebar and runs semantic search on explicit action", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("grid");
    await user.click(screen.getByRole("button", { name: /搜索记忆/ }));
    expect(screen.getByPlaceholderText(/搜索日期/)).toHaveFocus();
    await user.type(screen.getByPlaceholderText(/搜索日期/), "想不起关键词的工作");
    await user.click(screen.getByRole("button", { name: /AI 语义查找/ }));
    expect(await within(screen.getByRole("dialog")).findByText("确定日历是第一界面")).toBeInTheDocument();
  });
});
