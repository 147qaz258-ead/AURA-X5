import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlarmClock,
  Camera,
  CheckCircle2,
  Compass,
  Cpu,
  FlipHorizontal2,
  GitBranch,
  Layers,
  LoaderCircle,
  RefreshCw,
  Send,
  ShieldCheck,
  Sliders,
  SlidersHorizontal,
  Sparkles,
  Wrench,
  Zap,
} from 'lucide-react';
import { normalizeHubUrlInput, useAuraDevice } from '../context/AuraDeviceContext';
import { api } from '../lib/api';
import { isoDate } from '../lib/calendar';
import {
  type AgentChatTurn,
  type AgentHubOverview,
  type AgentToolCallRecord,
  type AgentWhiteBoxEvent,
  type PlaygroundStation,
  cancelAgentWakeup,
  fetchAgentOverview,
  getAuraHubBaseUrl,
  scheduleAgentWakeup,
  sendAgentChat,
  setAuraHubBaseUrl,
  triggerCameraAction,
  triggerMemoryConsolidate,
  triggerProactivePulse,
  triggerServoAction,
  updateBoardHardwarePolicy,
} from '../lib/auraConsole';
import { humanizeError, sanitizeAgentDisplayText } from '../lib/errorTranslator';
import { DecisionTimelinePanel } from './DecisionTimelinePanel';
import { MarkdownContent } from './MarkdownContent';
import './agentStudio.css';

interface AgentStudioPanelProps {
  onClose?: () => void;
  embedded?: boolean;
}

interface PendingChatTurn {
  id: string;
  ts: number;
  time: string;
  userText: string;
  status: 'sending' | 'error';
  errorMessage?: string;
}

function formatClockNow(): string {
  const now = new Date();
  const hh = String(now.getHours()).padStart(2, '0');
  const mm = String(now.getMinutes()).padStart(2, '0');
  const ss = String(now.getSeconds()).padStart(2, '0');
  return `${hh}:${mm}:${ss}`;
}

type StudioSide = 'playground' | 'whitebox';
type RightRailTab = 'timeline' | 'runtime' | 'servo' | 'events';

const DEFAULT_ATOMIC_TOOLS = [
  'read_body_context',
  'screen_surface',
  'body_feedback',
  'sleep_silent',
] as const;

const ATOMIC_TOOL_DESC: Record<string, string> = {
  read_body_context: '读取板端传感器、日程、记忆与安全带预算',
  screen_surface: '控制 7 寸屏输出（ACTION_CARD / TIMELINE_NOTE / STANDBY）',
  body_feedback: '驱动云台舵机姿态与 7 寸屏具身表情',
  sleep_silent: '显式静默不打扰并写入黑匣子轨迹',
};

function stationCoord(id: string): { x: number; y: number; color: string; icon: string } {
  switch (id) {
    case 'resident_dsh':
      return { x: 50, y: 48, color: '#38bdf8', icon: '✦' };
    case 'system1_gate':
      return { x: 20, y: 24, color: '#34d399', icon: '⚡' };
    case 'memory_agent':
      return { x: 80, y: 24, color: '#a78bfa', icon: '📚' };
    case 'servo_controller':
      return { x: 22, y: 78, color: '#fbbf24', icon: '🧭' };
    case 'camera_controller':
      return { x: 50, y: 84, color: '#22d3ee', icon: '👁️' };
    case 'scheduler':
      return { x: 78, y: 78, color: '#fb7185', icon: '⏰' };
    default:
      return { x: 50, y: 14, color: '#60a5fa', icon: '🤖' };
  }
}

function formatCameraPowerLabel(state?: string | null, policy?: string | null): string {
  if (state === 'blocked') return '隐私/安全关闭';
  if (state === 'streaming') return '观察/推流中';
  if (state === 'waking') return '正在唤醒';
  return policy === 'always_on' ? '等待画面' : '休眠省电（按需唤醒）';
}

function formatCameraActionLabel(action?: string | null): string {
  switch (action) {
    case 'open':
      return '唤醒摄像头';
    case 'close':
      return '休眠关闭摄像头';
    case 'capture':
      return '抓拍画面';
    case 'start_follow':
      return '开启视觉跟随';
    case 'stop_follow':
      return '停止视觉跟随';
    case 'policy':
      return '切换摄像头策略';
    case 'safety_shutdown':
      return '隐私/急停强制关闭';
    default:
      return action || '摄像头操作';
  }
}

function formatServoOwner(owner?: string | null): string {
  if (!owner || owner === 'none') return '空闲';
  if (owner === 'agent' || owner === 'dsh_central_brain') return '常驻大脑控制';
  if (owner === 'desktop_console') return '桌面端手动';
  if (owner === 'face_follow') return '人脸跟随';
  return owner;
}

function formatFollowMode(mode?: string | null): string {
  if (!mode || mode === 'idle') return '待机';
  if (mode === 'auto') return '自动跟随';
  if (mode === 'manual') return '手动模式';
  if (mode === 'paused') return '已暂停';
  return mode;
}

function formatSourceLabel(source: string): string {
  switch (source) {
    case 'desktop_studio':
    case 'console':
      return '我';
    case 'voice':
      return '语音';
    case 'wakeup_scheduler':
      return '定时唤醒';
    case 'proactive_pulse':
    case 'user_request':
      return '主动汇报';
    default:
      return source || '我';
  }
}

function humanizeToolCall(tc: AgentToolCallRecord): string {
  const args = tc.arguments ?? {};
  switch (tc.name) {
    case 'read_body_context':
      return `🔍 读取板端上下文与安全带预算${args.memory_query ? `（「${String(args.memory_query).slice(0, 14)}」）` : ''}`;
    case 'screen_surface': {
      const mode = String(args.mode || '');
      const title = args.title ? `：${String(args.title).slice(0, 20)}` : '';
      if (mode === 'ACTION_CARD') return `🖥️ 7 寸屏弹卡${title}`;
      if (mode === 'TIMELINE_NOTE') return `📝 静默写入时间线${title}`;
      if (mode === 'STANDBY') return '🖥️ 7 寸屏恢复待机';
      return `🖥️ 控制 7 寸屏 (${mode || 'surface'})`;
    }
    case 'body_feedback': {
      const parts: string[] = [];
      if (args.servo_angle != null) parts.push(`云台 ${args.servo_angle}°`);
      if (args.servo_delta_deg != null) parts.push(`转动 ${Number(args.servo_delta_deg) > 0 ? '+' : ''}${args.servo_delta_deg}°`);
      if (args.servo_motion) parts.push(`动作 ${String(args.servo_motion)}`);
      if (args.expression) parts.push(`表情 ${String(args.expression)}`);
      return `🤖 具身反馈${parts.length ? `（${parts.join(' · ')}）` : ''}`;
    }
    case 'sleep_silent':
      return `🤫 保持静默${args.reason ? `：${String(args.reason).slice(0, 24)}` : ''}`;
    default:
      return `⚡ ${tc.name}`;
  }
}

export function AgentStudioPanel({ onClose, embedded = false }: AgentStudioPanelProps) {
  const device = useAuraDevice();
  const [hubUrl, setHubUrl] = useState(() => device.hubUrl || getAuraHubBaseUrl());
  const [activeUrl, setActiveUrl] = useState(() => device.hubUrl || getAuraHubBaseUrl());
  const [side, setSide] = useState<StudioSide>(() => {
    try {
      return window.sessionStorage.getItem('aura.studio.side') === 'playground' ? 'playground' : 'whitebox';
    } catch {
      return 'whitebox';
    }
  });
  const [mobileWbPane, setMobileWbPane] = useState<'chat' | 'rail'>('chat');
  const [railTab, setRailTab] = useState<RightRailTab>('timeline');
  const [eventFilter, setEventFilter] = useState<string>('all');
  const [overview, setOverview] = useState<AgentHubOverview | null>(null);
  const [connStatus, setConnStatus] = useState<'checking' | 'online' | 'offline'>('checking');
  const [connecting, setConnecting] = useState(false);
  const [chatInput, setChatInput] = useState('');
  const [sending, setSending] = useState(false);
  const [pendingTurns, setPendingTurns] = useState<PendingChatTurn[]>([]);
  const [confirmedTurns, setConfirmedTurns] = useState<AgentChatTurn[]>([]);
  const [feedback, setFeedback] = useState('');
  const [wakeupGoal, setWakeupGoal] = useState('');
  const [wakeupSec, setWakeupSec] = useState('60');
  const [customServoAngle, setCustomServoAngle] = useState('150');
  const [pulsing, setPulsing] = useState(false);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    try {
      window.sessionStorage.setItem('aura.studio.side', side);
    } catch {
      // ignore storage errors
    }
  }, [side]);

  const poll = useCallback(async () => {
    const data = await fetchAgentOverview(activeUrl);
    if (data) {
      setOverview(data);
      setConnStatus('online');
      // Prune confirmedTurns already returned by server overview so state stays compact
      const serverIds = new Set((data.turns ?? []).map((t) => t.id));
      if (serverIds.size > 0) {
        setConfirmedTurns((prev) => prev.filter((t) => !serverIds.has(t.id)));
      }
    } else {
      setConnStatus('offline');
    }
  }, [activeUrl]);

  useEffect(() => {
    if (device.hubUrl && device.hubUrl !== activeUrl) {
      setHubUrl(device.hubUrl);
      setActiveUrl(device.hubUrl);
    }
  }, [device.hubUrl, activeUrl]);

  useEffect(() => {
    void poll();
    const timer = window.setInterval(() => void poll(), 2500);
    return () => window.clearInterval(timer);
  }, [poll]);

  const handleApplyUrl = async () => {
    const clean = normalizeHubUrlInput(hubUrl);
    if (!clean) {
      setFeedback('请输入有效的设备局域网 IP（或点击「配对向导」自动扫描）');
      return;
    }
    setConnecting(true);
    setHubUrl(clean);
    setAuraHubBaseUrl(clean);
    setActiveUrl(clean);
    setConnStatus('checking');
    setFeedback(`正在检测 ${clean} 的连接状态…`);
    const res = await device.connectToHost(clean);
    setFeedback(res.message);
    if (res.ok) {
      await poll();
    } else {
      setConnStatus('offline');
    }
    setConnecting(false);
  };

  const handleToggleAutoChoreo = async () => {
    const next = !overview?.models.auto_servo_choreography;
    try {
      const res = await updateBoardHardwarePolicy({ auto_servo_choreography: next }, activeUrl);
      if (res.ok) {
        setFeedback(next ? '已开启云台自动动作编排' : '已关闭自动编排（云台仅响应常驻大脑或手动控制）');
        await poll();
      } else {
        setFeedback(humanizeError(res.error || '更新失败', { endpoint: activeUrl, action: '更新云台策略' }));
      }
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: '更新云台策略' }));
    }
  };

  const handleToggleCameraPolicy = async () => {
    const cur = overview?.camera?.policy ?? overview?.models.camera_control_policy ?? 'agent_only';
    const next = cur === 'agent_only' ? 'always_on' : 'agent_only';
    try {
      const res = await updateBoardHardwarePolicy({ camera_control_policy: next }, activeUrl);
      if (res.ok) {
        setFeedback(
          next === 'agent_only'
            ? '摄像头已交由板端按需托管：空闲休眠省电，观察或跟随时自动唤醒'
            : '摄像头已切换为常驻推流模式',
        );
        await poll();
      } else {
        setFeedback(humanizeError(res.error || '更新失败', { endpoint: activeUrl, action: '更新摄像头策略' }));
      }
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: '更新摄像头策略' }));
    }
  };

  const handleQuickCameraAction = async (
    op: 'open' | 'close' | 'start_follow' | 'stop_follow',
    label: string,
    durationS?: number,
  ) => {
    try {
      const res = await triggerCameraAction(
        {
          op,
          duration_s: durationS,
          close_when_idle: op === 'stop_follow',
          actor: 'desktop_console',
          owner: op === 'open' ? 'manual' : 'agent',
          reason: label,
        },
        activeUrl,
      );
      setFeedback(res.ok ? `已执行：${label}` : humanizeError(res.error, { action: label }));
      await poll();
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: label }));
    }
  };

  const collectTodayCalendarContext = async () => {
    try {
      const todayStr = isoDate(new Date());
      const day = await api.getDay(todayStr);
      return (day?.events ?? []).map((e) => ({
        date: e.date,
        start_time: e.start,
        title: e.title,
      }));
    } catch {
      return [];
    }
  };

  const sendPrompt = async (rawText: string, reuseTurnId?: string) => {
    const text = rawText.trim();
    if (!text || sending) return;
    setSending(true);
    setFeedback('');

    const turnId = reuseTurnId || `pending-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const nowSec = Date.now() / 1000;
    const nowClock = formatClockNow();

    setPendingTurns((prev) => {
      const nextEntry: PendingChatTurn = {
        id: turnId,
        ts: nowSec,
        time: nowClock,
        userText: text,
        status: 'sending',
      };
      if (reuseTurnId) {
        return prev.map((item) => (item.id === reuseTurnId ? nextEntry : item));
      }
      return [...prev, nextEntry];
    });

    try {
      if (connStatus !== 'online') {
        setPendingTurns((prev) =>
          prev.map((item) =>
            item.id === turnId
              ? {
                  ...item,
                  status: 'error',
                  errorMessage: '尚未连接到 RDK X5 板端服务，消息已保留。请先连接设备后再点击「重试发送」。',
                }
              : item,
          ),
        );
        return;
      }

      const clientTodayEvents = await collectTodayCalendarContext();
      const res = await sendAgentChat(
        text,
        {
          source: 'desktop_studio',
          clientTodayEvents,
        },
        activeUrl,
      );

      if (res.ok && (res.turn || res.reply)) {
        const confirmed: AgentChatTurn = res.turn ?? {
          id: `turn-${Date.now()}`,
          ts: Date.now() / 1000,
          time: formatClockNow(),
          source: 'desktop_studio',
          user_text: text,
          final_reply: res.reply || '',
          ok: true,
          error: '',
          model_tier: 'resident_dsh',
          model_name: overview?.resident_dsh?.model || 'resident_dsh',
          total_ms: 0,
          tool_calls: [],
        };
        setConfirmedTurns((prev) => [...prev.filter((t) => t.id !== confirmed.id), confirmed]);
        setPendingTurns((prev) => prev.filter((item) => item.id !== turnId));
        await poll();
      } else {
        const msg = humanizeError(res.turn?.error || res.error || '板端常驻大脑未返回回复', {
          endpoint: activeUrl,
          action: '唤醒常驻 dsh 对话',
        });
        setPendingTurns((prev) =>
          prev.map((item) =>
            item.id === turnId
              ? { ...item, status: 'error', errorMessage: msg }
              : item,
          ),
        );
      }
    } catch (err) {
      const msg = humanizeError(err, {
        endpoint: activeUrl,
        action: '发送消息至板端常驻 dsh',
      });
      setPendingTurns((prev) =>
        prev.map((item) =>
          item.id === turnId
            ? { ...item, status: 'error', errorMessage: msg }
            : item,
        ),
      );
    } finally {
      setSending(false);
      if (typeof chatEndRef.current?.scrollIntoView === 'function') {
        chatEndRef.current.scrollIntoView({ behavior: 'smooth' });
      }
    }
  };

  const handleSendChat = async () => {
    const text = chatInput.trim();
    if (!text || sending) return;
    setChatInput('');
    await sendPrompt(text);
  };

  const handleRestorePendingTurn = (turn: PendingChatTurn) => {
    setChatInput(turn.userText);
    setPendingTurns((prev) => prev.filter((item) => item.id !== turn.id));
  };

  const handleScheduleWakeup = async () => {
    const goal = wakeupGoal.trim();
    const sec = Number(wakeupSec);
    if (!goal || !Number.isFinite(sec) || sec < 1) {
      setFeedback('请输入提醒内容与大于 0 的等待秒数');
      return;
    }
    try {
      const res = await scheduleAgentWakeup({ goal, after_seconds: sec }, activeUrl);
      if (res.ok) {
        setWakeupGoal('');
        setFeedback(`已设定 ${sec} 秒后唤醒常驻 dsh：${goal}`);
        await poll();
      } else {
        setFeedback(humanizeError(res.error, { endpoint: activeUrl, action: '设定提醒' }));
      }
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: '设定提醒' }));
    }
  };

  const handleConsolidate = async () => {
    setFeedback('正在整理并浓缩近期记忆…');
    try {
      const res = await triggerMemoryConsolidate(12, activeUrl);
      setFeedback(res.ok ? `记忆整理完成（回顾 ${res.reviewed_count ?? 0} 条）` : humanizeError(res.error, { action: '记忆整理' }));
      await poll();
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: '记忆整理' }));
    }
  };

  const handleServoTest = async (angle: number, label: string) => {
    try {
      const res = await triggerServoAction({ angle, reason: `手动调整朝向:${label}`, actor: 'desktop_console' }, activeUrl);
      setFeedback(res.ok ? `云台已转向 ${res.angle}°` : humanizeError(res.error, { action: '云台控制' }));
      await poll();
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: '云台控制' }));
    }
  };

  const handleProactivePulse = async () => {
    if (pulsing) return;
    setPulsing(true);
    setFeedback('正在唤醒板端常驻 dsh 结合记忆与日程生成汇报…');
    try {
      const clientTodayEvents = await collectTodayCalendarContext();
      const res = await triggerProactivePulse(
        { reason: 'user_request', force_speak: true, client_today_events: clientTodayEvents },
        activeUrl,
      );
      setFeedback(
        res.ok && res.reply
          ? `常驻 dsh 汇报：${sanitizeAgentDisplayText(res.reply)}`
          : humanizeError(res.error || '板端常驻 dsh 未响应', { action: '主动汇报' }),
      );
      await poll();
    } catch (err) {
      setFeedback(humanizeError(err, { endpoint: activeUrl, action: '主动汇报' }));
    } finally {
      setPulsing(false);
    }
  };

  const events = overview?.events ?? [];
  const serverTurns = overview?.turns ?? [];
  const stations = overview?.playground.stations ?? [];
  const dynamicAgents = overview?.playground.dynamic_agents ?? [];
  const servoTrace = overview?.servo.trace ?? [];
  const cameraTrace = overview?.camera?.trace ?? [];
  const cameraStatus = overview?.camera?.status;
  const cameraPolicy = overview?.camera?.policy ?? overview?.models.camera_control_policy ?? 'agent_only';
  const wakeups = overview?.wakeups ?? [];
  const residentDsh = overview?.resident_dsh;
  const system1Gate = overview?.system1_gate;
  const safetyBelt = overview?.safety_belt ?? residentDsh?.safety_belt ?? null;
  const screenState = overview?.screen_state;
  const blackboxTraces = overview?.blackbox_traces ?? [];

  const mergedTurns = useMemo(() => {
    const map = new Map<string, AgentChatTurn>();
    for (const t of serverTurns) map.set(t.id, t);
    for (const t of confirmedTurns) map.set(t.id, t);
    return [...map.values()].sort((a, b) => a.ts - b.ts);
  }, [serverTurns, confirmedTurns]);

  const chatTimeline = useMemo(() => {
    const items: Array<
      | { kind: 'turn'; ts: number; data: AgentChatTurn }
      | { kind: 'pending'; ts: number; data: PendingChatTurn }
    > = [];
    for (const t of mergedTurns) items.push({ kind: 'turn', ts: t.ts, data: t });
    for (const pt of pendingTurns) items.push({ kind: 'pending', ts: pt.ts, data: pt });
    return items.sort((a, b) => a.ts - b.ts);
  }, [mergedTurns, pendingTurns]);

  const latestMemoryCarry = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i -= 1) {
      const ev = events[i];
      if (ev.agent === 'memory_agent' && (ev.kind === 'memory_ingest' || ev.kind === 'memory_ingest_start')) {
        return {
          summary: ev.summary,
          thumb: typeof ev.detail?.thumbnail_b64 === 'string' ? ev.detail.thumbnail_b64 : '',
          time: ev.time,
          active: ev.status === 'running' || Date.now() / 1000 - ev.ts <= 18,
        };
      }
    }
    return null;
  }, [events]);

  const filteredEvents = useMemo(() => {
    const rev = [...events].reverse();
    if (eventFilter === 'all') return rev;
    return rev.filter((e) => e.agent === eventFilter);
  }, [events, eventFilter]);

  const servoAngle = overview?.servo.status.angle ?? 90;
  const registeredTools = residentDsh?.tools?.length ? residentDsh.tools : [...DEFAULT_ATOMIC_TOOLS];
  const dshModelLabel = [residentDsh?.provider, residentDsh?.model].filter(Boolean).join(' / ') || '板端环境变量配置';

  useEffect(() => {
    if (side === 'whitebox' && typeof chatEndRef.current?.scrollIntoView === 'function') {
      chatEndRef.current.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [side, chatTimeline.length]);

  const openStationInWhitebox = (stationId: string) => {
    setSide('whitebox');
    if (stationId === 'servo_controller' || stationId === 'camera_controller') {
      setRailTab('servo');
    } else if (stationId === 'resident_dsh' || stationId === 'system1_gate') {
      setRailTab('timeline');
    } else {
      setRailTab('events');
      setEventFilter(stationId);
    }
  };

  return (
    <section className={`agent-studio ${embedded ? 'is-embedded' : ''}`} aria-label="AURA 常驻大脑工作台与决策闭环">
      <header className="studio-topbar">
        <div className="studio-title">
          <Sparkles size={18} />
          <div>
            <strong>AURA 常驻大脑工作台</strong>
            <small>
              {connStatus === 'checking'
                ? '正在检测 RDK X5 设备连接…'
                : connStatus === 'offline'
                  ? '设备未连接 · 请通过配对向导或局域网 IP 连接 RDK X5'
                  : `已连接 · 常驻 dsh (:${residentDsh?.port ?? 3081}) ${residentDsh?.online ? '在线' : '离线'} · 模型 ${dshModelLabel}`}
            </small>
          </div>
        </div>

        <div className="studio-model-bar" role="group" aria-label="板端真实运行状态与硬件策略">
          <button
            type="button"
            className={`studio-chip ${residentDsh?.online ? 'active' : ''}`}
            onClick={() => {
              setSide('whitebox');
              setRailTab('runtime');
            }}
            title="查看板端唯一常驻大脑 (dsh :3081) 真实运行态与安全带配额"
          >
            <Cpu size={14} />
            常驻 dsh :{residentDsh?.port ?? 3081} · {residentDsh?.online ? '在线' : connStatus === 'online' ? '离线' : '--'}
          </button>
          <button
            type="button"
            className={`studio-chip ${!overview?.models.auto_servo_choreography ? 'active-warn' : ''}`}
            onClick={() => void handleToggleAutoChoreo()}
            title="关闭自动编排后，云台仅响应常驻大脑或手动控制"
          >
            <Compass size={14} /> 云台：{overview?.models.auto_servo_choreography ? '自动编排开' : '仅大脑决策'}
          </button>
          <button
            type="button"
            className={`studio-chip ${cameraPolicy === 'agent_only' ? 'active-warn' : 'active'}`}
            onClick={() => void handleToggleCameraPolicy()}
            title="智能体接管模式下，摄像头平时休眠省电，仅按需唤醒"
          >
            <Camera size={14} /> 摄像头：{cameraPolicy === 'agent_only' ? '按需托管' : '常驻开启'}
          </button>
        </div>

        <div className="studio-actions">
          <button
            type="button"
            className="studio-chip"
            disabled={pulsing || connStatus !== 'online'}
            onClick={() => void handleProactivePulse()}
            title="唤醒板端常驻 dsh 结合近期记忆与日程主动汇报"
          >
            <Sparkles size={14} /> {pulsing ? '汇报中...' : '主动汇报'}
          </button>
          <button
            type="button"
            className="studio-flip-btn"
            onClick={() => setSide(side === 'playground' ? 'whitebox' : 'playground')}
          >
            <FlipHorizontal2 size={15} />
            {side === 'playground' ? '返回对话与闭环视图' : '展开具身工位地图'}
          </button>
          <div className="studio-url-box">
            <input
              aria-label="设备节点地址"
              value={hubUrl}
              onChange={(e) => setHubUrl(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleApplyUrl();
              }}
            />
            <button type="button" disabled={connecting} onClick={() => void handleApplyUrl()} title="检测并连接设备">
              <RefreshCw size={13} className={connecting ? 'spin' : ''} /> {connecting ? '检测中' : '连接'}
            </button>
          </div>
          <button type="button" className="soft-button" onClick={device.openPairingWizard}>
            <SlidersHorizontal size={13} /> 配对向导
          </button>
          {onClose && !embedded && (
            <button type="button" className="soft-button" onClick={onClose}>
              返回日历
            </button>
          )}
        </div>
      </header>

      {connStatus === 'offline' && (
        <div className="studio-offline-strip" role="status">
          <span>RDK X5 暂未连接 · 桌面端不另起本地平行大脑，请通过配对向导连接真机以实时查看黑匣子轨迹并与常驻 dsh 对话。</span>
          <div className="studio-offline-actions">
            <button type="button" onClick={device.openPairingWizard}>打开配对向导</button>
            <button type="button" onClick={() => void poll()}>重新检测</button>
          </div>
        </div>
      )}

      {feedback && (
        <div className="studio-feedback" role="status">
          <span>{feedback}</span>
          <button type="button" onClick={() => setFeedback('')}>关闭</button>
        </div>
      )}

      {side === 'playground' ? (
        <div className="playground-stage">
          <div className="playground-map" aria-label="板端白盒工位实时地图">
            <svg className="playground-paths" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <defs>
                <radialGradient id="parkGlow" cx="50%" cy="50%" r="55%">
                  <stop offset="0%" stopColor="rgba(56,189,248,0.16)" />
                  <stop offset="100%" stopColor="rgba(15,23,42,0)" />
                </radialGradient>
              </defs>
              <rect x="0" y="0" width="100" height="100" fill="url(#parkGlow)" />
              <line x1="50" y1="48" x2="20" y2="24" className={`park-road ${stations.find((s) => s.id === 'system1_gate')?.state === 'active' ? 'road-live' : ''}`} />
              <line x1="50" y1="48" x2="80" y2="24" className={`park-road ${stations.find((s) => s.id === 'memory_agent')?.state === 'active' ? 'road-live' : ''}`} />
              <line x1="50" y1="48" x2="22" y2="78" className={`park-road ${stations.find((s) => s.id === 'servo_controller')?.state === 'active' ? 'road-live' : ''}`} />
              <line x1="50" y1="48" x2="50" y2="84" className={`park-road ${stations.find((s) => s.id === 'camera_controller')?.state === 'active' ? 'road-live' : ''}`} />
              <line x1="50" y1="48" x2="78" y2="78" className={`park-road ${stations.find((s) => s.id === 'scheduler')?.state === 'active' ? 'road-live' : ''}`} />
              <circle cx="50" cy="48" r="14" className="park-plaza-ring" />
            </svg>

            {(stations.length
              ? stations
              : ([
                  { id: 'resident_dsh', label: '常驻中心大脑 (dsh)', state: 'idle', last_summary: '等待连接 RDK X5', last_ts: 0, detail: {} },
                  { id: 'system1_gate', label: '端侧看屏快筛 (System 1)', state: 'idle', last_summary: '未开启（直通中心大脑）', last_ts: 0, detail: {} },
                  { id: 'memory_agent', label: '记忆工坊', state: 'idle', last_summary: '等待记忆流', last_ts: 0, detail: {} },
                  { id: 'servo_controller', label: '舵机与朝向云台', state: 'idle', last_summary: '90° 正中', last_ts: 0, detail: {} },
                  { id: 'camera_controller', label: '视觉感知眼', state: 'idle', last_summary: '休眠省电（按需唤醒）', last_ts: 0, detail: {} },
                  { id: 'scheduler', label: '自唤醒钟楼', state: 'idle', last_summary: '暂无定时唤醒', last_ts: 0, detail: {} },
                ] as PlaygroundStation[])
            ).map((st) => {
              const pos = stationCoord(st.id);
              return (
                <button
                  key={st.id}
                  type="button"
                  className={`park-station state-${st.state}`}
                  style={{ left: `${pos.x}%`, top: `${pos.y}%`, ['--station-accent' as string]: pos.color }}
                  onClick={() => openStationInWhitebox(st.id)}
                >
                  <div className="station-head">
                    <span className="station-avatar" aria-hidden="true">{pos.icon}</span>
                    <strong>{st.label}</strong>
                    <em className={`station-dot dot-${st.state}`} />
                  </div>
                  <p className="station-summary">{sanitizeAgentDisplayText(st.last_summary)}</p>

                  {st.id === 'resident_dsh' && (
                    <small className="station-meta">
                      端口 :{residentDsh?.port ?? 3081} · {registeredTools.length} 个原子工具
                      {safetyBelt ? ` · 配额 ${safetyBelt.hourly_used}/${safetyBelt.hourly_limit}` : ''}
                    </small>
                  )}

                  {st.id === 'system1_gate' && (
                    <small className="station-meta">
                      端口 :{system1Gate?.port ?? 18083} · {system1Gate?.enabled ? '快筛在线' : '未开启（直通大脑）'}
                    </small>
                  )}

                  {st.id === 'memory_agent' && latestMemoryCarry && (
                    <div className={`memory-carrier ${latestMemoryCarry.active ? 'carrying' : ''}`}>
                      {latestMemoryCarry.thumb ? (
                        <img
                          src={`data:image/jpeg;base64,${latestMemoryCarry.thumb}`}
                          alt="记忆智能体搬运中的真实画面"
                          className="carry-thumb"
                        />
                      ) : (
                        <span className="carry-crate">📦</span>
                      )}
                      <span>{latestMemoryCarry.time} 搬运入库</span>
                    </div>
                  )}

                  {st.id === 'servo_controller' && (
                    <div className="servo-mini-dial">
                      <span className="dial-track">
                        <i style={{ left: `${Math.max(0, Math.min(100, ((servoAngle - 30) / 120) * 100))}%` }} />
                      </span>
                      <small>{servoAngle}° · 控制权：{formatServoOwner(overview?.servo.status.owner)}</small>
                    </div>
                  )}

                  {st.id === 'camera_controller' && (
                    <small className="station-meta">
                      状态：{formatCameraPowerLabel(cameraStatus?.power_state, cameraPolicy)}
                    </small>
                  )}

                  {st.id === 'scheduler' && (
                    <small className="station-meta">
                      待唤醒：{wakeups.filter((w) => w.status === 'scheduled').length} 项
                    </small>
                  )}

                  {st.id === 'memory_agent' && (
                    <small className="station-meta">
                      统一记忆库：{overview?.memory_service.stored_memories ?? overview?.recent_memories.length ?? 0} 条
                    </small>
                  )}
                </button>
              );
            })}

            {dynamicAgents.length > 0 && (
              <div className="dynamic-subagents-bar" aria-label="动态子智能体">
                <span>子智能体：</span>
                {dynamicAgents.map((sub) => (
                  <button
                    key={sub.id}
                    type="button"
                    className={`subagent-pill state-${sub.state}`}
                    onClick={() => openStationInWhitebox('all')}
                  >
                    🤖 {sub.label} · {sub.last_summary.slice(0, 26)}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="playground-bottom-bar">
            {mergedTurns.length > 0 && (
              <div className="playground-latest-reply">
                <div className="playground-latest-reply-head">
                  <strong>常驻 dsh 最新回复（{mergedTurns[mergedTurns.length - 1].time}）</strong>
                  <button type="button" className="wb-expand-btn" onClick={() => setSide('whitebox')}>
                    展开完整对话与决策时间线
                  </button>
                </div>
                <p>{sanitizeAgentDisplayText(mergedTurns[mergedTurns.length - 1].final_reply || mergedTurns[mergedTurns.length - 1].error || '')}</p>
              </div>
            )}
            <div className="playground-quick-chat">
              <input
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void handleSendChat();
                }}
                placeholder="直接向板端常驻 dsh 发送消息验证…"
              />
              <button type="button" className="primary-btn" disabled={sending} onClick={() => void handleSendChat()}>
                <Send size={14} /> {sending ? '等待 dsh 回复...' : '发送'}
              </button>
              <button type="button" className="soft-button" disabled={connStatus !== 'online'} onClick={() => void handleConsolidate()}>
                <Layers size={14} /> 记忆浓缩
              </button>
            </div>
            <div className="playground-ticker">
              <Activity size={14} />
              <span>
                {events.length
                  ? `最新事件 [${events[events.length - 1].time}] ${sanitizeAgentDisplayText(events[events.length - 1].summary)}`
                  : '等待 RDK X5 实时事件流'}
              </span>
            </div>
          </div>
        </div>
      ) : (
        <div className={`whitebox-stage mobile-pane-${mobileWbPane}`}>
          <div className="wb-mobile-switcher" role="tablist" aria-label="移动端视图切换">
            <button
              type="button"
              role="tab"
              aria-selected={mobileWbPane === 'chat'}
              className={mobileWbPane === 'chat' ? 'active' : ''}
              onClick={() => setMobileWbPane('chat')}
            >
              常驻大脑对话（{chatTimeline.length}）
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mobileWbPane === 'rail'}
              className={mobileWbPane === 'rail' ? 'active' : ''}
              onClick={() => setMobileWbPane('rail')}
            >
              决策闭环 · 运行态
            </button>
          </div>

          <div className="whitebox-chat-pane">
            <div className="pane-header">
              <strong><Sparkles size={15} /> 与板端常驻 dsh 对话联调</strong>
              <div className="embodied-live-strip">
                <span className={`live-strip-pill ${residentDsh?.online ? 'live-green' : ''}`}>
                  {residentDsh?.online ? `● dsh :${residentDsh.port}` : '○ dsh 离线'}
                </span>
                {safetyBelt && (
                  <span className="live-strip-pill">
                    🛡️ 弹卡配额 {safetyBelt.hourly_used}/{safetyBelt.hourly_limit}
                    {safetyBelt.cooldown_remaining_s > 0 ? ` · 冷却 ${Math.ceil(safetyBelt.cooldown_remaining_s)}s` : ''}
                  </span>
                )}
                <span className={`live-strip-pill ${screenState?.mode === 'action_card' ? 'live-green' : ''}`}>
                  📺 7 寸屏：{screenState?.mode === 'action_card' ? '卡片展示中' : 'STANDBY'}
                </span>
                <span className="live-strip-pill">
                  🧠 记忆 {overview?.memory_service.stored_memories ?? overview?.recent_memories.length ?? 0} 条
                </span>
              </div>
            </div>

            <div className="whitebox-chat-scroll">
              {chatTimeline.length === 0 ? (
                <div className="whitebox-empty">
                  <p>
                    此处直连板端唯一中心大脑（<code>/api/agent/chat</code>，<code>wait=true</code>）。
                    你可以询问当前板端状态、查询日程记忆，或触发 7 寸屏卡片并在右侧「决策闭环」实时核对黑匣子轨迹。
                  </p>
                </div>
              ) : (
                chatTimeline.map((entry) => {
                  if (entry.kind === 'pending') {
                    const pt = entry.data;
                    return (
                      <article key={pt.id} className={`wb-turn ${pt.status === 'error' ? 'wb-turn-error' : ''}`}>
                        <div className="wb-user-msg">
                          <span className="wb-tag">我</span>
                          <span className="wb-time">{pt.time}</span>
                          <p>{pt.userText}</p>
                        </div>
                        <div className="wb-assistant-msg">
                          <div className="wb-assistant-meta">
                            <span className="wb-tier tier-cloud_llm">常驻 dsh</span>
                            {pt.status === 'sending' && (
                              <span className="pane-badge wb-loading-pill">
                                <LoaderCircle size={12} className="spin" /> 正在唤醒常驻 dsh 等待回复…
                              </span>
                            )}
                            {pt.status === 'error' && <span className="wb-err-pill">发送未完成（消息已保留）</span>}
                          </div>
                          {pt.status === 'sending' ? (
                            <p className="wb-muted">已发送至板端 /api/agent/chat (wait=true)，正在等待真实工具调用与回复…</p>
                          ) : (
                            <>
                              <p className="wb-reply-text">{pt.errorMessage || '发送未能完成，请重试。'}</p>
                              <div className="wb-local-actions">
                                <button type="button" className="is-accent" onClick={() => void sendPrompt(pt.userText, pt.id)}>
                                  重试发送
                                </button>
                                <button type="button" onClick={() => handleRestorePendingTurn(pt)}>
                                  放回输入框
                                </button>
                                <button type="button" onClick={device.openPairingWizard}>
                                  打开配对向导
                                </button>
                              </div>
                            </>
                          )}
                        </div>
                      </article>
                    );
                  }

                  const turn = entry.data;
                  const cleanReply = sanitizeAgentDisplayText(turn.final_reply || turn.error || '（无文本输出）');
                  return (
                    <article key={turn.id} className={`wb-turn ${turn.ok ? '' : 'wb-turn-error'}`}>
                      <div className="wb-user-msg">
                        <span className="wb-tag">{formatSourceLabel(turn.source)}</span>
                        <span className="wb-time">{turn.time}</span>
                        <p>{sanitizeAgentDisplayText(turn.user_text)}</p>
                      </div>
                      <div className="wb-assistant-msg">
                        <div className="wb-assistant-meta">
                          <span className="wb-tier tier-cloud_llm">常驻 dsh</span>
                          <span>{turn.model_name || 'resident_dsh'} · {turn.total_ms} ms</span>
                          {!turn.ok && <span className="wb-err-pill">本轮执行失败</span>}
                        </div>

                        <div className="wb-reply-text">
                          <MarkdownContent source={cleanReply} onOpenLink={() => undefined} />
                        </div>

                        {turn.tool_calls.length > 0 && (
                          <div className="wb-tool-trace-wrap">
                            <div className="wb-tool-pills">
                              {turn.tool_calls.map((tc, idx) => (
                                <span
                                  key={`${turn.id}-pill-${idx}`}
                                  className={`wb-tool-pill human-pill ${tc.result?.ok === false ? 'pill-err' : ''}`}
                                >
                                  {humanizeToolCall(tc)}
                                </span>
                              ))}
                            </div>
                            <details className="wb-tool-collapse">
                              <summary>
                                折叠/展开工具调用轨迹（{turn.tool_calls.length} 次：{turn.tool_calls.map((tc) => tc.name).join(' → ')}）
                              </summary>
                              <div className="wb-tool-collapse-body">
                                {turn.tool_calls.map((tc, idx) => (
                                  <pre key={`${turn.id}-json-${idx}`} className="wb-pre wb-pre-tool">
                                    {`${tc.name}\nargs: ${JSON.stringify(tc.arguments, null, 2)}\nresult: ${JSON.stringify(tc.result ?? null, null, 2)}`}
                                  </pre>
                                ))}
                              </div>
                            </details>
                          </div>
                        )}
                      </div>
                    </article>
                  );
                })
              )}
              <div ref={chatEndRef} />
            </div>

            <div className="wb-composer">
              <input
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void handleSendChat();
                }}
                placeholder="直接对板端常驻 dsh 说点什么…"
              />
              <button type="button" className="primary-btn" disabled={sending} onClick={() => void handleSendChat()}>
                {sending ? <LoaderCircle size={14} className="spin" /> : <Send size={14} />}
                {sending ? '等待回复...' : '发送'}
              </button>
            </div>
          </div>

          <aside className="whitebox-rail">
            <div className="rail-tabs" role="tablist">
              <button type="button" role="tab" aria-selected={railTab === 'timeline'} onClick={() => setRailTab('timeline')}>
                <GitBranch size={13} /> 决策闭环 ({blackboxTraces.length})
              </button>
              <button type="button" role="tab" aria-selected={railTab === 'runtime'} onClick={() => setRailTab('runtime')}>
                <ShieldCheck size={13} /> 大脑运行态
              </button>
              <button type="button" role="tab" aria-selected={railTab === 'servo'} onClick={() => setRailTab('servo')}>
                <Compass size={13} /> 视觉/舵机 ({cameraTrace.length + servoTrace.length})
              </button>
              <button type="button" role="tab" aria-selected={railTab === 'events'} onClick={() => setRailTab('events')}>
                <Activity size={13} /> 事件/唤醒 ({events.length})
              </button>
            </div>

            {railTab === 'timeline' && (
              <div className="rail-body">
                <DecisionTimelinePanel
                  traces={blackboxTraces}
                  events={events}
                  screenState={screenState}
                  system1Gate={system1Gate}
                />
              </div>
            )}

            {railTab === 'runtime' && (
              <div className="rail-body" aria-label="板端常驻大脑真实运行态">
                <div className="runtime-card">
                  <div className="runtime-card-head">
                    <strong><Cpu size={14} /> 板端常驻唯一中心大脑 (resident_dsh)</strong>
                    <span className={`runtime-pill ${residentDsh?.online ? 'is-online' : 'is-offline'}`}>
                      {residentDsh?.online ? `● 在线 (:${residentDsh.port})` : `○ ${residentDsh?.status === 'starting' ? '启动中' : '离线'} (:${residentDsh?.port ?? 3081})`}
                    </span>
                  </div>
                  <div className="runtime-kv-grid">
                    <div className="runtime-kv">
                      <span>当前接入模型</span>
                      <strong>{dshModelLabel}</strong>
                    </div>
                    <div className="runtime-kv">
                      <span>常驻会话 ID</span>
                      <strong>{residentDsh?.agent_id || '--'}</strong>
                    </div>
                    <div className="runtime-kv">
                      <span>原子身体桥接</span>
                      <strong>{residentDsh?.body_base_url || 'http://127.0.0.1:18080'}</strong>
                    </div>
                    <div className="runtime-kv">
                      <span>System 1 快筛 (:{system1Gate?.port ?? 18083})</span>
                      <strong>
                        <Zap size={12} style={{ verticalAlign: '-1px', marginRight: 4 }} />
                        {system1Gate?.enabled ? `已开启 (${system1Gate.model || system1Gate.status})` : '未开启（直通中心大脑）'}
                      </strong>
                    </div>
                  </div>
                </div>

                <div className="runtime-card">
                  <div className="runtime-card-head">
                    <strong><Wrench size={14} /> 已注册原子身体工具（{registeredTools.length} 个）</strong>
                    <span className="runtime-pill is-neutral">回环只读鉴权</span>
                  </div>
                  <div className="runtime-tools-grid">
                    {registeredTools.map((toolName) => (
                      <div key={toolName} className="runtime-tool-chip">
                        <CheckCircle2 size={13} />
                        <div>
                          <code>{toolName}</code>
                          <small>{ATOMIC_TOOL_DESC[toolName] || '板端注册原子工具'}</small>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="runtime-card">
                  <div className="runtime-card-head">
                    <strong><ShieldCheck size={14} /> 物理安全带配额（PhysicalSafetyBelt）</strong>
                    <span className={`runtime-pill ${safetyBelt?.circuit_open ? 'is-offline' : 'is-online'}`}>
                      {safetyBelt?.circuit_open ? '熔断保护中' : '运行正常'}
                    </span>
                  </div>
                  {safetyBelt ? (
                    <>
                      <div className="runtime-kv-grid">
                        <div className="runtime-kv">
                          <span>每小时主动弹卡配额</span>
                          <strong>{safetyBelt.hourly_used} / {safetyBelt.hourly_limit}</strong>
                        </div>
                        <div className="runtime-kv">
                          <span>冷却剩余秒数</span>
                          <strong>
                            {safetyBelt.cooldown_remaining_s > 0
                              ? `${safetyBelt.cooldown_remaining_s.toFixed(1)} s`
                              : '0 s（可响应）'}
                          </strong>
                        </div>
                        <div className="runtime-kv">
                          <span>最小弹卡间隔</span>
                          <strong>{safetyBelt.min_cooldown_s} s</strong>
                        </div>
                        <div className="runtime-kv">
                          <span>连续异常计数</span>
                          <strong>{safetyBelt.consecutive_failures}</strong>
                        </div>
                      </div>
                      <div className="safety-quota-bar" aria-label="每小时弹卡配额进度">
                        <div
                          className="safety-quota-fill"
                          style={{
                            width: `${Math.min(100, Math.round((safetyBelt.hourly_used / Math.max(1, safetyBelt.hourly_limit)) * 100))}%`,
                          }}
                        />
                      </div>
                    </>
                  ) : (
                    <p className="wb-muted">连接 RDK X5 后实时读取板端物理安全带配额与冷却状态。</p>
                  )}
                </div>
              </div>
            )}

            {railTab === 'servo' && (
              <div className="rail-body">
                <div className="servo-control-card">
                  <div className="servo-stat-row">
                    <strong>📷 摄像头：{formatCameraPowerLabel(cameraStatus?.power_state, cameraPolicy)}</strong>
                    <span>
                      策略：{cameraPolicy === 'agent_only' ? '按需托管' : '常驻开启'}
                      {cameraStatus?.auto_sleep_remaining_s ? ` · ${cameraStatus.auto_sleep_remaining_s}s 后休眠` : ''}
                    </span>
                  </div>
                  <div className="servo-test-row">
                    <button type="button" onClick={() => void handleQuickCameraAction('open', '临时唤醒预览 60 秒', 60)}>
                      临时预览 60s
                    </button>
                    <button type="button" onClick={() => void handleQuickCameraAction('start_follow', '开启视觉人脸跟随')}>
                      视觉跟随
                    </button>
                    <button type="button" onClick={() => void handleQuickCameraAction('close', '关闭摄像头休眠省电')}>
                      立即休眠
                    </button>
                  </div>
                </div>
                {cameraTrace.length > 0 && (
                  <div className="trace-list">
                    {[...cameraTrace].reverse().slice(0, 12).map((tr) => (
                      <div key={`cam-${tr.seq}`} className={`trace-item ${tr.ok ? '' : 'trace-blocked'}`}>
                        <div className="trace-head">
                          <span>📷 #{tr.seq} [{tr.time}]</span>
                          <strong>{tr.actor}</strong>
                          <em>{tr.ok ? formatCameraActionLabel(tr.action) : `拦截: ${tr.error}`}</em>
                        </div>
                        <p>
                          {tr.reason}
                          {tr.woke_temporarily ? ' · 按需唤醒' : ''}
                          {tr.slept_after ? ' · 用完已自动休眠' : ''}
                        </p>
                      </div>
                    ))}
                  </div>
                )}

                <div className="servo-control-card">
                  <div className="servo-stat-row">
                    <strong>🧭 云台角度：{servoAngle}°</strong>
                    <span>控制方：{formatServoOwner(overview?.servo.status.owner)} · 跟随：{formatFollowMode(overview?.servo.follow_mode)}</span>
                  </div>
                  <div className="servo-test-row">
                    <button type="button" onClick={() => void handleServoTest(150, '左极限150°')}>左 150°</button>
                    <button type="button" onClick={() => void handleServoTest(90, '回正90°')}>正中 90°</button>
                    <button type="button" onClick={() => void handleServoTest(30, '右极限30°')}>右 30°</button>
                    <input
                      aria-label="自定义测试角度"
                      type="number"
                      min={30}
                      max={150}
                      value={customServoAngle}
                      onChange={(e) => setCustomServoAngle(e.target.value)}
                    />
                    <button type="button" onClick={() => void handleServoTest(Number(customServoAngle), `${customServoAngle}°`)}>转</button>
                  </div>
                </div>
                <div className="trace-list">
                  {servoTrace.length === 0 ? (
                    <p className="wb-muted">暂无舵机触发记录。</p>
                  ) : (
                    [...servoTrace].reverse().map((tr) => (
                      <div key={tr.seq} className={`trace-item ${tr.ok ? '' : 'trace-blocked'}`}>
                        <div className="trace-head">
                          <span>#{tr.seq} [{tr.time}]</span>
                          <strong>{tr.actor}</strong>
                          <em>{tr.ok ? `${tr.from_angle}° → ${tr.applied_angle}°` : `拦截: ${tr.error}`}</em>
                        </div>
                        <p>{tr.reason}（请求 {tr.requested_angle}° · 控制权：{formatServoOwner(tr.owner_before)} → {formatServoOwner(tr.owner_after)}）</p>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {railTab === 'events' && (
              <div className="rail-body">
                <div className="wakeup-form">
                  <h4><AlarmClock size={13} style={{ verticalAlign: '-2px', marginRight: 5 }} />设定板端自主定时唤醒</h4>
                  <input
                    value={wakeupGoal}
                    onChange={(e) => setWakeupGoal(e.target.value)}
                    placeholder="到点后唤醒常驻 dsh 检查/汇报什么..."
                  />
                  <div className="wakeup-form-row">
                    <input
                      aria-label="延迟秒数"
                      type="number"
                      min={1}
                      value={wakeupSec}
                      onChange={(e) => setWakeupSec(e.target.value)}
                    />
                    <span>秒后</span>
                    <button type="button" disabled={connStatus !== 'online'} onClick={() => void handleScheduleWakeup()}>添加唤醒</button>
                  </div>
                  {wakeups.length > 0 && (
                    <div className="trace-list" style={{ marginTop: 6 }}>
                      {wakeups.slice(0, 6).map((w) => (
                        <div key={w.id} className="trace-item">
                          <div className="trace-head">
                            <strong>{w.status === 'scheduled' ? `⏰ ${w.remaining_s}s 后` : w.status}</strong>
                            <span>{w.goal}</span>
                            {w.status === 'scheduled' && (
                              <button
                                type="button"
                                className="wb-expand-btn"
                                onClick={() => void cancelAgentWakeup(w.id, activeUrl).then(poll)}
                              >
                                取消
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="event-filter-row">
                  <Sliders size={13} />
                  <select aria-label="按工位筛选事件" value={eventFilter} onChange={(e) => setEventFilter(e.target.value)}>
                    <option value="all">全部板端工位</option>
                    <option value="resident_dsh">常驻中心大脑 (dsh)</option>
                    <option value="system1_gate">端侧快筛 (System 1)</option>
                    <option value="memory_agent">记忆工坊</option>
                    <option value="camera_controller">视觉感知眼</option>
                    <option value="servo_controller">云台与舵机</option>
                    <option value="scheduler">自唤醒钟楼</option>
                    <option value="voice_pipeline">语音通道</option>
                  </select>
                </div>
                <div className="trace-list">
                  {filteredEvents.map((ev) => (
                    <details key={ev.seq} className={`trace-item status-${ev.status}`}>
                      <summary>
                        <span>#{ev.seq} [{ev.time}] <strong>{ev.agent}</strong> · {ev.kind}</span>
                        <p>{ev.summary}</p>
                      </summary>
                      <pre className="wb-pre">{JSON.stringify(ev.detail, null, 2)}</pre>
                    </details>
                  ))}
                </div>
              </div>
            )}
          </aside>
        </div>
      )}
    </section>
  );
}
