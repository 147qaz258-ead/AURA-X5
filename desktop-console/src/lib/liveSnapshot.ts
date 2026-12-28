import type { AuraLiveTelemetry, BlackboxTraceRecord } from './auraConsole';

export const services = {
  'aura-x5-hdmi': '7 寸主控与视觉',
  'aura-dsh': '常驻中心大脑 (:3081)',
  'aura-local-memory': '本地记忆引擎',
  'aura-x5-llm': '语音对话引擎',
  'aura-voice': '语音听写与播报',
  'aura-gesture': '隔空手势感应',
};
const names = {
  detect: 'YOLO11n', pose: 'YOLO11n-Pose', face: 'YuNet', ocr: 'RapidOCR',
  asr: 'SenseVoice', tts: 'WhaleTTSEngine', memory: '本地记忆引擎',
};
type Id = keyof typeof names;
type State = 'active' | 'idle' | 'sleeping' | 'unavailable';
type History = { time: number; count: number }[];
export type LiveEvent = {
  timestamp: number; source: string; detail: string; latency_ms: number | null;
  dsh_decision: 'SILENT' | 'TIMELINE_NOTE' | 'ACTION_CARD' | null;
  screen_echo: string | null;
};
type Model = {
  id: Id; name: string; compute_unit: 'BPU' | 'CPU'; mode: 'continuous' | 'on_demand';
  status: State; fps: number | null; latency_ms: number | null; recent_latency_ms: number[];
  call_count_1m: number | null; last_summary: string; updated_at: number | null;
  bpu_time_share_est_pct?: number | null; history: History; changed: boolean;
};
const numeric = (v?: number | null) => v != null && Number.isFinite(v) ? v : null;
function traceEvents(records: BlackboxTraceRecord[]): LiveEvent[] {
  return records.flatMap(t => {
    const d = t.brain_decision;
    if (!d || !['SILENT', 'TIMELINE_NOTE', 'ACTION_CARD'].includes(d.kind)) return [];
    const screen = t.tool_calls?.find(c => c.tool === 'screen_surface' && c.ok && c.result?.ok === true);
    return [{
      timestamp: Date.parse(t.timestamp) / 1000, source: t.trigger_source || t.source || 'dsh',
      detail: d.title || d.note || d.reason || t.signal_type || '决策',
      latency_ms: null, dsh_decision: d.kind as LiveEvent['dsh_decision'],
      screen_echo: t.user_feedback?.feedback || (screen ? '7 寸屏接口已确认' : null),
    }];
  });
}

export function aggregate(endpoint: string, connected: boolean, latency: number | null,
  live: AuraLiveTelemetry | null, previous?: { ts: number; device: { endpoint: string; bpu_history: number[] }; models: Model[]; events: LiveEvent[]; live: AuraLiveTelemetry | null }, traces: BlackboxTraceRecord[] = []) {
  const t = connected ? live : null;
  const now = t?.ts ?? 0;
  const old = previous?.device.endpoint === endpoint && t && previous.ts <= now ? previous : undefined;
  const c = t?.compute, cam = t?.camera, a = t?.audio, ai = t?.ai_modules;
  const mem = ai?.local_memory, samples = t?.samples;
  const modelNames = { ...names, memory: mem?.worker?.model?.split('/').pop()?.replace(/[-.]Q[0-9].*\.gguf$/i, '') || names.memory };
  const bpu = numeric(c?.bpu_ratio_pct);
  const device = {
    connected, endpoint, latency_ms: connected ? latency : null, temp_c: numeric(c?.soc_temp_c),
    mem_total_mb: c?.ram?.total_mb || null, mem_used_mb: c?.ram?.total_mb ? numeric(c.ram.used_mb) : null,
    cpu_total_pct: numeric(c?.cpu_total_pct), bpu_total_pct: bpu,
    bpu_history: [...(old?.device.bpu_history ?? []), ...(bpu == null ? [] : [bpu])].slice(-48) as number[],
  };
  const lights = Object.entries(services).map(([id, name]) => {
    let up = t?.services?.[id];
    if (id === 'aura-dsh') up = ai?.resident_dsh?.online ?? ai?.dsh_active ?? up;
    if (id === 'aura-gesture' && up) up = t?.efield?.online;
    const idle = (id === 'aura-local-memory' && !mem?.worker?.busy && mem?.worker?.running)
      || (id === 'aura-voice' && a?.muted);
    const status: 'offline' | 'idle' | 'active' = !up ? 'offline' : idle ? 'idle' : 'active';
    return { id, name, status };
  });
  const streaming = !!cam?.camera?.streaming && !cam.control?.blocked && !ai?.privacy_shield && !ai?.kill_latched
    && (cam.camera.frame_age_ms ?? 0) < 2000;
  const frame = streaming ? cam?.overlay : undefined;
  const pose = cam?.pose, obs = streaming && pose?.available ? pose.observation : undefined;
  const posture = !obs ? '未采集' : !obs.person_detected ? '未检测到人体' :
    [obs.slouching ? '低头' : '未见低头', obs.waving && '挥手'].filter(Boolean).join(' · ');
  const overlay = {
    frame, detections: frame?.detections ?? [], poses: frame?.poses ?? [], faces: frame?.faces ?? [],
    gimbal: { angle: numeric(t?.servo?.angle), distance: null, posture, present: streaming ? cam?.user_present : null },
  };
  const touch = samples?.touch;
  const gesture = t?.efield?.online ? { ...t.efield, touch_count: samples?.touch_count,
    touched: touch?.electrode && now - touch.ts < .8 ? [touch.electrode] : t.efield.touched ?? [] } : null;
  const events: LiveEvent[] = [...(old?.events ?? []), ...traceEvents(traces)];
  const labels = new Map<string, number>();
  overlay.detections.forEach(box => labels.set(box.label, (labels.get(box.label) ?? 0) + 1));
  const roll = overlay.faces[0]?.roll_deg;
  const summaries = {
    detect: Array.from(labels, ([label, n]) => label + ' ×' + n).join(' · ') || '桌面按需扫描 · 无摄像头框',
    pose: posture, face: cam?.detector?.backend === 'haar' ? '已回退 Haar' :
      (cam?.user_present == null ? '在座未采集' : cam.user_present ? '在座' : '离座') +
      ' · 双眼 ' + (roll == null ? '未采集' : roll + '°'),
    ocr: samples?.ocr ? samples.ocr.lines + ' 行 · ' + (samples.ocr.preview || '无文本') : '',
    asr: a?.last_transcript || '', tts: [a?.profile, samples?.tts?.emotion, a?.last_reply].filter(Boolean).join(' · '),
    memory: mem?.stored_memories == null ? '' : '已存 ' + mem.stored_memories + ' 条',
  };
  const models: Model[] = (Object.keys(names) as Id[]).map(id => {
    const prev = old?.models.find(m => m.id === id);
    const isBpu = id === 'detect' || id === 'pose';
    const continuous = id === 'pose' || id === 'face';
    const sample = id === 'memory' || id === 'pose' || id === 'face' ? undefined : samples?.[id];
    const count = id === 'pose' ? pose?.frames : id === 'face' ? cam?.processed_frames : mem?.stats?.llm_runs;
    const available = { detect: c?.bpu_model?.includes('yolo11n_detect'), pose: pose?.available,
      face: cam?.detector?.backend === 'yunet', ocr: ai?.offline_ocr_ready, asr: a?.online,
      tts: a?.online, memory: mem?.worker?.running }[id];
    const history: History = continuous && streaming && available && count != null ?
      [...(prev?.history ?? []).filter(p => now - p.time < 12 && p.count <= count), { time: now, count }] : [];
    const first = history[0], last = history.at(-1);
    const changed = continuous ? !!last && last.count > 0 && prev?.history.at(-1)?.count !== last.count :
      id === 'memory' ? !!count && count > (prev?.history.at(-1)?.count ?? count) :
      !!sample && sample.ts !== prev?.updated_at;
    if (id === 'memory' && count != null) history.push({ time: now, count });
    const updated_at = sample?.ts ?? (changed ? now : prev?.updated_at ?? null);
    const recent = updated_at != null && now - updated_at < (id === 'pose' ? 6 : 2);
    const running = id === 'memory' ? mem?.worker?.busy || recent : id === 'tts' ?
      a?.speaking || a?.state === 'SPEAKING' : id === 'asr' ? a?.state === 'RECOGNIZING' || recent : recent;
    const status: State = !available ? 'unavailable' : continuous && !streaming ? 'sleeping' : running ? 'active' : 'idle';
    const fps = status !== 'active' ? null : id === 'detect' ? numeric(sample?.fps) :
      first && last && last.time - first.time >= (id === 'pose' ? 5 : 1) && last.count > first.count ?
        (last.count - first.count) / (last.time - first.time) : null;
    const latency_ms = numeric(id === 'pose' ? count ? pose?.bpu_ms : null : id === 'face' ?
      count && available ? cam?.detect_ms : null : id === 'memory' ? count ? mem?.stats?.avg_llm_ms : null :
      id === 'tts' ? null : sample?.ms);
    const recent_latency_ms: number[] = [...(prev?.recent_latency_ms ?? []),
      ...(changed && latency_ms != null ? [latency_ms] : [])].slice(-40);
    const avg = id === 'detect' ? sample?.avg_ms : recent_latency_ms.length ?
      recent_latency_ms.reduce((x,y) => x+y, 0) / recent_latency_ms.length : null;
    if (changed && updated_at && (!continuous || (id === 'pose' && obs?.waving && !old?.live?.camera?.pose?.observation?.waving))) {
      events.push({ timestamp: updated_at, source: modelNames[id], detail: summaries[id] || '调用完成',
        latency_ms, dsh_decision: null, screen_echo: null });
    }
    return { id, name: modelNames[id], compute_unit: isBpu ? 'BPU' : 'CPU', mode: continuous ? 'continuous' : 'on_demand',
      status, fps, latency_ms, recent_latency_ms, history, changed, call_count_1m: sample?.count ?? null,
      last_summary: summaries[id], updated_at,
      ...(isBpu ? { bpu_time_share_est_pct: fps != null && avg != null ? fps * avg / 10 : null } : {}) };
  });
  return { ts: now, device, live: t, services: lights, streaming, overlay, gesture, models,
    events: Array.from(new Map(events.map(e => [e.timestamp + e.source, e])).values())
      .sort((x,y) => y.timestamp - x.timestamp).slice(0,20) };
}

export type LiveSnapshot = ReturnType<typeof aggregate>;
