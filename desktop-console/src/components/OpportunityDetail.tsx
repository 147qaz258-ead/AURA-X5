import { useEffect, useState } from "react";
import { CalendarDays, ExternalLink, X } from "lucide-react";
import { api } from "../lib/api";
import type { ApplicationStatus, RadarOpportunity } from "../types";
import { ModalFrame } from "./ModalFrame";
import "./opportunityDetail.css";
import { opportunityFormatLabels } from "../lib/calendarOpportunity";

interface Props {
  opportunityId: string;
  initial?: RadarOpportunity;
  onClose: () => void;
  onUpdated: () => Promise<void>;
  onOpenLink: (url: string) => void;
  onCalendar: (date: string) => void;
}

export function OpportunityDetail({ opportunityId, initial, onClose, onUpdated, onOpenLink, onCalendar }: Props) {
  const [item, setItem] = useState<RadarOpportunity | undefined>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [editingDate, setEditingDate] = useState<"registration_start" | "deadline" | "result_date" | null>(null);
  const [dateDraft, setDateDraft] = useState("");
  useEffect(() => {
    let active = true;
    const load = () => api.getRadarOpportunity(opportunityId).then(value => {
      if (active) { setItem(value); setError(""); }
    }).catch(reason => { if (active) setError(String(reason)); });
    void load();
    const timer = window.setInterval(() => void load(), 60_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [opportunityId]);

  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", escape, true);
    return () => window.removeEventListener("keydown", escape, true);
  }, [onClose]);

  const manage = async (status?: ApplicationStatus) => {
    if (!item) return;
    setBusy(true);
    setError("");
    try {
      const events = status === undefined
        ? await api.syncRadarOpportunity(item)
        : await api.updateRadarApplicationStatus(item.id, status);
      setItem(await api.getRadarOpportunity(item.id));
      await onUpdated();
      if (status === undefined) {
        if (events[0]) onCalendar(events[0].date);
        else setError("已关联活动，暂无可显示的已核验关键日期。");
      }
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  };
  const saveDate = async () => {
    if (!item || !editingDate || !dateDraft) return;
    setBusy(true); setError("");
    try {
      await api.updateRadarOpportunityDate(item.id, editingDate, dateDraft);
      setItem(await api.getRadarOpportunity(item.id));
      setEditingDate(null);
      await onUpdated();
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  };
  const date = (label: string, key: "registration_start" | "deadline" | "result_date", value?: string) => {
    const verification = item?.dateVerification?.[key];
    return <div><span>{label}</span><strong>{value || "未公布"}</strong>{value && <small>{verification === "confirmed" ? "官方来源已核验" : verification === "manual" ? "手动确认" : verification === "conflict" ? "日期冲突" : "待核实 · 不自动入历"}</small>}<button className="text-button" disabled={busy} onClick={() => { setEditingDate(key); setDateDraft(value || ""); }}>更正日期</button>{editingDate === key && <><input type="date" aria-label={label+"更正"} value={dateDraft} onChange={e => setDateDraft(e.target.value)} /><small>保存为手动确认日期，将优先于自动采集。</small><button className="secondary-button" disabled={!dateDraft || busy} onClick={() => void saveDate()}>确认保存</button><button className="text-button" onClick={() => setEditingDate(null)}>取消</button></>}</div>;
  };
  const link = (url: string) => { onClose(); onOpenLink(url); };
  return <ModalFrame className="opportunity-detail-modal" onClose={onClose}>
    <header><div><span className="eyebrow">机会详情 · 日历与雷达共享</span><h2>{item?.title || "正在读取活动…"}</h2></div><button className="icon-button" aria-label="关闭机会详情" onClick={onClose}><X /></button></header>
    <div className="opportunity-detail-body">
      {error && <p role="status" className="confidence-note">{error}</p>}
      {item && <>
        <div className="opportunity-detail-meta"><span className={"calendar-format-tag format-" + item.deliveryFormat}>{opportunityFormatLabels[item.deliveryFormat]}</span><span>{item.organizer || "主办方待核实"}</span><span>{item.eventLocation || item.geography || "地点待核实"}</span><span>{item.lifecycleLabel || ""}</span></div>
        {typeof item.valueScore === "number" && <section className="opportunity-detail-value"><h3>机会价值判断 · {item.valueScore}/100 · {item.valueLabel || "待评估"}</h3><ul>{(item.valueReasons || []).map((reason, index) => <li key={index}>{reason}</li>)}</ul><p>评分用于整理优先级，依据公告内容和可核验信息计算，不代表活动真实性或获奖保证。</p></section>}
        <div className="opportunity-detail-dates">{date("报名开始", "registration_start", item.registrationStart)}{date("报名截止", "deadline", item.deadline)}{date("结果公布", "result_date", item.resultDate)}</div>
        <section><h3>活动介绍</h3><p>{item.summary || "暂无详细介绍"}</p></section>
        <section><h3>参赛条件与权益</h3><p>{item.eligibility || "资格待核实"}</p><p>{item.benefits || "权益待核实"}</p>{item.hardwareExhibitionEvidence && <p>硬件展示：{item.hardwareExhibitionEvidence}</p>}</section>
        {(item.startDate || item.submissionDeadline || item.track) && <section><h3>其他活动信息</h3>{item.startDate && <p>活动时间：{item.startDate}{item.eventEndDate ? " 至 " + item.eventEndDate : ""}</p>}{item.submissionDeadline && <p>作品提交：{item.submissionDeadline}</p>}{item.track && <p>赛道：{item.track}</p>}</section>}
        <section><h3>公告与证据</h3>{item.registrationUrl && <button className="secondary-button" onClick={() => link(item.registrationUrl!)}><ExternalLink size={15} /> 报名入口</button>}{item.sources.length ? item.sources.map((source, index) => <div className="opportunity-detail-source" key={source.sourceId + index}><button className="text-button" disabled={!source.url} onClick={() => link(source.url)}>{source.name || source.title || "查看来源"} <ExternalLink size={13}/></button><p>{source.evidenceSnippet || source.title}</p></div>) : item.evidenceUrl && <button className="secondary-button" onClick={() => link(item.evidenceUrl)}><ExternalLink size={15}/> 查看公告</button>}{item.evidenceSnippet && <p>{item.evidenceSnippet}</p>}</section>
      </>}
    </div>
    {item && <footer><label>报名状态 <select aria-label="详情报名状态" disabled={busy} value={item.applicationStatus} onChange={event => void manage(event.target.value as ApplicationStatus)}><option value="not_applied">尚未报名</option><option value="applied_pending">已报名 · 等待结果</option><option value="accepted">已入选</option><option value="rejected">未入选 · 已归档</option></select></label><button className="primary-button" disabled={busy} onClick={() => void manage()}><CalendarDays size={16}/>{item.calendarSynced ? "在日历查看" : "加入日历"}</button></footer>}
  </ModalFrame>;
}
