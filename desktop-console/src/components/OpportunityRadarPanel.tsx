import { useCallback, useEffect, useMemo, useState } from "react";
import { CalendarDays, Check, ExternalLink, LoaderCircle, RefreshCw, Search, X } from "lucide-react";
import { api } from "../lib/api";
import { isDesktopNative } from "../lib/runtime";
import { OpportunityDetail } from "./OpportunityDetail";
import type { ApplicationStatus, DeliveryFormat, RadarDiagnostics, RadarOpportunity } from "../types";

type FormatFilter = "all" | DeliveryFormat;

const formatLabels: Record<DeliveryFormat, string> = {
  offline: "线下",
  hybrid: "线上 + 线下",
  online: "纯线上",
  unknown: "形式待核实",
};

const categoryLabels: Record<string, string> = {
  competition: "科技竞赛", hackathon: "黑客松", industry_challenge: "企业/产业命题",
  incubation: "创业孵化", demo_day: "路演展示", expo: "展会", forum: "行业活动",
  media_call: "项目征集", internship: "招聘/实习", open_source: "开源活动", other: "其他",
};
const categoryLabel = (value: string) => categoryLabels[value] || value;
type ValueFilter = "priority" | "relevant" | "all";

function formatDate(value?: string) {
  if (!value) return "未公布";
  const parts = value.split("-");
  return parts.length === 3 ? parts[1] + "月" + parts[2] + "日" : value;
}

function formatClock(value?: string) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}
function schedulerLabel(status: string) {
  if (status === "scanning") return "扫描中";
  if (status === "disabled") return "自动扫描已关闭";
  if (status === "failed") return "上次扫描失败";
  if (status === "partial") return "上次扫描部分成功";
  return "自动扫描";
}
function sourceHealthLabel(status: string) {
  if (status === "failed") return "访问失败";
  if (status === "stale") return "扫描已过期";
  if (status === "never_scanned") return "尚未扫描";
  if (status === "degraded") return "近期成功率偏低";
  return status;
}

function shenzhenStatus(item: RadarOpportunity) {
  if (item.shenzhenStatus === "yes" || item.shenzhenStatus === "no" || item.shenzhenStatus === "not_applicable") return item.shenzhenStatus;
  if (item.deliveryFormat === "online") return "not_applicable";
  const location = item.eventLocation || item.geography;
  if (/深圳|shenzhen/i.test(location)) return "yes";
  if (location && !/待核实|全球|中国大陆|^中国$|^china$/i.test(location)) return "no";
  return "unknown";
}
function hardwareStatus(item: RadarOpportunity) {
  if (item.hardwareExhibitionStatus) return item.hardwareExhibitionStatus;
  const text = item.summary + " " + item.evidenceSnippet + " " + item.benefits;
  if (/不(?:可|允许|接受).{0,8}(?:携带|硬件|展位)|仅线上/.test(text) || item.deliveryFormat === "online") return "no";
  if (/(?:可|允许|支持).{0,8}(?:携带|携).{0,8}(?:硬件|实物|设备)|(?:硬件|实物|设备).{0,8}(?:展位|现场展示)/.test(text)) return "yes";
  return "unknown";
}
function OpportunityCard({
  opportunity,
  onSync,
  onStatusChange,
  onOpenLink,
  onOpenDetail,
}: {
  opportunity: RadarOpportunity;
  onOpenDetail: () => void;
  onSync: (opportunity: RadarOpportunity) => Promise<void>;
  onStatusChange: (opportunity: RadarOpportunity, status: ApplicationStatus) => Promise<void>;
  onOpenLink: (url: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const statusClass = "application-" + opportunity.applicationStatus;
  const changeStatus = async (status: ApplicationStatus) => {
    setBusy(true);
    setMessage("");
    try {
      await onStatusChange(opportunity, status);
      setMessage("状态已更新");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };
  const sync = async () => {
    setBusy(true);
    setMessage("");
    try {
      await onSync(opportunity);
      setMessage(opportunity.registrationStart || opportunity.deadline || opportunity.resultDate ? "已关联到日历" : "已关注，日期公布后同步到日历");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <article className={"opportunity-card " + statusClass}>
      <div className="opportunity-card-main">
        <div className="opportunity-card-heading">
          <div className="opportunity-card-title">
            <h3><button className="opportunity-title-button" onClick={onOpenDetail}>{opportunity.title}</button></h3>
            <div className="opportunity-card-meta">
              {opportunity.organizer && <span>{opportunity.organizer}</span>}
              {opportunity.category && <span>{categoryLabel(opportunity.category)}</span>}
              {opportunity.lifecycleLabel && <span className={"opportunity-lifecycle lifecycle-" + (opportunity.lifecycleStatus || "unknown")}>{opportunity.lifecycleLabel}</span>}
              {typeof opportunity.valueScore === "number" && (
                <details className="opportunity-value-details">
                  <summary className={"opportunity-value-pill value-" + (opportunity.valueLevel || "low")}>
                    {opportunity.valueLabel || "价值待评估"} · {opportunity.valueScore}/100
                  </summary>
                  <div className="opportunity-value-popover">
                    <strong>机会价值判断依据</strong>
                    <ul>{(opportunity.valueReasons || []).map((reason, index) => <li key={index}>{reason}</li>)}</ul>
                    <p>综合领域匹配、商业收益、报名可执行性、来源可信度及国内线下优先级；不是获奖或入选保证。</p>
                  </div>
                </details>
              )}
            </div>
          </div>
          <span className={"opportunity-format format-" + opportunity.deliveryFormat}>{formatLabels[opportunity.deliveryFormat]}</span>
        </div>
        {(opportunity.shortSummary || opportunity.summary) && <p className="opportunity-summary">{opportunity.shortSummary || opportunity.summary}</p>}
        <div className="opportunity-card-meta" aria-label="地点与参与条件">
          <span title={opportunity.eventLocation || opportunity.geography}>地点：{opportunity.deliveryFormat === "online" ? "线上" : opportunity.eventLocation || "待核实"}</span>
          {hardwareStatus(opportunity) === "yes" && <span className="opportunity-positive-meta" title={opportunity.hardwareExhibitionEvidence}>支持硬件/实物展示</span>}
          {opportunity.sourceCount > 1 && <span>多来源交叉验证 ×{opportunity.sourceCount}</span>}
          {opportunity.participationScope && <span>参与范围：{opportunity.participationScope}</span>}
          {opportunity.track && <span>方向：{opportunity.track}</span>}
          {opportunity.submissionDeadline && <span title="作品提交截止不自动添加到报名日历">作品提交：{formatDate(opportunity.submissionDeadline)}</span>}
        </div>
        {(opportunity.deadline || opportunity.resultDate) && <div className="opportunity-dates">
          {opportunity.deadline && <div className="opportunity-date-item deadline-date">
            <span>报名截止</span>
            <strong>{formatDate(opportunity.deadline)}</strong>
            {["unverified", "conflict"].includes(opportunity.dateVerification?.deadline ?? "") && <small title="未核验或日期存在冲突，暂不自动同步日历">待核实</small>}
          </div>}
          {opportunity.resultDate && <div className="opportunity-date-item result-date">
            <span>结果公布</span>
            <strong>{formatDate(opportunity.resultDate)}</strong>
            {["unverified", "conflict"].includes(opportunity.dateVerification?.result_date ?? "") && <small>待核实</small>}
          </div>}
        </div>}
        <div className="opportunity-card-footer">
          <label className={"application-status-control " + statusClass}>
            <span>报名状态</span>
            <select
              value={opportunity.applicationStatus}
              disabled={busy}
              onChange={(event) => void changeStatus(event.target.value as ApplicationStatus)}
              aria-label={opportunity.title + "报名状态"}
            >
              <option value="not_applied">尚未报名</option>
              <option value="applied_pending">已报名 · 等待结果</option>
              <option value="accepted">已入选</option>
              <option value="rejected">未入选 · 已归档</option>
            </select>
          </label>
          <div className="opportunity-actions">
            {opportunity.sources.length > 1 ? (
              <details className="opportunity-source-details">
                <summary><ExternalLink size={14} /> 来源 {opportunity.sourceCount}</summary>
                <div className="opportunity-source-list">
                  {opportunity.sources.map((source, index) => source.url ? (
                    <button key={source.sourceId + source.url + index} className="opportunity-link" onClick={() => onOpenLink(source.url)}>
                      {source.name || source.title || `来源 ${index + 1}`}
                    </button>
                  ) : <span key={source.sourceId + index}>{source.name || source.title}</span>)}
                </div>
              </details>
            ) : opportunity.evidenceUrl ? (
              <button className="opportunity-link" onClick={() => onOpenLink(opportunity.evidenceUrl)}>
                <ExternalLink size={14} /> 来源
              </button>
            ) : null}
            <button className="opportunity-calendar-button" disabled={busy || opportunity.calendarSynced} onClick={() => void sync()}>              {busy ? <LoaderCircle className="spin" size={14} /> : opportunity.calendarSynced ? <Check size={14} /> : <CalendarDays size={14} />}
              {opportunity.calendarSynced ? (opportunity.registrationStart || opportunity.deadline || opportunity.resultDate ? "已关联日历" : "已关注 · 日期待公布") : "加入日历"}
            </button>
          </div>
        </div>
        {message && <div className="opportunity-inline-message" role="status">{message}</div>}
      </div>
    </article>
  );
}

export function OpportunityRadarPanel({
  onCalendarUpdated,
  onOpenLink,
  onCalendar,
}: {
  onCalendarUpdated: () => Promise<void>;
  onOpenLink: (url: string) => void;
  onCalendar?: (date: string) => void;
}) {
  const [selectedOpportunityId, setSelectedOpportunityId] = useState<string | null>(null);
  const [opportunities, setOpportunities] = useState<RadarOpportunity[]>([]);
  const [diagnostics, setDiagnostics] = useState<RadarDiagnostics | null>(null);
  const [filter, setFilter] = useState<FormatFilter>("all");
  const [valueFilter, setValueFilter] = useState<ValueFilter>("priority");
  const [query, setQuery] = useState("");
  const [locationFilter, setLocationFilter] = useState("");
  const locations = useMemo(() => [...new Set(opportunities.filter(item => item.deliveryFormat !== "online").map(item => item.eventLocation || "").filter(value => value && !/待核实/.test(value)))].sort((a,b) => a.localeCompare(b,"zh-CN")), [opportunities]);
  const [showArchived, setShowArchived] = useState(false);
  const [trackedOnly, setTrackedOnly] = useState(false);
  const [showLeads, setShowLeads] = useState(false);
  const [leads, setLeads] = useState<Awaited<ReturnType<typeof api.listRadarCatalogLeads>>>([]);
  const [leadError, setLeadError] = useState("");
  const [leadLoading, setLeadLoading] = useState(false);
  useEffect(() => {
    if (!showLeads) return;
    let active = true;
    const load = async () => {
      setLeadLoading(true);
      try {
        const result = await api.listRadarCatalogLeads();
        if (active) { setLeads(result); setLeadError(""); }
      } catch (error) {
        if (active) setLeadError(String(error));
      } finally {
        if (active) setLeadLoading(false);
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 60_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [showLeads]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    setError("");
    const [opportunityResult, diagnosticsResult] = await Promise.allSettled([
      api.listRadarOpportunities(),
      api.getRadarDiagnostics(),
    ]);
    if (opportunityResult.status === "fulfilled") {
      setOpportunities(opportunityResult.value);
    } else {
      const reason = opportunityResult.reason;
      setError(reason instanceof Error ? reason.message : String(reason));
    }
    if (diagnosticsResult.status === "fulfilled") {
      setDiagnostics(diagnosticsResult.value);
    }
    setLoading(false);
    setRefreshing(false);
  }, []);

  const triggerScanNow = useCallback(async () => {
    setRefreshing(true);
    setError("");
    try {
      await api.startRadarScan();
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setRefreshing(false);
    }
  }, [refresh]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60_000);
    const onFocus = () => void refresh();
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [refresh]);

  const sorted = useMemo(() => {
    const priority: Record<DeliveryFormat, number> = { offline: 0, hybrid: 1, online: 2, unknown: 3 };
    return opportunities
      .filter((item) => valueFilter === "all" || (valueFilter === "relevant" ? (item.valueScore ?? 0) >= 45 : (item.valueScore ?? 0) >= 55))
      .filter((item) => filter === "all" || item.deliveryFormat === filter)
      .filter((item) => !locationFilter || (item.deliveryFormat !== "online" && item.eventLocation === locationFilter))
      .filter((item) => showArchived || (item.applicationStatus !== "rejected" && item.reviewStatus !== "rejected"))
      .filter((item) => !trackedOnly || item.calendarSynced)
      .filter((item) => !query.trim() || (item.title + " " + item.organizer + " " + item.summary + " " + item.geography + " " + item.eventLocation + " " + (item.participationScope || "")).toLowerCase().includes(query.trim().toLowerCase()))
      .sort((a, b) => (b.priorityScore ?? b.valueScore ?? 0) - (a.priorityScore ?? a.valueScore ?? 0)
        || priority[a.deliveryFormat] - priority[b.deliveryFormat]
        || Number(shenzhenStatus(b) === "yes") - Number(shenzhenStatus(a) === "yes")
        || Number(hardwareStatus(b) === "yes") - Number(hardwareStatus(a) === "yes")
        || (a.deadline || "9999-99-99").localeCompare(b.deadline || "9999-99-99"));
  }, [filter, valueFilter, opportunities, query, showArchived, trackedOnly, locationFilter]);
  const sync = async (opportunity: RadarOpportunity) => {
    await api.syncRadarOpportunity(opportunity);
    await refresh();
    await onCalendarUpdated();
  };

  const updateStatus = async (opportunity: RadarOpportunity, status: ApplicationStatus) => {
    if (!opportunity.calendarSynced) await api.syncRadarOpportunity(opportunity);
    await api.updateRadarApplicationStatus(opportunity.id, status);
    await refresh();
    await onCalendarUpdated();
  };

  const counts = useMemo(() => {
    const visible = opportunities.filter((item) => showArchived || (item.applicationStatus !== "rejected" && item.reviewStatus !== "rejected"));
    const valueVisible = visible.filter((item) => valueFilter === "all" || (valueFilter === "relevant" ? (item.valueScore ?? 0) >= 45 : (item.valueScore ?? 0) >= 55));
    return {
      all: visible.length,
      active: valueVisible.length,
      priority: visible.filter((item) => (item.valueScore ?? 0) >= 55).length,
      relevant: visible.filter((item) => (item.valueScore ?? 0) >= 45).length,
      offline: valueVisible.filter((item) => item.deliveryFormat === "offline").length,
      hybrid: valueVisible.filter((item) => item.deliveryFormat === "hybrid").length,
      online: valueVisible.filter((item) => item.deliveryFormat === "online").length,
      unknown: valueVisible.filter((item) => item.deliveryFormat === "unknown").length,
    };
  }, [opportunities, showArchived, valueFilter]);
  const valueFilters: [ValueFilter, string, number][] = [
    ["priority", "重点机会", counts.priority],
    ["relevant", "可关注", counts.relevant],
    ["all", "全部有效", counts.all],
  ];
  const filters: [FormatFilter, string, number][] = [
    ["all", "全部", counts.active],
    ["offline", "线下", counts.offline],
    ["hybrid", "混合", counts.hybrid],
    ["online", "线上", counts.online],
    ["unknown", "待核实", counts.unknown],
  ];

  return (
    <section className="opportunity-radar-panel" aria-label="机会雷达">
      <h2 className="radar-title">机会雷达</h2>
      <div className="opportunity-radar-toolbar">
        <div className="opportunity-filter-group" role="group" aria-label="参与形式筛选">
          {filters.map(([value, label, count]) => (
            <button key={value} className={filter === value ? "active" : ""} aria-pressed={filter === value} onClick={() => setFilter(value)}>
              {label}<span>{count}</span>
            </button>
          ))}
        </div>
        <div className="opportunity-toolbar-actions">
          {isDesktopNative() || opportunities.length > 0 ? (
            <span className="radar-auto-status">
              <i />
              后台自动扫描
            </span>
          ) : (
            <span className="radar-auto-status is-preview">
              <i />
              预览模式 · 仅桌面端扫描
            </span>
          )}
          <select aria-label="举办地点筛选" value={locationFilter} onChange={event => setLocationFilter(event.target.value)}><option value="">全部地点</option>{locations.map(location => <option key={location} value={location}>{location}</option>)}</select>
          <label className="opportunity-search">
            <Search size={15} />
            <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索机会、主办方或地点" />
            {query && <button onClick={() => setQuery("")} aria-label="清除搜索"><X size={14} /></button>}
          </label>
          <button className="radar-refresh-button" onClick={() => void refresh()} disabled={refreshing} title="刷新机会列表">
            {refreshing ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />}
          </button>
          <label className="radar-compact-toggle"><input type="checkbox" checked={trackedOnly} onChange={e => setTrackedOnly(e.target.checked)} />已加入日历</label>
          <label className="radar-compact-toggle"><input type="checkbox" checked={showLeads} onChange={e => setShowLeads(e.target.checked)} />发现线索</label>
          <label className="radar-compact-toggle"><input type="checkbox" checked={showArchived} onChange={e => setShowArchived(e.target.checked)} />含归档</label>
        </div>
      </div>
      <div className="opportunity-value-filter-group" role="group" aria-label="机会价值筛选">
        {valueFilters.map(([value, label, count]) => (
          <button key={value} className={valueFilter === value ? "active" : ""} aria-pressed={valueFilter === value} onClick={() => setValueFilter(value)}>
            {label}<span>{count}</span>
          </button>
        ))}
      </div>
          {!!diagnostics?.reminders?.length && <details className="radar-auto-status"><summary>报名截止提醒 · {diagnostics.reminders.length} 项</summary>{diagnostics.reminders.map((item) => <div key={item.opportunityId}>{item.title} · {item.daysRemaining === 0 ? "今日截止" : "剩余 " + item.daysRemaining + " 天"} · {formatDate(item.deadline)}</div>)}</details>}
          {!!diagnostics?.editionWatches?.watches.length && <details className="radar-auto-status"><summary>下一届追踪 · {diagnostics.editionWatches.hits.length} 条待核实线索</summary>{diagnostics.editionWatches.watches.slice(0,6).map((item) => <div key={item.opportunityId}>{item.followedTitle} · {item.lastCheckedAt ? "上次检查 " + formatClock(item.lastCheckedAt) : "等待首次追踪"} · {item.lastStatus === "no_results" ? "暂未发现新一届" : item.lastStatus === "hits" ? "发现 " + item.lastResultCount + " 条线索" : item.lastStatus}</div>)}{diagnostics.editionWatches.hits.slice(0,8).map((hit) => <div key={hit.id}><strong>{hit.title}</strong> · 对应：{hit.followedTitle} · 匹配度 {Math.round(hit.matchScore*100)}% · {formatDate(hit.deadline)}{hit.evidenceUrl && <> · <a href={hit.evidenceUrl} target="_blank" rel="noreferrer">查看公告</a></>}</div>)}</details>}
          {diagnostics && diagnostics.summary.totalSources > 0 && (() => {
            const summary = diagnostics.summary;
            const issueCount = summary.failedSources + summary.staleSources + summary.neverScannedSources + (summary.degradedSources || 0);
            const latest = diagnostics.latestScan;
            const latestTime = formatClock(latest?.finishedAt || latest?.startedAt || diagnostics.scheduler.lastFinishedAt);
            return (
              <details className={"radar-health" + (issueCount ? " has-issues" : "")}>
                <summary title="查看来源扫描健康状态">
                  <span>来源 {summary.enabledSources}/{summary.totalSources}</span>
                  <span>{latestTime ? "最近 " + latestTime : "等待首次扫描"}</span>
                  {issueCount > 0 ? <strong>{issueCount} 项需关注</strong> : <span>正常</span>}
                </summary>
                <div className="radar-health-popover">
                  <div className="radar-health-popover-title">{schedulerLabel(diagnostics.scheduler.status)} · 每 {Math.max(1, Math.round(diagnostics.scheduler.intervalMinutes / 60))} 小时</div>
                  <div className="radar-health-stats">
                    <span>健康来源 <b>{summary.healthySources}/{summary.enabledSources}</b></span>
                    <span>发现页面 <b>{summary.totalDiscoveries}</b></span>
                    <span>有效机会 <b>{summary.uniqueOpportunities}</b></span>
                    <span>待核实线索 <b>{summary.unresolvedCatalogLeads}</b></span>
                    <span>近期低成功率 <b>{summary.degradedSources || 0}</b></span>
                  </div>
                  {latest && <div className="radar-health-latest">
                    最近扫描：{latest.status === "completed" ? "完成" : latest.status === "partial" ? "部分成功" : latest.status === "failed" ? "失败" : latest.status}
                    · {latest.sourceCount} 个来源 · {latest.discoveryCount} 条页面 · {latest.opportunityCount} 个机会 · {latest.errorCount} 项异常
                  </div>}
                  {diagnostics.scheduler.nextRunAt && <div className="radar-health-next">下次扫描：{formatClock(diagnostics.scheduler.nextRunAt)}</div>}
                  {diagnostics.attentionSources.length > 0 ? (
                    <div className="radar-health-issues">
                      <strong>需要关注的来源</strong>
                      {diagnostics.attentionSources.slice(0, 8).map(source => (
                        <div key={source.id} className="radar-health-issue">
                          <span>{source.name}</span>
                          <span>
                            {source.lastError || sourceHealthLabel(source.status)}
                            {source.recentAttempts && source.recentAttempts >= 5 && typeof source.recentSuccessRate === "number"
                              ? " · 近" + source.recentAttempts + "次成功率 " + source.recentSuccessRate + "%"
                              : ""}
                          </span>
                        </div>
                      ))}
                      {diagnostics.attentionSources.length > 8 && <div className="radar-health-more">另有 {diagnostics.attentionSources.length - 8} 个来源</div>}
                    </div>
                  ) : <div className="radar-health-ok">所有启用来源均在健康扫描周期内</div>}
                </div>
              </details>
            );
          })()}
      <div className="opportunity-radar-count">{sorted.length} 个机会 · {valueFilter === "priority" ? "重点机会优先" : valueFilter === "relevant" ? "可关注机会" : "全部有效机会"}</div>

      {error && <div className="opportunity-radar-error" role="alert">{error}</div>}
      {showLeads && <div className="opportunity-radar-list" aria-label="未核实活动线索" aria-busy={leadLoading}>
        <div className="opportunity-radar-count">发现线索 · 日期及地点未核实，不同步日历</div>
        {leadError && <div role="alert">{leadError}</div>}
        {leads.filter(item => !query.trim() || (item.title + " " + item.source_name).toLowerCase().includes(query.trim().toLowerCase())).map(item =>
          <div key={item.id} className="opportunity-card">
            <div className="opportunity-card-main">
              <div className="opportunity-card-heading">
                <strong>{item.title}</strong>
                <button className="opportunity-link" onClick={() => onOpenLink(item.url)}>详情 <ExternalLink size={14}/></button>
              </div>
              <div className="opportunity-card-meta"><span>{item.source_name}</span><span>{item.reason}</span>
                {item.publisher_url && <button className="opportunity-link" onClick={() => onOpenLink(item.publisher_url)}>报名来源</button>}
              </div>
            </div>
          </div>)}
        {!leadLoading && !leadError && leads.length === 0 && <div className="opportunity-radar-count">暂无待核实线索</div>}
      </div>}
      <div className="opportunity-radar-list" aria-busy={loading}>
        {loading ? (
          <div className="opportunity-radar-empty"><LoaderCircle className="spin" /> 正在读取机会数据…</div>
        ) : sorted.length ? (
          sorted.map((opportunity) => (
            <OpportunityCard
              key={opportunity.id}
              opportunity={opportunity}
              onOpenDetail={() => setSelectedOpportunityId(opportunity.id)}
              onSync={sync}
              onStatusChange={updateStatus}
              onOpenLink={onOpenLink}
            />
          ))
        ) : (
          <div className="opportunity-radar-empty">
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10, maxWidth: 460, textAlign: "center" }}>
              <strong>
                {opportunities.length === 0
                  ? isDesktopNative()
                    ? "还没有发现新的竞赛与活动机会"
                    : "什么是「机会雷达」？"
                  : "当前筛选条件下没有匹配的机会"}
              </strong>
              <span style={{ fontSize: 12.5, color: "var(--muted)", lineHeight: 1.65 }}>
                {opportunities.length === 0
                  ? isDesktopNative()
                    ? "机会雷达会自动为你追踪值得参与的科技竞赛、黑客松、开源挑战赛与创业孵化项目，核验报名截止时间并支持一键同步到你的时间日历。"
                    : "机会雷达会自动为你搜集科技竞赛、黑客松、开源活动与项目孵化信息，核验截止日期并同步进日历。后台自动抓取需在 Windows 桌面客户端运行。"
                  : valueFilter === "priority"
                    ? "当前只展示高匹配度（重点机会），你可以一键切换到「全部有效机会」查看完整列表。"
                    : "尝试切换上方筛选条件或清空搜索关键词。"}
              </span>
              {opportunities.length === 0 && isDesktopNative() && (
                <button type="button" className="primary-button" disabled={refreshing} onClick={() => void triggerScanNow()}>
                  {refreshing ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />}
                  立即扫描最新机会
                </button>
              )}
              {opportunities.length > 0 && valueFilter === "priority" && (
                <button type="button" className="secondary-button" onClick={() => setValueFilter("all")}>
                  查看全部有效机会（{opportunities.length}）
                </button>
              )}
            </div>
          </div>
        )}
      </div>
      {selectedOpportunityId && <OpportunityDetail key={selectedOpportunityId} opportunityId={selectedOpportunityId} initial={opportunities.find(item => item.id === selectedOpportunityId)} onClose={() => setSelectedOpportunityId(null)} onOpenLink={onOpenLink} onUpdated={async () => { await refresh(); await onCalendarUpdated(); }} onCalendar={date => { setSelectedOpportunityId(null); onCalendar?.(date); }} />}
    </section>
  );
}

