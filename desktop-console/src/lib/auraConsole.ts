import { invoke } from '@tauri-apps/api/core';

/**
 * AURA Platform Unified Board Telemetry & Resident DSH Client for `apps/desktop-console`.
 * PC desktop console handles continuous screen capture, real device/blackbox inspection,
 * and direct chat/verification with the sole board-resident `dsh` central brain (:3081)
 * via the thin atomic body server (`aura-x5-hdmi` :18080).
 */

export const DEFAULT_RDK_HOST = '192.168.18.219';
export const DEFAULT_AURA_HUB_URL = `http://${DEFAULT_RDK_HOST}:18080`;

export interface AuraHubStatus {
  connected_pc: boolean;
  window_title: string;
  proposal_title: string;
  status_banner: string;
  privacy_shield: boolean;
  bpu_model: string;
  bpu_fps: number | null;
  bpu_ms: number | null;
  soc_temp_c: number | null;
  turntable_angle: number;
  face_follow?: {
    mode?: string;
    camera?: {
      streaming?: boolean;
      fps?: number;
    };
    tracker?: {
      state?: string;
    };
  };
  edge_ai?: {
    pose_status?: string;
    voice_emotion?: string;
    local_llm_ready?: boolean;
    offline_ocr_ready?: boolean;
    last_ocr_ms?: number | null;
    last_ocr_preview?: string;
  };
}

export interface AuraDailyReview {
  date: string;
  total_observations: number;
  top_categories: Array<{ category: string; count: number }>;
  highlights: string[];
  review_text: string;
}

export type ProactiveActionType =
  | 'create_calendar_event'
  | 'dispatch_dsh'
  | 'pc_safe_mouse_demo'
  | 'pc_mouse_click'
  | 'copy_clipboard'
  | 'notify_only';

export type ProactiveProposalStatus =
  | 'pending_approval'
  | 'approved'
  | 'running_on_board'
  | 'executed'
  | 'rejected'
  | 'failed';

export interface ProactiveProposal {
  id: string;
  title: string;
  summary: string;
  category: string;
  action_type: ProactiveActionType;
  action_label: string;
  action_payload: Record<string, unknown>;
  source: string;
  window_title: string;
  process_name: string;
  context_preview: string;
  provider: string;
  status: ProactiveProposalStatus;
  approved_by?: string | null;
  result_text: string;
  dsh_output: string;
  error_detail: string;
  created_at: string;
  updated_at: string;
  execution_grant?: string;
}

export interface ProactiveProposalsResponse {
  ok: boolean;
  proposals: ProactiveProposal[];
  pending: ProactiveProposal | null;
  board_dsh_active: boolean;
}

export type CameraControlPolicy = 'agent_only' | 'always_on';

export interface CameraControlStatus {
  policy: CameraControlPolicy;
  owner: string;
  active: boolean;
  streaming: boolean;
  power_state: 'standby' | 'waking' | 'streaming' | 'blocked' | string;
  blocked: boolean;
  follow_mode: string;
  auto_sleep_remaining_s?: number | null;
  last_actor?: string;
  last_reason?: string;
  last_error?: string | null;
  opens?: number;
  captures?: number;
  rejected?: number;
}

export interface CameraTraceEntry {
  seq: number;
  ts: number;
  time: string;
  action: string;
  actor: string;
  reason: string;
  ok: boolean;
  error?: string | null;
  policy: CameraControlPolicy;
  owner_before: string;
  owner_after: string;
  power_state: string;
  duration_s?: number | null;
  bytes?: number;
  woke_temporarily?: boolean;
  slept_after?: boolean;
  latency_ms?: number;
}

export type FramePoint = [number, number, number];
export type FrameBox = { x: number; y: number; w: number; h: number; score: number };
export interface FrameOverlay {
  seq: number;
  width: number;
  height: number;
  faces: (FrameBox & { roll_deg?: number })[];
  poses: FramePoint[][];
  detections?: (FrameBox & { label: string })[];
}

export interface AuraLiveTelemetry {
  samples?: Partial<Record<'ocr' | 'detect' | 'asr' | 'tts' | 'touch', {
    ts: number; ms: number; count: number | null; fps?: number; avg_ms?: number;
    preview?: string; lines?: number; emotion?: string; electrode?: string;
  }>> & { touch_count?: number };
  ok: boolean;
  ts: number;
  compute: {
    cpu_total_pct: number;
    cpu_cores_pct: number[];
    cpu_freq_mhz: number | null;
    soc_temp_c: number | null;
    bpu_ratio_pct: number | null;
    bpu_freq_mhz: number | null;
    bpu_model: string;
    bpu_fps: number | null;
    bpu_ms: number | null;
    ram: {
      total_mb: number;
      used_mb: number;
      available_mb: number;
      cached_mb: number;
      pct: number;
    };
    disk: {
      total_gb: number;
      used_gb: number;
      free_gb: number;
      pct: number;
    };
  };
  services: Record<string, boolean>;
  camera: {
    overlay?: FrameOverlay;
    processed_frames?: number;
    detect_ms?: number;
    pose?: {
      available: boolean; frames: number; bpu_ms?: number;
      observation?: { person_detected: boolean; waving: boolean; slouching: boolean; timestamp: number };
    };
    stream_path: string;
    snapshot_path: string;
    mode?: string;
    uptime_s?: number;
    user_present?: boolean | null;
    control?: CameraControlStatus;
    camera: {
      device?: string;
      baud?: number;
      rotate?: number;
      tilt_deg?: number;
      flip_h?: boolean;
      connected?: boolean;
      streaming?: boolean;
      frames_ok?: number;
      frames_bad?: number;
      fps?: number;
      width?: number;
      height?: number;
      frame_bytes?: number;
      frame_age_ms?: number;
    };
    detector: {
      backend?: string;
      model?: string;
      score_threshold?: number;
    };
    tracker: {
      state?: string;
      track_id?: number | null;
    };
    controller: {
      config?: Record<string, unknown>;
    };
    servo: {
      angle?: number;
    };
  };
  efield: {
    online: boolean;
    sensor: string;
    hand_present: boolean;
    x: number;
    y: number;
    z: number;
    active: boolean;
    touched: string[];
    airwheel_angle: number;
    last_kind: string;
    last_label: string;
    last_ts?: number | null;
    warning?: string;
    trail: Array<{ x: number; y: number; z: number; ts: number }>;
    recent_events: Array<{ kind: string; label: string; ts: number; degrees?: number | null }>;
  };
  audio: {
    online: boolean;
    state: string;
    muted: boolean;
    volume: number;
    volume_pct?: number | null;
    profile: string;
    wake_mode: string;
    gain?: number | null;
    floor_raw?: number | null;
    energy: number;
    energy_mode: string;
    sample_rate: number;
    bands: number[];
    band_hz: number[];
    peak_hz: number;
    rms: number;
    db: number;
    speaking: boolean;
    spectrum_ts?: number | null;
    last_transcript: string;
    last_reply: string;
    agent_backends: Record<string, boolean>;
  };
  servo: {
    angle?: number | null;
    mode?: string | null;
  };
  ai_modules: {
    local_memory: {
      ok?: boolean;
      stored_memories?: number;
      worker?: { busy?: boolean; running?: boolean; model?: string; n_ctx?: number; threads?: number };
      stats?: { total_requests?: number; llm_runs?: number; deduped?: number; avg_llm_ms?: number };
    };
    offline_ocr_ready: boolean;
    last_ocr_ms?: number | null;
    last_ocr_preview?: string;
    analyzing?: { active?: boolean; stage?: string; label?: string; snippet?: string; count?: number };
    proactive_pending: number;
    proactive_total: number;
    dsh_port: number;
    dsh_active: boolean;
    dsh_status?: 'resident_ready' | 'starting' | 'stopped' | string;
    resident_dsh?: ResidentDshRuntime;
    system1_gate?: System1GateRuntime;
    privacy_shield: boolean;
    kill_latched: boolean;
  };
}

export function getAuraHubBaseUrl(): string {
  const custom = typeof window !== 'undefined' ? window.localStorage.getItem('aura.hub_url') : null;
  return (custom && custom.trim()) || DEFAULT_AURA_HUB_URL;
}

export function setAuraHubBaseUrl(url: string): void {
  try {
    window.localStorage.setItem('aura.hub_url', url.trim());
  } catch { /* ignore */ }
}

export async function fetchAuraHubStatus(baseUrl = getAuraHubBaseUrl()): Promise<{ url: string; state: AuraHubStatus } | null> {
  try {
    const resp = await fetch(`${baseUrl}/api/status`, { signal: AbortSignal.timeout(2500) });
    if (!resp.ok) return null;
    const data = await resp.json();
    return data?.ok && data.state ? { url: baseUrl, state: data.state as AuraHubStatus } : null;
  } catch {
    return null;
  }
}

export async function probeAuraHub(
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; url: string; latencyMs: number; state?: AuraHubStatus; error?: string }> {
  const clean = baseUrl.trim().replace(/\/+$/, '');
  const started = performance.now();
  try {
    const resp = await fetch(`${clean}/api/status`, { signal: AbortSignal.timeout(2800) });
    const latencyMs = Math.max(1, Math.round(performance.now() - started));
    if (!resp.ok) {
      return { ok: false, url: clean, latencyMs, error: `设备返回 HTTP ${resp.status}` };
    }
    const data = await resp.json();
    if (data?.ok && data.state) {
      if (String(data.state.bpu_model).startsWith('PC-Local-Hub')) {
        return { ok: false, url: clean, latencyMs, error: '当前地址为本机模拟服务，请连接 RDK X5' };
      }
      return { ok: true, url: clean, latencyMs, state: data.state as AuraHubStatus };
    }
    return { ok: false, url: clean, latencyMs, error: '该地址未运行 AURA-X5 服务' };
  } catch (err) {
    const latencyMs = Math.max(1, Math.round(performance.now() - started));
    return {
      ok: false,
      url: clean,
      latencyMs,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}

export async function requestBoardPairingCode(
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; expires_in?: number; message?: string; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/pairing/request`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    signal: AbortSignal.timeout(4000),
  });
  return resp.json();
}

export function proposalSchedule(payload: Record<string, unknown>) {
  const title = typeof payload.title === 'string' ? payload.title.trim() : '';
  const raw = typeof payload.start_at === 'string' ? payload.start_at : '';
  const match = /^(\d{4}-\d{2}-\d{2})T([01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?$/.exec(raw);
  const instant = new Date(raw);
  if (!title || !match || !Number.isFinite(instant.getTime())
      || new Date(match[1]).toISOString().slice(0, 10) !== match[1]) {
    throw new Error('缺少有效的日程标题、日期或时间，请核对后再写入');
  }
  const pad = (value: number) => String(value).padStart(2, '0');
  return {
    title,
    date: `${instant.getFullYear()}-${pad(instant.getMonth() + 1)}-${pad(instant.getDate())}`,
    start: `${pad(instant.getHours())}:${pad(instant.getMinutes())}`,
  };
}

export async function fetchAuraDailyReview(baseUrl = getAuraHubBaseUrl()): Promise<AuraDailyReview | null> {
  try {
    const resp = await fetch(`${baseUrl}/api/review`, { method: 'GET', signal: AbortSignal.timeout(2500) });
    if (!resp.ok) return null;
    const data = await resp.json();
    return data?.ok ? (data.review as AuraDailyReview) : null;
  } catch {
    return null;
  }
}

export async function fetchProactiveProposals(
  baseUrl = getAuraHubBaseUrl(),
): Promise<ProactiveProposalsResponse | null> {
  try {
    const data = await invoke<ProactiveProposalsResponse>('paired_proposal', { baseUrl, op: 'list', args: {} });
    return data?.ok && Array.isArray(data.proposals) ? (data as ProactiveProposalsResponse) : null;
  } catch {
    return null;
  }
}

export interface ProactiveObserveResponse {
  ok: boolean;
  skipped?: boolean;
  reason?: string;
  delegated_to?: string;
  filtered_by?: string;
  system1_filtered?: boolean;
  system1_signals?: System1SignalSummary | null;
  system1?: {
    allow?: boolean;
    reason?: string;
    signals?: System1SignalSummary | null;
  } | null;
  proposal?: ProactiveProposal;
  error?: string;
}

export type ObserveFeedbackKind = 'system1_filtered' | 'dsh_woken' | 'proposal_created' | 'error';

export function classifyProactiveObserveResponse(
  res: ProactiveObserveResponse,
  windowTitle: string,
): { kind: ObserveFeedbackKind; message: string } {
  if (!res.ok) {
    return { kind: 'error', message: res.error || '板端暂未返回有效结果' };
  }
  const reason = (res.reason ?? res.system1?.reason ?? '').trim();
  const s1 = res.system1_signals ?? res.system1?.signals ?? null;
  const s1Decision = (s1?.decision ?? '').toLowerCase();
  const filteredBy = (res.filtered_by ?? '').toLowerCase();
  const delegated = (res.delegated_to ?? '').toLowerCase();
  const isSystem1Filtered =
    res.system1_filtered === true ||
    res.system1?.allow === false ||
    filteredBy.includes('system1') ||
    delegated.includes('system1') ||
    s1?.passed === false ||
    s1?.filtered === true ||
    s1Decision === 'filter' ||
    s1Decision === 'drop' ||
    s1Decision === 'silent' ||
    s1Decision === 'block' ||
    (res.skipped === true && (reason.toLowerCase().includes('system1') || reason.toLowerCase().includes('filter')));

  if (isSystem1Filtered) {
    const detail = (s1?.reason || reason || windowTitle || '低变化画面').trim();
    const saved = typeof s1?.tokens_saved === 'number' && s1.tokens_saved > 0 ? ` · 节省 ~${s1.tokens_saved} Token` : '';
    return {
      kind: 'system1_filtered',
      message: `已被 System 1 静默过滤（未唤醒中心大脑${saved}）：${detail}`,
    };
  }
  if (res.proposal) {
    return {
      kind: 'proposal_created',
      message: `已唤醒常驻 dsh 并生成建议：「${res.proposal.title}」（请核对后批准）`,
    };
  }
  const label = windowTitle.trim() || '当前上下文';
  return {
    kind: 'dsh_woken',
    message: `已唤醒常驻 dsh 处理「${label}」，决策与 7 寸屏状态将在闭环时间线实时同步。`,
  };
}

export async function submitProactiveObserve(
  payload: {
    window_title: string;
    process_name?: string;
    text_excerpt?: string;
    source?: string;
    force?: boolean;
    preferred_action?: ProactiveActionType | '';
  },
  baseUrl = getAuraHubBaseUrl(),
): Promise<ProactiveObserveResponse> {
  return invoke<ProactiveObserveResponse>('paired_proposal', { baseUrl, op: 'observe', args: payload });
}

export async function editProactiveProposal(
  proposalId: string,
  actionPayload: Record<string, unknown>,
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; proposal?: ProactiveProposal; error?: string }> {
  return invoke('paired_proposal', {
    baseUrl,
    op: 'edit',
    args: { proposal_id: proposalId, action_payload: actionPayload },
  });
}

export async function decideProactiveProposal(
  proposalId: string,
  decision: 'approve' | 'reject',
  approvedBy = 'pc_panel',
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; proposal?: ProactiveProposal; error?: string }> {
  return invoke('paired_proposal', {
    baseUrl, op: 'decision', args: { proposal_id: proposalId, decision, approved_by: approvedBy },
  });
}

export async function completeProactiveProposal(
  proposalId: string,
  ok: boolean,
  resultText: string,
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; proposal?: ProactiveProposal; error?: string }> {
  return invoke('paired_proposal', {
    baseUrl, op: 'complete', args: { proposal_id: proposalId, ok, result_text: resultText },
  });
}

export async function fetchAuraLiveTelemetry(
  baseUrl = getAuraHubBaseUrl(),
): Promise<AuraLiveTelemetry | null> {
  try {
    const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/telemetry/live`, { signal: AbortSignal.timeout(2500), cache: 'no-store' });
    if (!resp.ok) return null;
    const data = await resp.json();
    return data?.ok ? (data as AuraLiveTelemetry) : null;
  } catch {
    return null;
  }
}

export function getCameraStreamUrl(baseUrl = getAuraHubBaseUrl()): string {
  return `${baseUrl.replace(/\/+$/, '')}/follow/stream`;
}

export function getCameraSnapshotUrl(baseUrl = getAuraHubBaseUrl(), bust?: number): string {
  const base = `${baseUrl.replace(/\/+$/, '')}/follow/snapshot.jpg`;
  return bust ? `${base}?t=${bust}` : base;
}

// ============================================================================
// Resident DSH Central Brain, Blackbox Traces & Hardware Telemetry API
// ============================================================================

export interface SafetyBeltBudget {
  hourly_used: number;
  hourly_limit: number;
  cooldown_remaining_s: number;
  min_cooldown_s: number;
  circuit_open: boolean;
  consecutive_failures: number;
}

export interface ResidentDshRuntime {
  ok: boolean;
  online: boolean;
  resident: boolean;
  status: 'resident_ready' | 'starting' | 'stopped' | string;
  port: number;
  agent_id?: string;
  body_base_url?: string;
  provider?: string;
  model?: string;
  tools: string[];
  safety_belt?: SafetyBeltBudget | null;
}

export interface System1GateRuntime {
  ok: boolean;
  enabled: boolean;
  online: boolean;
  status: 'ready' | 'disabled' | string;
  port: number;
  label?: string;
  model?: string;
  filtered_count?: number;
  passed_count?: number;
  tokens_saved?: number;
}

export interface BoardScreenCardButton {
  id: string;
  label: string;
  intent: 'accept' | 'snooze' | 'dismiss' | string;
}

export interface BoardScreenRuntime {
  mode: 'action_card' | 'standby' | string;
  status_banner: string;
  action_type: string;
  proposal_id?: string | null;
  proposal_title: string;
  proposal_summary: string;
  active_trace_id?: string | null;
  card_buttons: BoardScreenCardButton[];
  privacy_shield: boolean;
  kill_latched: boolean;
  connected_pc: boolean;
  window_title: string;
}

export interface System1SignalSummary {
  decision?: 'pass' | 'filter' | 'drop' | 'wake' | 'silent' | string;
  passed?: boolean;
  blocked?: boolean;
  filtered?: boolean;
  confidence?: number | null;
  score?: number | null;
  reason?: string;
  tokens_saved?: number | null;
  latency_ms?: number | null;
  trigger_source?: string;
  category?: string;
}

export interface BlackboxToolCall {
  tool: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
  ok: boolean;
  duration_ms: number;
  timestamp: string;
}

export interface BlackboxBrainDecision {
  kind: 'SILENT' | 'TIMELINE_NOTE' | 'ACTION_CARD' | string;
  title?: string;
  reason?: string;
  note?: string;
  source?: string;
  proposal_id?: string;
  action_type?: string;
  buttons?: BoardScreenCardButton[];
  next_check_hint_s?: number;
}

export interface BlackboxUserFeedback {
  feedback: 'accept' | 'snooze' | 'dismiss' | string;
  raw_decision?: string;
  actor: string;
  timestamp: string;
  proposal_id?: string;
  button_id?: string;
}

export interface BlackboxTraceRecord {
  trace_id: string;
  timestamp: string;
  source?: string;
  signal_type?: string;
  trigger_source?: string;
  context_snapshot: Record<string, unknown>;
  brain_decision: BlackboxBrainDecision | null;
  tool_calls: BlackboxToolCall[];
  user_feedback: BlackboxUserFeedback | null;
  system1_signals?: System1SignalSummary | null;
}

export interface BlackboxTracesResponse {
  ok: boolean;
  traces: BlackboxTraceRecord[];
  screen_state?: BoardScreenRuntime;
  safety_belt?: SafetyBeltBudget | null;
  resident_dsh?: ResidentDshRuntime;
  system1_gate?: System1GateRuntime;
}

export interface BoardHardwarePolicyConfig {
  auto_servo_choreography: boolean;
  camera_control_policy?: CameraControlPolicy;
}

export interface AgentWhiteBoxEvent {
  seq: number;
  ts: number;
  time: string;
  agent: string;
  kind: string;
  summary: string;
  status: 'ok' | 'running' | 'blocked' | 'error' | 'skipped' | string;
  detail: Record<string, unknown>;
}

export interface AgentToolCallRecord {
  id?: string;
  name: string;
  arguments: Record<string, unknown>;
  result?: Record<string, unknown> | null;
}

export interface AgentChatTurn {
  id: string;
  ts: number;
  time: string;
  source: string;
  user_text: string;
  final_reply: string;
  ok: boolean;
  error: string;
  model_tier: string;
  model_name: string;
  total_ms: number;
  tool_calls: AgentToolCallRecord[];
}

export interface PlaygroundStation {
  id: string;
  label: string;
  state: 'idle' | 'active' | 'error' | string;
  last_summary: string;
  last_ts: number;
  last_kind?: string;
  status?: string;
  detail: Record<string, unknown>;
}

export interface WakeupJobRecord {
  id: string;
  goal: string;
  context: string;
  trigger_at_iso: string;
  created_at_iso: string;
  created_by: string;
  repeat_interval_s: number;
  status: 'scheduled' | 'fired' | 'cancelled' | 'failed' | string;
  remaining_s: number;
  last_result: string;
}

export interface ServoTraceEntry {
  seq: number;
  ts: number;
  time: string;
  source: string;
  actor: string;
  reason: string;
  from_angle: number;
  requested_angle: number;
  applied_angle: number;
  delta_deg: number;
  ok: boolean;
  error: string | null;
  owner_before: string;
  owner_after: string;
  force: boolean;
}

export interface AgentHubOverview {
  ok: boolean;
  ts: number;
  board_ip?: string;
  models: BoardHardwarePolicyConfig;
  resident_dsh?: ResidentDshRuntime;
  system1_gate?: System1GateRuntime;
  safety_belt?: SafetyBeltBudget | null;
  screen_state?: BoardScreenRuntime;
  blackbox_traces?: BlackboxTraceRecord[];
  playground: {
    seq: number;
    stations: PlaygroundStation[];
    dynamic_agents: PlaygroundStation[];
  };
  events: AgentWhiteBoxEvent[];
  turns: AgentChatTurn[];
  wakeups: WakeupJobRecord[];
  servo: {
    status: {
      owner: string;
      angle: number;
      min_angle: number;
      max_angle: number;
      commands: number;
      rejected: number;
      last_error: string | null;
      output_active: boolean;
    };
    follow_mode: string;
    auto_choreography: boolean;
    trace: ServoTraceEntry[];
  };
  camera?: {
    status: CameraControlStatus;
    policy: CameraControlPolicy;
    trace: CameraTraceEntry[];
  };
  memory_service: {
    ok?: boolean;
    stored_memories?: number;
    error?: string;
  };
  recent_memories: Array<{
    id: string;
    source_type: string;
    title: string;
    summary: string;
    anchored_memory: string;
    category: string;
    created_at: string;
  }>;
}

export async function fetchAgentOverview(baseUrl = getAuraHubBaseUrl()): Promise<AgentHubOverview | null> {
  try {
    const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/overview`, {
      signal: AbortSignal.timeout(3500),
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as Partial<AgentHubOverview>;
    return data?.ok ? (data as AgentHubOverview) : null;
  } catch {
    return null;
  }
}

export async function fetchBlackboxTraces(
  limit = 40,
  baseUrl = getAuraHubBaseUrl(),
): Promise<BlackboxTracesResponse | null> {
  try {
    const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/traces?limit=${limit}`, {
      signal: AbortSignal.timeout(3500),
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as Partial<BlackboxTracesResponse>;
    return data?.ok && Array.isArray(data.traces) ? (data as BlackboxTracesResponse) : null;
  } catch {
    return null;
  }
}

export interface AgentChatResponse {
  ok: boolean;
  delegated_to?: string;
  turn?: AgentChatTurn;
  reply?: string;
  error?: string;
}

export async function sendAgentChat(
  text: string,
  options?: {
    source?: string;
    clientTodayEvents?: Array<{ date: string; start_time: string; title: string }>;
  },
  baseUrl = getAuraHubBaseUrl(),
): Promise<AgentChatResponse> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      text,
      wait: true,
      source: options?.source ?? 'console',
      ...(options?.clientTodayEvents ? { meta: { client_today_events: options.clientTodayEvents } } : {}),
    }),
    signal: AbortSignal.timeout(85000),
  });
  let parsed: Partial<AgentChatResponse> | null = null;
  try {
    parsed = (await resp.json()) as Partial<AgentChatResponse>;
  } catch {
    parsed = null;
  }
  if (!parsed) {
    return {
      ok: false,
      error: `设备返回非预期响应（HTTP ${resp.status}）`,
    };
  }
  return {
    ok: Boolean(parsed.ok && resp.ok),
    delegated_to: parsed.delegated_to,
    turn: parsed.turn,
    reply: parsed.reply,
    error: parsed.error || (!resp.ok ? `设备返回 HTTP ${resp.status}` : undefined),
  };
}

export async function updateBoardHardwarePolicy(
  patch: Partial<BoardHardwarePolicyConfig>,
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; models?: BoardHardwarePolicyConfig; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/models`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
    signal: AbortSignal.timeout(5000),
  });
  return resp.json();
}

export async function scheduleAgentWakeup(
  payload: { goal: string; after_seconds?: number; trigger_at?: string; context?: string; repeat_interval_s?: number },
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; wakeup?: WakeupJobRecord; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/wakeups`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(5000),
  });
  return resp.json();
}

export async function cancelAgentWakeup(
  id: string,
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/wakeups/cancel`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id }),
    signal: AbortSignal.timeout(5000),
  });
  return resp.json();
}

export async function triggerMemoryConsolidate(
  limit = 12,
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; reviewed_count?: number; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/memory/consolidate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ limit }),
    signal: AbortSignal.timeout(25000),
  });
  return resp.json();
}

export async function ingestMemoryItem(
  payload: { title: string; content: string; source_type?: string; thumbnail_b64?: string },
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/memory/ingest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(15000),
  });
  return resp.json();
}

export async function triggerServoAction(
  payload: { angle?: number; delta_deg?: number; reason: string; actor?: string },
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; angle?: number; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/action`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type: 'servo', force: true, ...payload }),
    signal: AbortSignal.timeout(5000),
  });
  return resp.json();
}

export async function triggerCameraAction(
  payload: {
    op: 'open' | 'close' | 'start_follow' | 'stop_follow' | 'policy' | 'auto_orient' | 'status';
    policy?: CameraControlPolicy;
    duration_s?: number;
    close_when_idle?: boolean;
    reason: string;
    actor?: string;
    owner?: string;
  },
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; status?: CameraControlStatus; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/action`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type: 'camera', ...payload }),
    signal: AbortSignal.timeout(8000),
  });
  return resp.json();
}

export async function triggerProactivePulse(
  payload?: {
    reason?: string;
    context?: string;
    force_speak?: boolean;
    client_today_events?: Array<{ date: string; start_time: string; title: string }>;
  },
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; spoke?: boolean; reply?: string; error?: string }> {
  const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/agent/proactive_pulse`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason: 'desktop_console', force_speak: true, ...payload }),
    signal: AbortSignal.timeout(45000),
  });
  return resp.json();
}

export async function fetchBoardMemories(
  query = '',
  limit = 20,
  baseUrl = getAuraHubBaseUrl(),
): Promise<Array<{ id: string; source_type: string; title: string; summary: string; anchored_memory: string; category: string; created_at: string }>> {
  try {
    const resp = await fetch(
      `${baseUrl.replace(/\/+$/, '')}/api/memory/search?q=${encodeURIComponent(query)}&limit=${limit}`,
      { signal: AbortSignal.timeout(3000) },
    );
    if (!resp.ok) return [];
    const data = await resp.json();
    return Array.isArray(data?.memories) ? data.memories : [];
  } catch {
    return [];
  }
}

export async function syncMemoriesToBoard(
  memories: Array<{ id: string; title: string; content: string; category?: string; project?: string }>,
  baseUrl = getAuraHubBaseUrl(),
): Promise<{ ok: boolean; added?: number; error?: string }> {
  try {
    const resp = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/memory/sync_from_pc`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ memories }),
      signal: AbortSignal.timeout(6000),
    });
    return await resp.json();
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}
