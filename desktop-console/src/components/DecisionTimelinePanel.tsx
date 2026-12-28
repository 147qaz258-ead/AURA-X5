import { CheckCircle2, Clock, Cpu, MonitorSmartphone, ShieldCheck, Sparkles, XCircle, Zap } from 'lucide-react';
import type {
  AgentWhiteBoxEvent,
  BlackboxTraceRecord,
  BoardScreenRuntime,
  System1GateRuntime,
  System1SignalSummary,
} from '../lib/auraConsole';

interface DecisionTimelinePanelProps {
  traces: BlackboxTraceRecord[];
  events: AgentWhiteBoxEvent[];
  screenState?: BoardScreenRuntime;
  system1Gate?: System1GateRuntime;
}

interface TimelineEntry {
  id: string;
  timestamp: string;
  triggerLabel: string;
  triggerKind: 'screen' | 'calendar' | 'gesture' | 'voice' | 'wakeup' | 'chat' | 'system';
  system1: System1SignalSummary | null;
  trace: BlackboxTraceRecord | null;
  standaloneSummary?: string;
}

function inferTrigger(trace: BlackboxTraceRecord): { label: string; kind: TimelineEntry['triggerKind'] } {
  const rawSource = String(
    trace.trigger_source ||
      trace.signal_type ||
      trace.source ||
      trace.system1_signals?.trigger_source ||
      trace.brain_decision?.source ||
      '',
  ).toLowerCase();

  if (rawSource.includes('screen') || rawSource.includes('proposal') || rawSource.includes('auto_daemon') || rawSource.includes('pc_panel') || rawSource.includes('auto_watch') || rawSource.includes('window')) {
    return { label: 'PC 看屏', kind: 'screen' };
  }
  if (rawSource.includes('calendar') || rawSource.includes('schedule')) {
    return { label: '日程', kind: 'calendar' };
  }
  if (rawSource.includes('gesture') || rawSource.includes('sensor') || rawSource.includes('efield')) {
    return { label: '手势/感知', kind: 'gesture' };
  }
  if (rawSource.includes('voice') || rawSource.includes('audio')) {
    return { label: '语音', kind: 'voice' };
  }
  if (rawSource.includes('wakeup') || rawSource.includes('scheduler')) {
    return { label: '定时唤醒', kind: 'wakeup' };
  }
  if (rawSource.includes('chat') || rawSource.includes('console') || rawSource.includes('studio')) {
    return { label: '对话', kind: 'chat' };
  }

  const desktop = trace.context_snapshot?.desktop as Record<string, unknown> | undefined;
  const calendar = trace.context_snapshot?.calendar as Record<string, unknown> | undefined;
  if (typeof desktop?.window_title === 'string' && desktop.window_title.trim()) {
    return { label: 'PC 看屏', kind: 'screen' };
  }
  if (Array.isArray(calendar?.today_events) && calendar.today_events.length > 0) {
    return { label: '日程', kind: 'calendar' };
  }
  return { label: '板端信号', kind: 'system' };
}

function isSystem1Filtered(sig: System1SignalSummary): boolean {
  const dec = (sig.decision ?? '').toLowerCase();
  return (
    sig.passed === false ||
    sig.filtered === true ||
    sig.blocked === true ||
    dec === 'filter' ||
    dec === 'drop' ||
    dec === 'silent' ||
    dec === 'block'
  );
}

function formatClock(raw: string): string {
  if (!raw) return '--:--:--';
  const match = raw.match(/(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] : raw.slice(0, 19);
}

function formatActorLabel(actor: string): string {
  switch (actor) {
    case 'touch_7inch':
      return '7 寸触屏';
    case 'gesture_sen0202':
      return '隔空手势';
    case 'kiosk_timeout':
      return '超时自动延后';
    case 'pc_panel':
      return 'PC 控制台';
    default:
      return actor || '用户反馈';
  }
}

function formatDecisionBadge(kind: string): { label: string; cls: string } {
  switch (kind) {
    case 'ACTION_CARD':
      return { label: 'ACTION_CARD · 7 寸屏卡片', cls: 'dec-action-card' };
    case 'TIMELINE_NOTE':
      return { label: 'TIMELINE_NOTE · 静默沉淀', cls: 'dec-timeline-note' };
    case 'SILENT':
      return { label: 'SILENT · 静默不打扰', cls: 'dec-silent' };
    default:
      return { label: kind || '处理中', cls: 'dec-neutral' };
  }
}

function formatFeedbackMeta(feedback: string): { label: string; cls: string } {
  switch (feedback) {
    case 'accept':
      return { label: 'accept · 已采纳', cls: 'fb-accept' };
    case 'snooze':
      return { label: 'snooze · 已稍后', cls: 'fb-snooze' };
    case 'dismiss':
      return { label: 'dismiss · 已忽略', cls: 'fb-dismiss' };
    default:
      return { label: feedback, cls: 'fb-neutral' };
  }
}

function extractSystem1FromEvent(ev: AgentWhiteBoxEvent): System1SignalSummary {
  const d = ev.detail ?? {};
  const nested = typeof d.system1_signals === 'object' && d.system1_signals !== null
    ? (d.system1_signals as System1SignalSummary)
    : null;
  if (nested) return nested;
  const conf = typeof d.confidence === 'number' ? d.confidence : typeof d.score === 'number' ? d.score : null;
  const tokensSaved = typeof d.tokens_saved === 'number' ? d.tokens_saved : null;
  const filtered =
    ev.status === 'skipped' ||
    ev.status === 'blocked' ||
    ev.kind.includes('filter') ||
    ev.kind.includes('drop') ||
    d.passed === false;
  return {
    decision: filtered ? 'filter' : 'pass',
    passed: !filtered,
    confidence: conf,
    tokens_saved: tokensSaved,
    reason: typeof d.reason === 'string' && d.reason ? d.reason : ev.summary,
    trigger_source: typeof d.source === 'string' ? d.source : 'pc_screen',
  };
}

export function DecisionTimelinePanel({
  traces,
  events,
  screenState,
  system1Gate,
}: DecisionTimelinePanelProps) {
  const traceIds = new Set(traces.map((t) => t.trace_id));
  const entries: TimelineEntry[] = traces.map((trace) => {
    const trig = inferTrigger(trace);
    return {
      id: trace.trace_id,
      timestamp: trace.timestamp,
      triggerLabel: trig.label,
      triggerKind: trig.kind,
      system1: trace.system1_signals ?? null,
      trace,
    };
  });

  // Also include standalone system1_gate events not already attached to a blackbox trace
  for (const ev of [...events].reverse()) {
    if (ev.agent !== 'system1_gate') continue;
    const evTid = typeof ev.detail?.trace_id === 'string' ? ev.detail.trace_id : '';
    if (evTid && traceIds.has(evTid)) continue;
    entries.push({
      id: `s1-ev-${ev.seq}`,
      timestamp: ev.time,
      triggerLabel: 'PC 看屏',
      triggerKind: 'screen',
      system1: extractSystem1FromEvent(ev),
      trace: null,
      standaloneSummary: ev.summary,
    });
  }

  return (
    <div className="decision-timeline-wrap" aria-label="真实决策闭环时间线">
      {/* Live 7-inch screen sync status strip */}
      <div className={`screen-sync-banner ${screenState?.mode === 'action_card' ? 'has-card' : ''}`}>
        <div className="screen-sync-head">
          <span className="screen-sync-title">
            <MonitorSmartphone size={14} />
            7 寸屏实时同步：
            <strong>
              {screenState?.kill_latched
                ? '急停锁已触发'
                : screenState?.privacy_shield
                  ? '隐私护盾已开启'
                  : screenState?.mode === 'action_card'
                    ? 'ACTION_CARD 展示中'
                    : 'STANDBY 静默待机'}
            </strong>
          </span>
          <span className={`s1-status-chip ${system1Gate?.enabled ? 'is-on' : 'is-off'}`}>
            <Zap size={12} />
            System 1：{system1Gate?.enabled ? '已启用' : '未开启（直通大脑）'}
          </span>
        </div>
        {screenState?.mode === 'action_card' && screenState.proposal_title && (
          <div className="screen-sync-card-preview">
            <strong>{screenState.proposal_title}</strong>
            {screenState.proposal_summary && <p>{screenState.proposal_summary}</p>}
            {screenState.card_buttons.length > 0 && (
              <div className="timeline-button-chips">
                {screenState.card_buttons.map((btn) => (
                  <span key={btn.id} className={`timeline-btn-chip intent-${btn.intent}`}>
                    {btn.label} <code>{btn.id}</code>
                  </span>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Closed-loop trajectory cards */}
      {entries.length === 0 ? (
        <div className="timeline-empty-state">
          <Sparkles size={18} />
          <p>暂无真实决策轨迹。连接 RDK X5 后，每次看屏分诊、日程触发或常驻 dsh 工具调用都会实时落盘并呈现于此。</p>
        </div>
      ) : (
        <div className="decision-timeline-list">
          {entries.map((entry) => {
            const tr = entry.trace;
            const decision = tr?.brain_decision ?? null;
            const feedback = tr?.user_feedback ?? null;
            const isLiveOnScreen = Boolean(
              tr && screenState?.mode === 'action_card' && screenState.active_trace_id === tr.trace_id,
            );
            const decBadge = decision ? formatDecisionBadge(decision.kind) : null;
            const fbMeta = feedback ? formatFeedbackMeta(feedback.feedback) : null;
            const s1 = entry.system1;
            const s1Filtered = s1 ? isSystem1Filtered(s1) : false;

            return (
              <article key={entry.id} className={`decision-card ${isLiveOnScreen ? 'is-live-screen' : ''}`}>
                <header className="decision-card-head">
                  <span className={`trigger-badge trig-${entry.triggerKind}`}>{entry.triggerLabel}</span>
                  <span className="decision-clock">{formatClock(entry.timestamp)}</span>
                  <code className="decision-tid" title={entry.id}>{entry.id}</code>
                </header>

                {/* System 1 Fast-Screen Signal Row */}
                {s1 && (
                  <div className={`decision-s1-row ${s1Filtered ? 's1-filtered' : 's1-passed'}`}>
                    <span className="s1-badge">
                      <Zap size={12} />
                      {s1Filtered ? 'System 1 拦截 · 节省 Token' : 'System 1 放行'}
                    </span>
                    {typeof s1.tokens_saved === 'number' && s1.tokens_saved > 0 && (
                      <span className="s1-metric">节省 ~{s1.tokens_saved} Token</span>
                    )}
                    {typeof s1.confidence === 'number' && (
                      <span className="s1-metric">置信度 {Math.round(s1.confidence * 100)}%</span>
                    )}
                    {typeof s1.latency_ms === 'number' && (
                      <span className="s1-metric">{Math.round(s1.latency_ms)} ms</span>
                    )}
                    {(s1.reason || entry.standaloneSummary) && (
                      <p className="s1-reason">{s1.reason || entry.standaloneSummary}</p>
                    )}
                  </div>
                )}

                {/* Resident dsh Final Decision Row */}
                {decision && decBadge ? (
                  <div className="decision-brain-row">
                    <div className="decision-brain-badges">
                      <span className={`decision-badge ${decBadge.cls}`}>
                        <Cpu size={12} /> {decBadge.label}
                      </span>
                      {decision.title && <strong className="decision-title">{decision.title}</strong>}
                    </div>
                    {(decision.reason || decision.note) && (
                      <p className="decision-reason">{decision.reason || decision.note}</p>
                    )}
                    {decision.buttons && decision.buttons.length > 0 && (
                      <div className="timeline-button-chips">
                        {decision.buttons.map((btn) => (
                          <span key={btn.id} className={`timeline-btn-chip intent-${btn.intent}`}>
                            {btn.label} <code>{btn.id}</code>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ) : tr && tr.tool_calls.length > 0 ? (
                  <div className="decision-brain-row">
                    <span className="decision-badge dec-neutral">
                      <ShieldCheck size={12} /> 已调用 {tr.tool_calls.length} 次原子工具
                    </span>
                  </div>
                ) : null}

                {/* 7-Inch Screen & User Feedback Row */}
                {(isLiveOnScreen || (feedback && fbMeta)) && (
                  <div className="decision-feedback-row">
                    {isLiveOnScreen && (
                      <span className="feedback-pill fb-live">
                        <MonitorSmartphone size={12} /> 7 寸屏正在展示 · 等待触屏拍板
                      </span>
                    )}
                    {feedback && fbMeta && (
                      <span className={`feedback-pill ${fbMeta.cls}`}>
                        {feedback.feedback === 'accept' ? (
                          <CheckCircle2 size={12} />
                        ) : feedback.feedback === 'snooze' ? (
                          <Clock size={12} />
                        ) : (
                          <XCircle size={12} />
                        )}
                        {fbMeta.label}
                        <em>· {formatActorLabel(feedback.actor)}</em>
                        {feedback.button_id && <code>button_id: {feedback.button_id}</code>}
                      </span>
                    )}
                  </div>
                )}

                {/* Collapsible Tool Calls Trace */}
                {tr && tr.tool_calls.length > 0 && (
                  <details className="decision-tools-details">
                    <summary>
                      展开工具轨迹（{tr.tool_calls.map((c) => c.tool).join(' → ')}）
                    </summary>
                    <div className="decision-tools-list">
                      {tr.tool_calls.map((tc, idx) => (
                        <div key={`${tr.trace_id}-tc-${idx}`} className={`decision-tool-item ${tc.ok ? '' : 'is-err'}`}>
                          <div className="decision-tool-head">
                            <strong>{tc.tool}</strong>
                            <span>{tc.ok ? 'OK' : 'BLOCKED/ERR'} · {tc.duration_ms} ms</span>
                          </div>
                          <pre className="wb-pre">
                            {JSON.stringify({ arguments: tc.arguments, result: tc.result }, null, 2)}
                          </pre>
                        </div>
                      ))}
                    </div>
                  </details>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
