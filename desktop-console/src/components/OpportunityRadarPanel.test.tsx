import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { OpportunityRadarPanel } from "./OpportunityRadarPanel";
import type { RadarOpportunity } from "../types";

const apiMocks = vi.hoisted(() => ({
  listRadarOpportunities: vi.fn(),
  getRadarOpportunity: vi.fn(),
  updateRadarOpportunityDate: vi.fn(),
  listRadarCatalogLeads: vi.fn(),
  getRadarDiagnostics: vi.fn(),
  startRadarScan: vi.fn(),
  syncRadarOpportunity: vi.fn(),
  updateRadarApplicationStatus: vi.fn(),
}));

vi.mock("../lib/api", () => ({ api: apiMocks }));

const offlineOpportunity: RadarOpportunity = {
  id: "robotics-001",
  title: "深圳机器人挑战赛",
  summary: "面向真实机器人应用的线下挑战赛。",
  category: "机器人赛事",
  organizer: "深圳主办方",
  geography: "深圳",
  eventLocation: "深圳",
  shenzhenStatus: "yes",
  deliveryFormat: "offline",
  registrationStart: "2026-11-20",  deadline: "2026-12-10",
  resultDate: "2026-12-25",
  deadlineStatus: "open",
  eligibility: "开放报名",
  benefits: "项目曝光与产业对接",
  confidence: "high",
  tags: ["机器人"],
  evidenceUrl: "https://example.com/robotics",
  evidenceSnippet: "官方公告",
  reviewStatus: "pending",
  applicationStatus: "not_applied",
  sourceName: "官方来源",
  sourceTrustLevel: "official",
  participationFit: "mainland",
  eventStatus: "upcoming",
  calendarSynced: false,
  sourceCount: 1,
  sources: [{ sourceId: "official", name: "官方来源", url: "https://example.com/robotics", title: "官方公告", trustLevel: "official", lastSeenAt: "2026-11-29T00:00:00Z", evidenceSnippet: "官方公告" }],
  valueScore: 62,
  priorityScore: 62,
  valueLevel: "high",
  valueLabel: "高价值",
  valueReasons: ["领域匹配：机器人与具身智能", "实际收益信号：奖金或资金支持"],
  shortSummary: "面向真实机器人应用的线下挑战赛。",
  qualityScore: 88,
  qualityLevel: "complete",
  qualityLabel: "资料完整",
  qualityReasons: ["来源类型：官方来源（25分）", "报名截止日期已提取（+10分）"],
  hardwareExhibitionStatus: "yes",
  hardwareExhibitionEvidence: "允许参赛团队携带机器人",
  lifecycleStatus: "registration_open",
  lifecycleLabel: "报名进行中",
};

const onlineOpportunity: RadarOpportunity = {
  ...offlineOpportunity,
  id: "robotics-002",
  title: "线上 AI 挑战赛",
  geography: "线上活动（无实体举办地）",
  eventLocation: "",
  shenzhenStatus: "not_applicable",
  deliveryFormat: "online",
  deadline: "2026-12-18",
  valueScore: 58,
  priorityScore: 58,
  valueLevel: "strong",
  valueLabel: "值得优先关注",
};
describe("OpportunityRadarPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.listRadarOpportunities.mockResolvedValue([onlineOpportunity, offlineOpportunity]);
    apiMocks.getRadarOpportunity.mockResolvedValue(offlineOpportunity);
    apiMocks.updateRadarOpportunityDate.mockResolvedValue([]);
    apiMocks.listRadarCatalogLeads.mockResolvedValue([]);
    apiMocks.getRadarDiagnostics.mockResolvedValue({
      generatedAt: "2026-11-30T12:00:00Z",
      staleAfterMinutes: 720,
      summary: {
        totalSources: 67, enabledSources: 61, disabledSources: 6,
        healthySources: 61, failedSources: 0, staleSources: 0, neverScannedSources: 0,
        totalDiscoveries: 192, uniqueOpportunities: 66, unresolvedCatalogLeads: 8,
      },
      scheduler: { enabled: true, intervalMinutes: 360, status: "waiting", nextRunAt: "2026-11-30T18:00:00Z" },
      latestScan: {
        id: "scan-001", status: "completed", startedAt: "2026-11-30T11:50:00Z", finishedAt: "2026-11-30T12:00:00Z",
        sourceCount: 61, discoveryCount: 192, opportunityCount: 66, errorCount: 0, errors: [],
      },
      attentionSources: [],
      topSources: [],
    });
    apiMocks.startRadarScan.mockResolvedValue({ scan_id: "scan-001", status: "queued" });
    apiMocks.syncRadarOpportunity.mockResolvedValue([]);
    apiMocks.updateRadarApplicationStatus.mockResolvedValue([]);
  });

  it("opens shared activity detail and jumps to the actual calendar date", async () => {
    const user = userEvent.setup();
    const onCalendar = vi.fn();
    const onCalendarUpdated = vi.fn().mockResolvedValue(undefined);
    apiMocks.syncRadarOpportunity.mockResolvedValue([{ date: "2026-12-10" }]);
    render(<OpportunityRadarPanel onCalendarUpdated={onCalendarUpdated} onOpenLink={vi.fn()} onCalendar={onCalendar} />);
    await user.click(await screen.findByRole("button", {name: offlineOpportunity.title}));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("项目曝光与产业对接");
    expect(apiMocks.getRadarOpportunity).toHaveBeenCalledWith(offlineOpportunity.id);
    await user.click(screen.getAllByRole("button", {name: "更正日期"})[0]);
    expect(screen.getByRole("button", {name: "确认保存"})).toBeInTheDocument();
    await user.click(screen.getByRole("button", {name: "确认保存"}));
    await waitFor(() => expect(apiMocks.updateRadarOpportunityDate).toHaveBeenCalledWith(offlineOpportunity.id, "registration_start", "2026-11-20"));
    await user.click(screen.getAllByRole("button", {name: "加入日历"}).at(-1)!);
    await waitFor(() => expect(onCalendar).toHaveBeenCalledWith("2026-12-10"));
    expect(onCalendarUpdated).toHaveBeenCalled();
  });

  it("shows unverified leads only on demand without calendar sync", async () => {
    const user = userEvent.setup();
    apiMocks.listRadarCatalogLeads.mockResolvedValue([{id:"lead-1",title:"未核实硬件黑客松",url:"https://example.com/lead",source_name:"活动目录",publisher_url:"https://example.com/apply",reason:"官方页面待核实",fetched_at:"2026-11-30"}]);
    const open = vi.fn();
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn()} onOpenLink={open}/>);
    await screen.findByRole("heading",{name:offlineOpportunity.title});
    expect(apiMocks.listRadarCatalogLeads).not.toHaveBeenCalled();
    await user.click(screen.getByRole("checkbox",{name:"发现线索"}));
    await screen.findByText("未核实硬件黑客松");
    await user.click(screen.getByRole("button",{name:"报名来源"}));
    expect(open).toHaveBeenCalledWith("https://example.com/apply");
    expect(apiMocks.syncRadarOpportunity).not.toHaveBeenCalled();
    await user.click(screen.getByRole("checkbox",{name:"发现线索"}));
    expect(screen.queryByText("未核实硬件黑客松")).not.toBeInTheDocument();
  });

  it("shows an explainable commercial-value score rather than a document-completeness score", async () => {
    const user = userEvent.setup();
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", { name: offlineOpportunity.title });
    const summaries = screen.getAllByText("高价值 · 62/100");
    expect(summaries.length).toBeGreaterThan(0);
    await user.click(summaries[0]);
    expect(screen.getAllByText("实际收益信号：奖金或资金支持").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/不是获奖或入选保证/).length).toBeGreaterThan(0);
  });

  it("defaults to high-priority opportunities and reveals all effective opportunities on request", async () => {
    const user = userEvent.setup();
    const lowValue: RadarOpportunity = { ...onlineOpportunity, id: "robotics-003", title: "普通编程活动", valueScore: 32, priorityScore: 32, valueLevel: "low", valueLabel: "低优先级" };
    apiMocks.listRadarOpportunities.mockResolvedValue([offlineOpportunity, onlineOpportunity, lowValue]);
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", { name: offlineOpportunity.title });
    expect(screen.queryByRole("heading", { name: lowValue.title })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /全部有效/ }));
    expect(await screen.findByRole("heading", { name: lowValue.title })).toBeInTheDocument();
  });

  it("prioritizes offline opportunities and filters by participation format", async () => {
    const user = userEvent.setup();
    render(
      <OpportunityRadarPanel
        onCalendarUpdated={vi.fn().mockResolvedValue(undefined)}
        onOpenLink={vi.fn()}
      />,
    );

    const offlineTitle = await screen.findByRole("heading", { name: "深圳机器人挑战赛" });
    const onlineTitle = screen.getByRole("heading", { name: "线上 AI 挑战赛" });
    expect(offlineTitle.compareDocumentPosition(onlineTitle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    await user.click(screen.getByRole("button", { name: /线下/ }));
    expect(screen.getByRole("heading", { name: "深圳机器人挑战赛" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "线上 AI 挑战赛" })).not.toBeInTheDocument();
  });

  it("shows local and hardware fit and keeps rejected opportunities archived by default", async () => {
    const user = userEvent.setup();
    apiMocks.listRadarOpportunities.mockResolvedValue([
      {...offlineOpportunity, summary: "允许携带硬件现场展示", calendarSynced: true},
      {...onlineOpportunity, applicationStatus: "rejected"},
    ]);
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", {name: offlineOpportunity.title});
    expect(screen.getByText("地点：深圳")).toBeInTheDocument();
    expect(screen.getByText("支持硬件/实物展示")).toBeInTheDocument();
    expect(screen.getAllByText("报名进行中").length).toBeGreaterThan(0);
    expect(screen.queryByRole("heading", {name: onlineOpportunity.title})).not.toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", {name: "含归档"}));
    expect(screen.getByRole("heading", {name: onlineOpportunity.title})).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", {name: "已加入日历"}));
    expect(screen.queryByRole("heading", {name: onlineOpportunity.title})).not.toBeInTheDocument();
  });

  it("does not infer Shenzhen from a broad region and treats online venue as not applicable", async () => {
    apiMocks.listRadarOpportunities.mockResolvedValue([
      {...offlineOpportunity, id: "unknown-location", title: "全国机器人挑战赛", geography: "中国大陆", eventLocation: "", shenzhenStatus: "unknown"},
      {...offlineOpportunity, id: "hangzhou-event", title: "杭州机器人挑战赛", geography: "杭州", eventLocation: "杭州", shenzhenStatus: "no"},
      onlineOpportunity,
    ]);
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", {name: "全国机器人挑战赛"});
    expect(screen.getByText("地点：待核实")).toBeInTheDocument();
    expect(screen.getByText("地点：杭州")).toBeInTheDocument();
    expect(screen.getByText("地点：线上")).toBeInTheDocument();
    expect(screen.queryByText(/深圳：/)).not.toBeInTheDocument();
  });

  it("hides rejected source-only records unless archived items are requested", async () => {
    apiMocks.listRadarOpportunities.mockResolvedValue([
      offlineOpportunity,
      {...onlineOpportunity, id: "github-repo", title: "owner/robot-arm · GitHub Robotics", reviewStatus: "rejected"},
    ]);
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", {name: offlineOpportunity.title});
    expect(screen.queryByRole("heading", {name: "owner/robot-arm · GitHub Robotics"})).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", {name: "含归档"}));
    expect(screen.getByRole("heading", {name: "owner/robot-arm · GitHub Robotics"})).toBeInTheDocument();
  });

  it("shows the number of preserved sources for a merged opportunity", async () => {
    const twoSources = {...offlineOpportunity, sourceCount: 2, sources: [
      ...offlineOpportunity.sources,
      { sourceId: "platform", name: "赛事平台", url: "https://example.com/platform", title: "赛事平台公告", trustLevel: "trusted", lastSeenAt: "2026-11-29T01:00:00Z", evidenceSnippet: "赛事平台转载" },
    ]};
    apiMocks.listRadarOpportunities.mockResolvedValue([twoSources]);
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", {name: offlineOpportunity.title});
    expect(screen.getByText("多来源交叉验证 ×2")).toBeInTheDocument();
    expect(screen.getByText("来源 2")).toBeInTheDocument();
  });

  it("shows compact source health and expandable scan diagnostics", async () => {
    const user = userEvent.setup();
    apiMocks.getRadarDiagnostics.mockResolvedValue({
      generatedAt: "2026-11-30T12:00:00Z",
      staleAfterMinutes: 720,
      summary: {
        totalSources: 67, enabledSources: 61, disabledSources: 6,
        healthySources: 45, failedSources: 2, staleSources: 1, neverScannedSources: 12, degradedSources: 1,
        totalDiscoveries: 192, uniqueOpportunities: 66, unresolvedCatalogLeads: 8,
      },
      scheduler: { enabled: true, intervalMinutes: 360, status: "partial", nextRunAt: "2026-11-30T18:00:00Z" },
      latestScan: {
        id: "scan-002", status: "partial", startedAt: "2026-11-30T11:50:00Z", finishedAt: "2026-11-30T12:00:00Z",
        sourceCount: 49, discoveryCount: 192, opportunityCount: 66, errorCount: 2,
        errors: [{ sourceId: "bad-source", source: "活动行深圳站", error: "HTTP 403" }],
      },
      attentionSources: [{
        id: "bad-source", name: "活动行深圳站", kind: "activityxing", region: "Shenzhen", trustLevel: "platform",
        status: "degraded", lastScannedAt: "2026-11-30T12:00:00Z", lastError: "",
        recentAttempts: 10, recentSuccessRate: 60, lastSuccessAt: "2026-11-30T10:00:00Z",
        discoveryCount: 3, opportunityCount: 1, catalogLeadCount: 0,
      }],
      topSources: [],
    });
    render(<OpportunityRadarPanel onCalendarUpdated={vi.fn().mockResolvedValue(undefined)} onOpenLink={vi.fn()} />);
    await screen.findByRole("heading", { name: offlineOpportunity.title });
    expect(screen.getByText("来源 61/67")).toBeInTheDocument();
    await user.click(screen.getByText("来源 61/67"));
    const sourceName = await screen.findByText("活动行深圳站");
    expect(sourceName).toBeInTheDocument();
    expect(sourceName.parentElement?.parentElement).toHaveTextContent(/近10次成功率 60%/);
    expect(screen.getByText(/近10次成功率 60%/)).toBeInTheDocument();
    expect(screen.getByText(/66 个机会/)).toBeInTheDocument();
  });

  it("uses background scanning without a manual scan button and syncs status changes", async () => {
    const user = userEvent.setup();    const onCalendarUpdated = vi.fn().mockResolvedValue(undefined);
    render(
      <OpportunityRadarPanel
        onCalendarUpdated={onCalendarUpdated}
        onOpenLink={vi.fn()}
      />,
    );

    await screen.findByRole("heading", { name: "深圳机器人挑战赛" });
    expect(screen.getByText("后台自动扫描")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "扫描更新" })).not.toBeInTheDocument();
    expect(apiMocks.startRadarScan).not.toHaveBeenCalled();

    await user.selectOptions(
      screen.getByRole("combobox", { name: "深圳机器人挑战赛报名状态" }),
      "applied_pending",
    );

    await waitFor(() => {
      expect(apiMocks.syncRadarOpportunity).toHaveBeenCalledWith(offlineOpportunity);
      expect(apiMocks.updateRadarApplicationStatus).toHaveBeenCalledWith("robotics-001", "applied_pending");
      expect(onCalendarUpdated).toHaveBeenCalled();
    });
    expect(await screen.findByText("状态已更新")).toBeInTheDocument();
  });
});
