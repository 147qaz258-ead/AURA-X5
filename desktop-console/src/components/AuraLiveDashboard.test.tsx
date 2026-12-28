import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuraLiveDashboard } from './AuraLiveDashboard';
import type { AuraLiveTelemetry } from '../lib/auraConsole';

import { aggregate } from '../lib/liveSnapshot';
import { AuraDeviceProvider } from '../context/AuraDeviceContext';

const sampleTelemetry: AuraLiveTelemetry = {
  ok: true,
  ts: 1797244500,
  compute: {
    cpu_total_pct: 22.4,
    cpu_cores_pct: [18, 25, 11, 30, 21, 19, 26, 29],
    cpu_freq_mhz: 1500,
    soc_temp_c: 47.5,
    bpu_ratio_pct: 14,
    bpu_freq_mhz: 996,
    bpu_model: 'yolo11n_detect_bayese_640x640_nv12.bin',
    bpu_fps: 85.2,
    bpu_ms: 11.7,
    ram: { total_mb: 7080, used_mb: 1850, available_mb: 5230, cached_mb: 2800, pct: 26.1 },
    disk: { total_gb: 14.3, used_gb: 12.9, free_gb: 0.75, pct: 90.2 },
  },
  services: {
    'aura-x5-hdmi': true,
    'aura-dsh': true,
    'aura-local-memory': true,
    'aura-x5-llm': true,
    'aura-voice': true,
    'aura-gesture': true,
  },
  camera: {
    stream_path: '/follow/stream',
    snapshot_path: '/follow/snapshot.jpg',
    mode: 'auto',
    user_present: true,
    camera: {
      device: '/dev/ttyUSB0',
      baud: 460800,
      rotate: 270,
      streaming: true,
      fps: 4.5,
      width: 240,
      height: 320,
      frames_ok: 1200,
      frame_age_ms: 180,
    },
    detector: { backend: 'yunet', score_threshold: 0.5 },
    tracker: { state: 'locked', track_id: 1 },
    controller: { config: { sensitivity: 1.0, deadzone: 0.1 } },
    servo: { angle: 105 },
  },
  efield: {
    online: true,
    sensor: 'SEN0202 (MGC3130 3D E-Field)',
    hand_present: true,
    x: 0.612,
    y: 0.428,
    z: 0.31,
    active: true,
    touched: ['center'],
    airwheel_angle: 12,
    last_kind: 'flick_right',
    last_label: '向右挥手',
    trail: [{ x: 0.5, y: 0.4, z: 0.4, ts: 1797244499 }, { x: 0.612, y: 0.428, z: 0.31, ts: 1797244500 }],
    recent_events: [{ kind: 'flick_right', label: '向右挥手', ts: 1797244500 }],
  },
  audio: {
    online: true,
    state: 'LISTENING',
    muted: false,
    volume: 186,
    volume_pct: 97,
    profile: 'deepseek_chan',
    wake_mode: 'smart',
    gain: 8.2,
    floor_raw: 0.0027,
    energy: 0.42,
    energy_mode: 'listening',
    sample_rate: 16000,
    bands: [0.3, 0.5, 0.7, 0.4, 0.2, 0.1, 0.2, 0.3, 0.4, 0.5, 0.4, 0.3, 0.2, 0.2, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1],
    band_hz: [80, 110, 145, 190, 245, 315, 400, 505, 635, 795, 990, 1230, 1520, 1875, 2300, 2810, 3420, 4150, 5020, 6050],
    peak_hz: 520,
    rms: 0.0145,
    db: -36.8,
    speaking: true,
    last_transcript: '查看今天的安排',
    last_reply: '好的',
    agent_backends: { deepseek: true, local_qwen: true, vision_glm4v: true },
  },
  servo: { angle: 105, mode: 'auto' },
  ai_modules: {
    local_memory: {
      ok: true,
      stored_memories: 14,
      worker: { running: true, model: 'Qwen2.5-1.5B-Instruct-Q4_K_M.gguf', n_ctx: 1024, threads: 6 },
      stats: { total_requests: 20, llm_runs: 12, deduped: 8, avg_llm_ms: 14200 },
    },
    offline_ocr_ready: true,
    last_ocr_ms: 3420,
    proactive_pending: 1,
    proactive_total: 5,
    dsh_port: 3081,
    dsh_active: true,
    dsh_status: 'resident_ready',
    resident_dsh: {
      ok: true,
      online: true,
      resident: true,
      status: 'resident_ready',
      port: 3081,
      model: 'board-brain-v1',
      tools: ['read_body_context', 'screen_surface', 'body_feedback', 'sleep_silent'],
    },
    system1_gate: {
      ok: false,
      enabled: false,
      online: false,
      status: 'disabled',
      port: 18083,
      label: '未开启（直通中心大脑）',
    },
    privacy_shield: false,
    kill_latched: false,
  },
};

describe('AuraLiveDashboard', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shares a live snapshot and hides pairing guidance', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true, json: async () => sampleTelemetry,
    } as Response);
    render(<AuraDeviceProvider><AuraLiveDashboard onClose={() => undefined} /></AuraDeviceProvider>);
    await waitFor(() => expect(screen.getByText(/已连接 ·/)).toBeInTheDocument());
    expect(screen.queryByText('打开配对向导')).toBeNull();
    expect(screen.getAllByText('CPU')).toHaveLength(5);
    expect(screen.getAllByText('BPU · hbm_runtime')).toHaveLength(2);
    expect(screen.getByText(/已存 14 条/)).toBeInTheDocument();
    expect(screen.getByText(/X 0.612/)).toBeInTheDocument();
    const layer = screen.getByText('人脸云台 YuNet');
    fireEvent.click(layer);
    expect(layer).toHaveAttribute('aria-pressed','false');
  });

  it('never uses reciprocal latency as FPS or attributes CPU time to BPU', () => {
    const s = aggregate('board',true,12,sampleTelemetry);
    expect(s.models[0].fps).toBeNull();
    expect(s.models[0].bpu_time_share_est_pct).toBeNull();
    expect(s.models[2]).not.toHaveProperty('bpu_time_share_est_pct');
    const next = aggregate('board',true,12,{...sampleTelemetry,
      samples:{detect:{ts:sampleTelemetry.ts, count:3, ms:14, avg_ms:12, fps:2}}},s);
    expect(next.models[0].bpu_time_share_est_pct).toBeCloseTo(2.4);
    expect(next.device.bpu_total_pct).toBe(14);
    const off = aggregate('board',false,null,null,next);
    expect(off.device.bpu_history).toEqual([]);
    expect(off.services.every(x => x.status === 'offline')).toBe(true);
    expect(off.gesture).toBeNull();
  });

  it('shows Agent-owned standby state and wake preview actions when camera is sleeping', async () => {
    const standbyTelemetry: AuraLiveTelemetry = {
      ...sampleTelemetry,
      camera: {
        ...sampleTelemetry.camera,
        mode: 'idle',
        user_present: null,
        control: {
          policy: 'agent_only',
          owner: 'none',
          active: false,
          streaming: false,
          power_state: 'standby',
          blocked: false,
          follow_mode: 'idle',
        },
        camera: {
          ...sampleTelemetry.camera.camera,
          streaming: false,
          fps: 0,
        },
      },
    };
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => standbyTelemetry,
    } as Response);

    render(<AuraDeviceProvider><AuraLiveDashboard onClose={() => undefined} /></AuraDeviceProvider>);

    await waitFor(() => {
      expect(screen.getByText(/相机待命/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /唤醒 30 秒/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /按需自动休眠/ })).toBeInTheDocument();
  });
});
