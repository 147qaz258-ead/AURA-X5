import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { SlidersHorizontal, Sparkles, Zap } from 'lucide-react';
import { normalizeHubUrlInput, useAuraDevice } from '../context/AuraDeviceContext';
import {
  type AuraDailyReview,
  type AuraHubStatus,
  type ObserveFeedbackKind,
  type ProactiveActionType,
  type ProactiveProposal,
  classifyProactiveObserveResponse,
  completeProactiveProposal,
  decideProactiveProposal,
  editProactiveProposal,
  fetchAuraDailyReview,
  fetchAuraHubStatus,
  fetchProactiveProposals,
  getAuraHubBaseUrl,
  proposalSchedule,
  setAuraHubBaseUrl,
  submitProactiveObserve,
} from '../lib/auraConsole';
import { humanizeError } from '../lib/errorTranslator';
import { isDesktopNative } from '../lib/runtime';
import '../styles/hardwareConsole.css';

interface AuraHardwareConsoleProps {
  onClose?: () => void;
  onSchedule: () => void;
  onCalendarChanged?: () => Promise<void> | void;
  embedded?: boolean;
}

const STATUS_BADGE: Record<ProactiveProposal['status'], { label: string; bg: string; color: string }> = {
  pending_approval: { label: '待审批', bg: 'rgba(250, 204, 21, 0.18)', color: '#fde047' },
  approved: { label: '已批准 · 等待本机执行', bg: 'rgba(56, 189, 248, 0.2)', color: '#7dd3fc' },
  running_on_board: { label: '板端执行中', bg: 'rgba(167, 139, 250, 0.22)', color: '#c4b5fd' },
  executed: { label: '已执行', bg: 'rgba(16, 185, 129, 0.2)', color: '#6ee7b7' },
  rejected: { label: '已拒绝', bg: 'rgba(148, 163, 184, 0.18)', color: '#cbd5e1' },
  failed: { label: '执行失败', bg: 'rgba(248, 113, 113, 0.2)', color: '#fca5a5' },
};

const ACTION_LABEL: Record<ProactiveActionType, string> = {
  create_calendar_event: '写入日历',
  dispatch_dsh: '板端深度任务',
  pc_safe_mouse_demo: '受控鼠标演示',
  pc_mouse_click: '审批后鼠标点击',
  copy_clipboard: '复制剪贴板',
  notify_only: '提醒通知',
};

const localActions = new Set<ProactiveActionType>([
  'create_calendar_event',
  'pc_safe_mouse_demo',
  'pc_mouse_click',
  'copy_clipboard',
]);

function actionPreview(proposal: ProactiveProposal): string {
  const payload = proposal.action_payload ?? {};
  switch (proposal.action_type) {
    case 'create_calendar_event': {
      try {
        const schedule = proposalSchedule(payload);
        return `${schedule.date} ${schedule.start} · ${schedule.title}`;
      } catch {
        return '日程信息不完整，请补全时间和标题';
      }
    }
    case 'pc_mouse_click':
      return `点击坐标 (${payload.x}, ${payload.y})`;
    case 'copy_clipboard':
      return String(payload.clipboard_text || proposal.summary || '');
    case 'dispatch_dsh':
      return String(payload.prompt || '');
    default:
      return '';
  }
}

export function AuraHardwareConsole({ onClose, onSchedule, onCalendarChanged, embedded = false }: AuraHardwareConsoleProps) {
  const device = useAuraDevice();
  const [hubUrl, setHubUrl] = useState(() => device.hubUrl || getAuraHubBaseUrl());
  const [activeUrl, setActiveUrl] = useState(() => device.hubUrl || getAuraHubBaseUrl());
  const [status, setStatus] = useState<AuraHubStatus | null>(null);
  const [review, setReview] = useState<AuraDailyReview | null>(null);
  const [proposals, setProposals] = useState<ProactiveProposal[]>([]);
  const [boardDshActive, setBoardDshActive] = useState<boolean | null>(null);
  const [observeText, setObserveText] = useState('');
  const [observing, setObserving] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [autoWatch, setAutoWatch] = useState(false);
  const [calendar, setCalendar] = useState<{
    configured: boolean;
    online: boolean;
    lastSynced?: string;
    error?: string;
  } | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; warn?: boolean; kind?: ObserveFeedbackKind } | null>(null);
  const [daemonStatus, setDaemonStatus] = useState<{
    enabled: boolean;
    online: boolean;
    ingestedCount: number;
    filteredBySystem1Count?: number;
    wokenDshCount?: number;
    proposalsTriggered: number;
    executedCount: number;
    syncedMemories: number;
    lastObserveOutcome?: string;
    lastObserveAt?: string;
    lastAction: string;
  } | null>(null);
  const [lastAutoWatchNote, setLastAutoWatchNote] = useState<{
    kind: ObserveFeedbackKind;
    message: string;
    at: string;
  } | null>(null);
  const [scheduleDrafts, setScheduleDrafts] = useState<
    Record<string, { title: string; date: string; start: string }>
  >({});

  const executedIdsRef = useRef(new Set<string>());
  const activeUrlRef = useRef(activeUrl);
  const [queueAvailable, setQueueAvailable] = useState<boolean | null>(null);
  const desktopNative = isDesktopNative();

  const hasValidSchedule = (proposal: ProactiveProposal): boolean => {
    if (proposal.action_type !== 'create_calendar_event') return true;
    try {
      proposalSchedule(proposal.action_payload ?? {});
      return true;
    } catch {
      return false;
    }
  };

  const getScheduleDraft = (proposal: ProactiveProposal) => {
    const existing = scheduleDrafts[proposal.id];
    if (existing) return existing;
    const payload = proposal.action_payload ?? {};
    const title = typeof payload.title === 'string' && payload.title.trim() ? payload.title.trim() : proposal.title;
    return { title, date: '', start: '' };
  };

  const handleSaveScheduleDraft = async (proposal: ProactiveProposal) => {
    const target = activeUrlRef.current;
    const draft = getScheduleDraft(proposal);
    if (!draft.title.trim() || !draft.date || !draft.start) {
      setFeedback({ text: '请先补全日程标题、日期和时间', warn: true });
      return;
    }
    const startAt = `${draft.date}T${draft.start}:00`;
    try {
      proposalSchedule({ title: draft.title.trim(), start_at: startAt });
      const res = await editProactiveProposal(
        proposal.id,
        {
          ...(proposal.action_payload ?? {}),
          title: draft.title.trim(),
          start_at: startAt,
        },
        target,
      );
      if (target !== activeUrlRef.current) return;
      if (!res.ok) {
        setFeedback({ text: humanizeError(res.error ?? '未知错误', { action: '补全日程' }), warn: true });
        return;
      }
      setScheduleDrafts((prev) => {
        const next = { ...prev };
        delete next[proposal.id];
        return next;
      });
      setFeedback({ text: `已补全日程「${draft.title.trim()} · ${draft.date} ${draft.start}」，核对后可点击批准` });
      await refreshAll(target);
    } catch (err) {
      setFeedback({ text: humanizeError(err, { action: '补全日程' }), warn: true });
    }
  };

  // Polling is read-only. Every PC-side proposal action executes through DesktopCapabilityRegistry.
  const executeApprovedProposal = async (proposal: ProactiveProposal, targetUrl: string) => {
    const key = JSON.stringify([targetUrl, proposal.id]);
    if (executedIdsRef.current.has(key) || targetUrl !== activeUrlRef.current) return;
    if (!localActions.has(proposal.action_type)) return;
    const grantToken = typeof proposal.execution_grant === 'string' ? proposal.execution_grant.trim() : '';
    if (!grantToken) {
      setFeedback({ text: '缺少后端一次性执行凭据，请刷新状态或重新审批', warn: true });
      return;
    }
    executedIdsRef.current.add(key);
    const rawPayload = proposal.action_payload || {};
    let msg: string;
    try {
      const normalizedPayload: Record<string, unknown> =
        proposal.action_type === 'create_calendar_event'
          ? proposalSchedule(rawPayload)
          : proposal.action_type === 'copy_clipboard'
            ? { clipboard_text: actionPreview(proposal) }
            : rawPayload;
      const result = await invoke<{
        ok: boolean;
        message: string;
        data?: { clipboard_text?: string };
      }>('execute_registered_capability', {
        proposalId: proposal.id,
        actionType: proposal.action_type,
        payload: normalizedPayload,
        grantToken,
      });
      if (!result.ok) throw new Error(result.message || '能力执行失败');
      if (typeof result.data?.clipboard_text === 'string' && result.data.clipboard_text) {
        await navigator.clipboard.writeText(result.data.clipboard_text);
      }
      msg = result.message;
    } catch (err) {
      msg = humanizeError(err, { action: '本机受控执行' });
      await completeProactiveProposal(proposal.id, false, msg, targetUrl).catch(() => {});
      setFeedback({ text: msg, warn: true });
      return;
    }
    const receipt = await completeProactiveProposal(proposal.id, true, msg, targetUrl).catch(() => null);
    setFeedback({
      text: receipt?.ok ? msg : `${msg}。设备端暂未确认回执，请勿重复执行。`,
      warn: !receipt?.ok,
    });
  };

  const refreshAll = useCallback(async (target = activeUrlRef.current) => {
    void invoke<NonNullable<typeof calendar>>('calendar_sync_status').then(setCalendar).catch(() => setCalendar(null));
    void invoke<NonNullable<typeof daemonStatus>>('proactive_daemon_status').then(setDaemonStatus).catch(() => setDaemonStatus(null));
    const [res, rev, queue] = await Promise.all([
      fetchAuraHubStatus(target),
      fetchAuraDailyReview(target),
      fetchProactiveProposals(target),
    ]);
    if (activeUrlRef.current !== target) return;
    setStatus(res?.state ?? null);
    setReview(rev);
    setQueueAvailable(Boolean(queue));
    setProposals(queue?.proposals ?? []);
    setBoardDshActive(queue?.board_dsh_active ?? null);
  }, []);

  useEffect(() => {
    if (device.hubUrl && device.hubUrl !== activeUrlRef.current) {
      activeUrlRef.current = device.hubUrl;
      setHubUrl(device.hubUrl);
      setActiveUrl(device.hubUrl);
      void refreshAll(device.hubUrl);
    }
  }, [device.hubUrl, refreshAll]);

  useEffect(() => {
    let stopped = false;
    let timer: number;
    const poll = async () => {
      await refreshAll();
      if (!stopped) timer = window.setTimeout(poll, 3500);
    };
    void poll();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [refreshAll]);

  useEffect(() => {
    if (!desktopNative) return;
    let disposed = false;
    const unlistenPromise = listen<{ outcome: string; title: string; message: string; at: string }>(
      'proactive-observe-feedback',
      (event) => {
        if (disposed) return;
        const rawKind = event.payload.outcome;
        const kind: ObserveFeedbackKind =
          rawKind === 'system1_filtered' || rawKind === 'proposal_created' || rawKind === 'dsh_woken'
            ? rawKind
            : 'dsh_woken';
        setLastAutoWatchNote({
          kind,
          message: event.payload.message,
          at: event.payload.at,
        });
        void invoke<NonNullable<typeof daemonStatus>>('proactive_daemon_status')
          .then(setDaemonStatus)
          .catch(() => {});
      },
    );
    return () => {
      disposed = true;
      void unlistenPromise.then((unlisten) => unlisten());
    };
  }, [desktopNative]);

  useEffect(() => {
    if (!autoWatch || !queueAvailable || status?.privacy_shield) return;
    const target = activeUrl;
    let cancelled = false;
    const pushForeground = async () => {
      try {
        const fg = await invoke<{ ok: boolean; window_title: string; process_name: string }>('aura_get_foreground_context');
        if (cancelled || !fg?.window_title || target !== activeUrlRef.current) return;
        const res = await submitProactiveObserve(
          {
            window_title: fg.window_title,
            process_name: fg.process_name,
            text_excerpt: `自动看屏捕获当前窗口：${fg.window_title} (${fg.process_name})`,
            source: 'auto_watch',
            force: false,
          },
          target,
        );
        if (cancelled || target !== activeUrlRef.current) return;
        const classified = classifyProactiveObserveResponse(res, fg.window_title);
        const nowClock = new Date().toLocaleTimeString('zh-CN', { hour12: false });
        setLastAutoWatchNote({ kind: classified.kind, message: classified.message, at: nowClock });
      } catch {
        // Ignore when running outside native Windows desktop
      }
    };
    void pushForeground();
    const watchTimer = window.setInterval(() => {
      void pushForeground();
    }, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(watchTimer);
    };
  }, [autoWatch, activeUrl, queueAvailable, status?.privacy_shield]);

  const handleSaveHost = async () => {
    const normalized = normalizeHubUrlInput(hubUrl);
    if (!normalized) {
      setFeedback({ text: '请填写有效的设备 IP 或 HTTP 地址（例如 192.168.18.219）', warn: true });
      return;
    }
    setConnecting(true);
    setAutoWatch(false);
    activeUrlRef.current = normalized;
    setActiveUrl(normalized);
    setHubUrl(normalized);
    setAuraHubBaseUrl(normalized);
    void invoke<NonNullable<typeof daemonStatus>>('set_proactive_daemon_config', { boardUrl: normalized })
      .then(setDaemonStatus)
      .catch(() => {});
    setStatus(null);
    setReview(null);
    setProposals([]);
    setQueueAvailable(null);
    setBoardDshActive(null);
    setFeedback({ text: `正在检测 ${normalized} 的设备连通性…` });

    const res = await device.connectToHost(normalized);
    await refreshAll(normalized);
    setConnecting(false);
    setFeedback({ text: res.message, warn: !res.ok });
  };

  const handleObserveToBoard = async (
    custom?: { window_title: string; process_name?: string; text_excerpt: string; preferred_action?: ProactiveActionType },
  ) => {
    const target = activeUrlRef.current;
    setObserving(true);
    try {
      let windowTitle = custom?.window_title ?? '桌面上下文';
      let processName = custom?.process_name ?? 'pc_panel';
      let textExcerpt = custom?.text_excerpt ?? observeText.trim();

      if (!custom && !textExcerpt) {
        try {
          const fg = await invoke<{ ok: boolean; window_title: string; process_name: string }>('aura_get_foreground_context');
          if (fg?.window_title) {
            windowTitle = fg.window_title;
            processName = fg.process_name;
          }
        } catch (error) {
          setFeedback({ text: `未能读取活动窗口，请直接输入内容。${humanizeError(error)}`, warn: true });
          return;
        }
        if (!textExcerpt) {
          textExcerpt = `当前活动窗口：${windowTitle}（${processName}）`;
        }
      }

      if (target !== activeUrlRef.current) return;
      const res = await submitProactiveObserve(
        {
          window_title: windowTitle,
          process_name: processName,
          text_excerpt: textExcerpt,
          source: 'pc_panel',
          force: true,
          preferred_action: custom?.preferred_action ?? '',
        },
        target,
      );
      if (target !== activeUrlRef.current) return;
      const classified = classifyProactiveObserveResponse(res, windowTitle);
      const nowClock = new Date().toLocaleTimeString('zh-CN', { hour12: false });
      if (classified.kind === 'error') {
        setFeedback({
          text: humanizeError(res.error ?? '未返回有效提案', { action: '分析内容' }),
          warn: true,
          kind: 'error',
        });
      } else {
        setFeedback({ text: classified.message, kind: classified.kind });
        setLastAutoWatchNote({ kind: classified.kind, message: classified.message, at: nowClock });
        if (!custom) setObserveText('');
        await refreshAll(activeUrlRef.current);
      }
    } catch (err) {
      setFeedback({ text: humanizeError(err, { endpoint: activeUrlRef.current, action: '提交分析' }), warn: true });
    } finally {
      setObserving(false);
    }
  };

  const handleDecide = async (proposal: ProactiveProposal, decision: 'approve' | 'reject') => {
    try {
      const target = activeUrl;
      if (target !== activeUrlRef.current) return;
      if (decision === 'approve' && proposal.action_type === 'create_calendar_event') {
        proposalSchedule(proposal.action_payload);
      }
      const res = await decideProactiveProposal(proposal.id, decision, 'pc_panel', target);
      if (target !== activeUrlRef.current) return;
      if (!res.ok) {
        setFeedback({ text: humanizeError(res.error ?? '提案已失效', { action: '审批提案' }), warn: true });
        return;
      }
      if (decision === 'reject') {
        setFeedback({ text: `已拒绝提案「${proposal.title}」` });
      } else if (localActions.has(proposal.action_type)) {
        if (
          res.proposal?.id !== proposal.id ||
          res.proposal.status !== 'approved' ||
          res.proposal.action_type !== proposal.action_type
        ) {
          throw new Error('审批回执不匹配，已停止执行');
        }
        await executeApprovedProposal(res.proposal, target);
      } else if (proposal.action_type === 'dispatch_dsh') {
        setFeedback({ text: `已批准，设备端正在后台执行「${proposal.title}」…` });
      } else {
        setFeedback({ text: `已批准「${proposal.title}」，正在触发受控执行…` });
      }
      await refreshAll(activeUrlRef.current);
    } catch (err) {
      setFeedback({ text: humanizeError(err, { action: '审批提案' }), warn: true });
    }
  };

  const handleTestNativeMouse = async () => {
    if (!desktopNative) {
      setFeedback({
        text: '「受控鼠标演示」依赖 Windows 系统原生鼠标控制，请在 AURA 桌面客户端中使用（当前为浏览器体验模式）。',
        warn: true,
      });
      return;
    }
    try {
      const res = await invoke<{ ok: boolean; origin: number[]; peak: number[]; message: string }>('aura_safe_mouse_demo');
      setFeedback({ text: `${res.message}（起点 ${res.origin.join(',')} → 峰值 ${res.peak.join(',')}）` });
    } catch (err) {
      setFeedback({ text: humanizeError(err, { action: '测试桌面鼠标控制' }), warn: true });
    }
  };

  const cameraFps = status?.face_follow?.camera?.streaming ? status.face_follow.camera.fps : null;
  const effectiveVisionFps = status?.bpu_fps ?? cameraFps ?? null;
  const visionHeaderLabel = !status
    ? ''
    : effectiveVisionFps
      ? `边缘视觉 ${Number(effectiveVisionFps).toFixed(1)} FPS`
      : '边缘视觉待机就绪';

  return (
    <section
      aria-label="AURA 主动提案与今日复盘"
      className={`hw-console ${embedded ? 'is-embedded' : ''}`}
    >
      <div className="hw-header">
        <div>
          <h2>主动提案与每日复盘</h2>
          <div className="hw-sub">
            {status
              ? `已连接 ${activeUrl} · 芯片温度 ${status.soc_temp_c ?? '--'}°C · ${visionHeaderLabel}`
              : `当前未检测到 AURA-X5 设备（目标地址 ${activeUrl}）`}
          </div>
        </div>
        <div className="hw-toolbar-actions">
          {daemonStatus && (
            <button
              type="button"
              className="soft-button"
              onClick={() => {
                void invoke<NonNullable<typeof daemonStatus>>('set_proactive_daemon_config', {
                  enabled: !daemonStatus.enabled,
                })
                  .then(setDaemonStatus)
                  .catch(() => {});
              }}
            >
              {daemonStatus.enabled
                ? `● 自动守护运行中（已执行 ${daemonStatus.executedCount}）`
                : '○ 开启自动守护'}
            </button>
          )}
          <button
            type="button"
            className="soft-button"
            disabled={!queueAvailable && !autoWatch}
            title={queueAvailable ? '每 30 秒发送当前活动窗口标题给设备分析' : '完成 6 位码加密配对后自动解锁'}
            onClick={() => setAutoWatch((v) => !v)}
          >
            {autoWatch ? '关闭实时窗口速报' : '实时窗口速报'}
          </button>
          <button
            type="button"
            className="soft-button"
            title={desktopNative ? '执行一次安全的无点击鼠标移动演示' : '仅在 AURA 桌面客户端可用'}
            onClick={() => void handleTestNativeMouse()}
          >
            {desktopNative ? '受控鼠标安全演示' : '受控鼠标演示（桌面端）'}
          </button>
          <button type="button" className="soft-button" onClick={device.openPairingWizard}>
            <SlidersHorizontal size={13} /> 配对向导
          </button>
          <button type="button" className="soft-button" onClick={() => void refreshAll()}>
            刷新
          </button>
          {onClose && !embedded && (
            <button type="button" className="soft-button" onClick={onClose}>
              返回日历
            </button>
          )}
        </div>
      </div>

      <div className="hw-host-bar">
        <input
          value={hubUrl}
          onChange={(e) => setHubUrl(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void handleSaveHost();
          }}
          placeholder="输入设备局域网 IP（或点击右上角「配对向导」自动扫描）"
        />
        <button type="button" className="soft-button" disabled={connecting} onClick={() => void handleSaveHost()}>
          {connecting ? '检测连接中…' : '检测并连接'}
        </button>
      </div>

      {feedback && (
        <div className={`hw-feedback ${feedback.warn ? 'warn' : ''} ${feedback.kind === 'system1_filtered' ? 'is-s1' : ''}`} role="status">
          <span>{feedback.text}</span>
          <button type="button" onClick={() => setFeedback(null)}>关闭</button>
        </div>
      )}

      {(daemonStatus || lastAutoWatchNote) && (
        <div className="hw-watch-status-bar" role="status" aria-label="持续看屏推送实时状态">
          <div className="hw-watch-metrics">
            <span className={`hw-pill ${daemonStatus?.online ? 'ok' : 'off'}`}>
              {daemonStatus?.online ? '● 看屏守护在线' : '○ 看屏守护待机'}
            </span>
            {daemonStatus && (
              <>
                <span className="hw-watch-stat">累计推送 <b>{daemonStatus.ingestedCount}</b></span>
                <span className="hw-watch-stat is-s1">
                  <Zap size={12} /> System 1 静默过滤 <b>{daemonStatus.filteredBySystem1Count ?? 0}</b>
                </span>
                <span className="hw-watch-stat is-dsh">
                  已唤醒常驻 dsh <b>{daemonStatus.wokenDshCount ?? 0}</b>
                </span>
                <span className="hw-watch-stat">已执行闭环 <b>{daemonStatus.executedCount}</b></span>
              </>
            )}
          </div>
          {(lastAutoWatchNote || daemonStatus?.lastAction) && (
            <div className={`hw-watch-latest outcome-${lastAutoWatchNote?.kind ?? daemonStatus?.lastObserveOutcome ?? 'idle'}`}>
              <strong>
                {lastAutoWatchNote?.kind === 'system1_filtered' || daemonStatus?.lastObserveOutcome === 'system1_filtered'
                  ? '⚡ System 1 静默过滤'
                  : lastAutoWatchNote?.kind === 'dsh_woken' ||
                      lastAutoWatchNote?.kind === 'proposal_created' ||
                      daemonStatus?.lastObserveOutcome === 'dsh_woken' ||
                      daemonStatus?.lastObserveOutcome === 'proposal_created'
                    ? '✦ 已唤醒常驻 dsh'
                    : '最近动态'}
              </strong>
              <span>{lastAutoWatchNote?.message || daemonStatus?.lastAction}</span>
              {(lastAutoWatchNote?.at || daemonStatus?.lastObserveAt) && (
                <small>{lastAutoWatchNote?.at || daemonStatus?.lastObserveAt}</small>
              )}
            </div>
          )}
        </div>
      )}

      <div className="hw-card">
        <div className="hw-card-head">
          <div>
            <strong>主动建议审批队列</strong>
            <div className="hw-card-desc">
              AURA 分析屏幕与日程上下文后会提出有证据的行动建议，每一项写入或执行操作均由你亲手拍板。
            </div>
          </div>
          <span className={`hw-pill ${queueAvailable ? 'ok' : 'off'}`}>
            {queueAvailable
              ? '● 设备加密审批通道在线'
              : status
                ? '● 设备在线（待完成 6 位码配对）'
                : '● 未连接中枢设备'}
          </span>
        </div>

        {queueAvailable === false ? (
          <div className="hw-offline-guide" role="region" aria-label="设备配对引导">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
              <div>
                <h3 style={{ margin: 0 }}>
                  <Sparkles size={15} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                  尚未连接到 AURA 中枢审批队列
                </h3>
                <p style={{ margin: '6px 0 0' }}>
                  主动建议由中枢智能结合记忆与上下文自主涌现，不依赖硬编码规则。请先完成 6 位码加密配对以连接中枢设备。
                </p>
              </div>
              <div className="hw-offline-actions" style={{ marginTop: 0 }}>
                <button type="button" className="primary-button" onClick={device.openPairingWizard}>
                  打开配对向导
                </button>
                <button type="button" className="secondary-button" onClick={() => void refreshAll()}>
                  重新检测连接
                </button>
              </div>
            </div>
          </div>
        ) : queueAvailable === null ? (
          <div role="status" className="hw-sub">正在检查配对提案队列…</div>
        ) : (
          <>
            <div className="hw-host-bar">
              <input
                value={observeText}
                onChange={(e) => setObserveText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !observing) void handleObserveToBoard();
                }}
                placeholder="输入一段消息或工作内容（留空则自动读取当前活动窗口）"
              />
              <button type="button" className="primary-button" disabled={observing} onClick={() => void handleObserveToBoard()}>
                {observing ? '设备分析中…' : '送设备生成建议'}
              </button>
            </div>

            <div className="hw-quick-scenarios">
              <button
                type="button"
                className="soft-button"
                disabled={observing}
                onClick={() =>
                  void handleObserveToBoard({
                    window_title: '微信 - 项目核心群',
                    process_name: 'WeChat.exe',
                    text_excerpt: '提醒：明天下午 15:00 进行 AURA-X5 实机联调与演示彩排，请提前准备 7 寸屏。',
                    preferred_action: 'create_calendar_event',
                  })
                }
              >
                场景体验①：会议提取 → 写日历
              </button>
              <button
                type="button"
                className="soft-button"
                disabled={observing}
                onClick={() =>
                  void handleObserveToBoard({
                    window_title: '项目评审笔记',
                    process_name: 'Code.exe',
                    text_excerpt: '请帮我总结当前项目最值得优先展示的 3 个主动交互场景（简短要点回答）。',
                    preferred_action: 'dispatch_dsh',
                  })
                }
              >
                场景体验②：交给板端深度整理
              </button>
              <button
                type="button"
                className="soft-button"
                disabled={observing}
                onClick={() =>
                  void handleObserveToBoard({
                    window_title: '受控执行通道检查',
                    process_name: 'aura-console.exe',
                    text_excerpt: '需要验证审批后的受控鼠标移动通道，请发起一次安全的无点击鼠标演示。',
                    preferred_action: 'pc_safe_mouse_demo',
                  })
                }
              >
                场景体验③：审批后受控鼠标演示
              </button>
            </div>

            {proposals.length === 0 ? (
              <div className="hw-sub">
                暂无待处理建议。你可以输入一段内容，或点击上方任一场景按钮体验完整审批闭环。
              </div>
            ) : (
              <div className="hw-proposal-list">
                {proposals.slice(0, 6).map((prop) => {
                  const badge = STATUS_BADGE[prop.status] ?? STATUS_BADGE.pending_approval;
                  return (
                    <div
                      key={prop.id}
                      className={`hw-proposal-card ${prop.status === 'pending_approval' ? 'pending' : ''}`}
                    >
                      <div className="hw-proposal-top">
                        <div className="hw-proposal-title-row">
                          <strong>{prop.title}</strong>
                          <span className="hw-pill" style={{ background: badge.bg, color: badge.color }}>
                            {badge.label}
                          </span>
                          <span className="hw-sub" style={{ marginTop: 0 }}>
                            {ACTION_LABEL[prop.action_type] ?? prop.action_type}
                          </span>
                        </div>
                        <span className="hw-sub" style={{ marginTop: 0 }}>
                          {prop.approved_by ? `审批来源：${prop.approved_by}` : prop.created_at.slice(11, 19)}
                        </span>
                      </div>
                      <div className="hw-proposal-summary">{prop.summary}</div>
                      {actionPreview(prop) && (
                        <div style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', fontSize: 12.5 }}>
                          {actionPreview(prop)}
                        </div>
                      )}
                      {prop.status === 'approved' && localActions.has(prop.action_type) && (
                        <div>
                          <button
                            type="button"
                            className="soft-button"
                            disabled={executedIdsRef.current.has(JSON.stringify([activeUrl, prop.id]))}
                            onClick={() => void executeApprovedProposal(prop, activeUrl).then(() => refreshAll())}
                          >
                            在此电脑执行（{ACTION_LABEL[prop.action_type]}）
                          </button>
                        </div>
                      )}
                      {prop.result_text && (
                        <div style={{ fontSize: 12, color: prop.status === 'failed' ? '#fca5a5' : '#6ee7b7' }}>
                          执行回执：{prop.result_text}
                        </div>
                      )}
                      {prop.dsh_output && <pre className="hw-proposal-output">{prop.dsh_output}</pre>}
                      {prop.status === 'pending_approval' &&
                        prop.action_type === 'create_calendar_event' &&
                        !hasValidSchedule(prop) &&
                        (() => {
                          const draft = getScheduleDraft(prop);
                          return (
                            <div className="hw-draft-row">
                              <input
                                aria-label="补全日历标题"
                                value={draft.title}
                                onChange={(e) =>
                                  setScheduleDrafts((prev) => ({
                                    ...prev,
                                    [prop.id]: { ...draft, title: e.target.value },
                                  }))
                                }
                                placeholder="日程标题"
                                style={{ flex: '1 1 160px' }}
                              />
                              <input
                                aria-label="补全日历日期"
                                type="date"
                                value={draft.date}
                                onChange={(e) =>
                                  setScheduleDrafts((prev) => ({
                                    ...prev,
                                    [prop.id]: { ...draft, date: e.target.value },
                                  }))
                                }
                              />
                              <input
                                aria-label="补全日历时间"
                                type="time"
                                value={draft.start}
                                onChange={(e) =>
                                  setScheduleDrafts((prev) => ({
                                    ...prev,
                                    [prop.id]: { ...draft, start: e.target.value },
                                  }))
                                }
                              />
                              <button type="button" className="soft-button" onClick={() => void handleSaveScheduleDraft(prop)}>
                                保存日程时间
                              </button>
                            </div>
                          );
                        })()}
                      {prop.status === 'pending_approval' && (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 2, flexWrap: 'wrap' }}>
                          <button
                            type="button"
                            className="soft-button"
                            disabled={!hasValidSchedule(prop)}
                            style={{ background: 'rgba(16, 185, 129, 0.22)', borderColor: '#34d399', color: '#a7f3d0' }}
                            onClick={() => void handleDecide(prop, 'approve')}
                          >
                            批准并执行（{prop.action_label}）
                          </button>
                          <button type="button" className="soft-button" onClick={() => void handleDecide(prop, 'reject')}>
                            拒绝
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </div>

      <div className="hw-metrics-grid">
        <div className="hw-metric-tile">
          <small>视觉识别帧率</small>
          <strong>
            {!status
              ? '未连接设备'
              : effectiveVisionFps
                ? `${Number(effectiveVisionFps).toFixed(1)} FPS`
                : '待机就绪（按需唤醒）'}
          </strong>
        </div>
        <div className="hw-metric-tile">
          <small>离线识屏文字</small>
          <strong>
            {!status
              ? '未连接设备'
              : status.edge_ai?.offline_ocr_ready
                ? `就绪${status.edge_ai.last_ocr_ms ? ` (${status.edge_ai.last_ocr_ms}ms)` : ''}`
                : '待机就绪'}
          </strong>
        </div>
        <div className="hw-metric-tile">
          <small>板端常驻大脑 (dsh :3081)</small>
          <strong>
            {!status
              ? '未连接设备'
              : boardDshActive === true
                ? '常驻在线 (:3081)'
                : boardDshActive === false
                  ? '未检测到 :3081'
                  : '等待配对检测'}
          </strong>
        </div>
        <div className="hw-metric-tile">
          <small>今日沉淀记录</small>
          <strong>{review ? `${review.total_observations} 条` : status ? '0 条' : '--'}</strong>
        </div>
      </div>

      <div className="hw-review-box">
        <h3>今日复盘摘要</h3>
        <p>{review ? review.review_text : '连接 AURA-X5 设备后，这里会自动汇总今天的专注片段与复盘亮点。'}</p>
        {review && review.highlights.length > 0 && (
          <ul>
            {review.highlights.map((h, i) => (
              <li key={i}>{h}</li>
            ))}
          </ul>
        )}
      </div>

      <div className="hw-footer-bar">
        <button type="button" className="soft-button" onClick={onSchedule}>新建日程</button>
        <span role="status">
          {calendar?.online
            ? '日历已同步到 7 寸触屏'
            : calendar?.configured
              ? calendar.error ?? '正在同步日历'
              : '触屏日历尚未配对'}
          {calendar?.lastSynced && ` · 上次同步 ${new Date(calendar.lastSynced).toLocaleString('zh-CN')}`}
          {boardDshActive ? ' · 板端深度助手在线' : ''}
        </span>
      </div>
    </section>
  );
}
