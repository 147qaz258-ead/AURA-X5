import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentHubOverview } from '../lib/auraConsole';
import { AgentStudioPanel } from './AgentStudioPanel';

const MOCK_OVERVIEW: AgentHubOverview = {
  ok: true,
  ts: 1735200000,
  models: {
    auto_servo_choreography: false,
    camera_control_policy: 'agent_only',
  },
  resident_dsh: {
    ok: true,
    online: true,
    resident: true,
    status: 'resident_ready',
    port: 3081,
    agent_id: 'aura-board-brain-main',
    body_base_url: 'http://127.0.0.1:18080',
    provider: 'board-provider',
    model: 'board-brain-v1',
    tools: ['read_body_context', 'screen_surface', 'body_feedback', 'sleep_silent'],
    safety_belt: {
      hourly_used: 2,
      hourly_limit: 6,
      cooldown_remaining_s: 45,
      min_cooldown_s: 120,
      circuit_open: false,
      consecutive_failures: 0,
    },
  },
  system1_gate: {
    ok: false,
    enabled: false,
    online: false,
    status: 'disabled',
    port: 18083,
    label: '未开启（直通中心大脑）',
  },
  safety_belt: {
    hourly_used: 2,
    hourly_limit: 6,
    cooldown_remaining_s: 45,
    min_cooldown_s: 120,
    circuit_open: false,
    consecutive_failures: 0,
  },
  screen_state: {
    mode: 'action_card',
    status_banner: 'PENDING APPROVAL',
    action_type: 'create_calendar_event',
    proposal_id: 'card-1',
    proposal_title: '15:00 项目联调提醒',
    proposal_summary: '日历显示 10 分钟后有项目联调且你正在编码。',
    active_trace_id: 'tr-live-card-1',
    card_buttons: [
      { id: 'btn_go', label: '立刻查看', intent: 'accept' },
      { id: 'btn_later', label: '稍后提醒', intent: 'snooze' },
    ],
    privacy_shield: false,
    kill_latched: false,
    connected_pc: true,
    window_title: 'VS Code - aura_x5',
  },
  blackbox_traces: [
    {
      trace_id: 'tr-live-card-1',
      timestamp: '2026-12-28T15:50:20.000+08:00',
      source: 'calendar_changed',
      context_snapshot: { desktop: { window_title: 'VS Code - aura_x5' } },
      system1_signals: {
        decision: 'pass',
        passed: true,
        confidence: 0.91,
        reason: '检测到临近日程与编码冲突',
        latency_ms: 18,
      },
      brain_decision: {
        kind: 'ACTION_CARD',
        title: '15:00 项目联调提醒',
        reason: '日历显示 10 分钟后有项目联调且你正在编码。',
        buttons: [
          { id: 'btn_go', label: '立刻查看', intent: 'accept' },
          { id: 'btn_later', label: '稍后提醒', intent: 'snooze' },
        ],
      },
      tool_calls: [
        {
          tool: 'read_body_context',
          arguments: { include_memories: true },
          result: { ok: true },
          ok: true,
          duration_ms: 8.4,
          timestamp: '2026-12-28T15:50:19.000+08:00',
        },
        {
          tool: 'screen_surface',
          arguments: { mode: 'ACTION_CARD', title: '15:00 项目联调提醒' },
          result: { ok: true, proposal_id: 'card-1' },
          ok: true,
          duration_ms: 12.1,
          timestamp: '2026-12-28T15:50:20.000+08:00',
        },
      ],
      user_feedback: {
        feedback: 'snooze',
        raw_decision: 'snooze',
        actor: 'touch_7inch',
        button_id: 'btn_later',
        timestamp: '2026-12-28T15:50:25.000+08:00',
      },
    },
    {
      trace_id: 'tr-s1-drop-2',
      timestamp: '2026-12-28T15:48:00.000+08:00',
      source: 'pc_screen',
      context_snapshot: {},
      system1_signals: {
        decision: 'filter',
        passed: false,
        confidence: 0.96,
        tokens_saved: 750,
        reason: '静态文档画面无变化',
      },
      brain_decision: {
        kind: 'SILENT',
        reason: 'System 1 已拦截，未唤醒中心大脑',
      },
      tool_calls: [],
      user_feedback: null,
    },
  ],
  playground: {
    seq: 12,
    stations: [
      { id: 'resident_dsh', label: '常驻中心大脑 (dsh)', state: 'active', last_summary: '已处理 user_chat', last_ts: 1735200000, detail: {} },
      { id: 'system1_gate', label: '端侧看屏快筛 (System 1)', state: 'idle', last_summary: '未开启（直通中心大脑）', last_ts: 0, detail: {} },
      { id: 'memory_agent', label: '记忆工坊', state: 'active', last_summary: '已写入截屏记忆', last_ts: 1735200000, detail: {} },
      { id: 'servo_controller', label: '舵机与朝向云台', state: 'active', last_summary: '90° → 150°', last_ts: 1735200000, detail: {} },
      { id: 'camera_controller', label: '视觉感知眼', state: 'idle', last_summary: '休眠省电', last_ts: 1735200000, detail: {} },
      { id: 'scheduler', label: '自唤醒钟楼', state: 'idle', last_summary: '60s 后汇报', last_ts: 1735200000, detail: {} },
    ],
    dynamic_agents: [],
  },
  events: [
    {
      seq: 11,
      ts: 1735199995,
      time: '15:50:15.000',
      agent: 'memory_agent',
      kind: 'memory_ingest',
      summary: '已写入截屏记忆：修复了构建报错',
      status: 'ok',
      detail: { thumbnail_b64: 'AAAA' },
    },
  ],
  turns: [
    {
      id: 'turn-1',
      ts: 1735200000,
      time: '15:50:20.000',
      source: 'desktop_studio',
      user_text: '请你转到左边60度',
      final_reply: '已向左转动60度到150度。',
      ok: true,
      error: '',
      model_tier: 'resident_dsh',
      model_name: 'board-brain-v1',
      total_ms: 420,
      tool_calls: [{ name: 'body_feedback', arguments: { servo_delta_deg: 60 }, result: { ok: true, angle: 150 } }],
    },
  ],
  wakeups: [
    { id: 'wake-1', goal: '汇报日志处理进展', context: '', trigger_at_iso: '2026-12-28T16:00:00+08:00', created_at_iso: '2026-12-28T15:50:00+08:00', created_by: 'resident_dsh', repeat_interval_s: 0, status: 'scheduled', remaining_s: 60, last_result: '' },
  ],
  servo: {
    status: { owner: 'dsh_central_brain', angle: 150, min_angle: 30, max_angle: 150, commands: 1, rejected: 0, last_error: null, output_active: true },
    follow_mode: 'idle',
    auto_choreography: false,
    trace: [
      { seq: 1, ts: 1735200000, time: '15:50:20.100', source: 'agent', actor: 'dsh_central_brain', reason: '用户要求向左转60度', from_angle: 90, requested_angle: 150, applied_angle: 150, delta_deg: 60, ok: true, error: null, owner_before: 'none', owner_after: 'dsh_central_brain', force: true },
    ],
  },
  camera: {
    policy: 'agent_only',
    status: {
      policy: 'agent_only',
      owner: 'none',
      active: false,
      streaming: false,
      power_state: 'standby',
      blocked: false,
      follow_mode: 'idle',
      opens: 1,
      captures: 1,
      rejected: 0,
    },
    trace: [
      { seq: 1, ts: 1735200001, time: '15:50:21.000', action: 'capture', actor: 'dsh_central_brain', reason: '查看桌面状态', ok: true, error: null, policy: 'agent_only', owner_before: 'none', owner_after: 'none', power_state: 'standby', woke_temporarily: true, slept_after: true },
    ],
  },
  memory_service: { ok: true, stored_memories: 15 },
  recent_memories: [{ id: 'm1', source_type: 'pc_memory_sync', title: '调试', summary: '用户正在调试舵机白盒', anchored_memory: '用户正在调试舵机白盒', category: 'coding', created_at: '2026-12-28' }],
};

describe('AgentStudioPanel', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('renders real resident_dsh chat, decision closed-loop timeline, real runtime card without fake model knobs, and spatial stations', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => MOCK_OVERVIEW,
    } as Response);

    render(<AgentStudioPanel />);

    // Chat + collapsible tool call trace + Decision Timeline shown by default
    await waitFor(() => {
      expect(screen.getByText('请你转到左边60度')).toBeInTheDocument();
      expect(screen.getByText('已向左转动60度到150度。')).toBeInTheDocument();
      expect(screen.getByText(/折叠\/展开工具调用轨迹/)).toBeInTheDocument();
      expect(screen.getByText(/ACTION_CARD · 7 寸屏卡片/)).toBeInTheDocument();
      expect(screen.getByText(/System 1 拦截 · 节省 Token/)).toBeInTheDocument();
      expect(screen.getByText(/button_id: btn_later/)).toBeInTheDocument();
    });

    // Fake model config tab/knobs are completely gone
    expect(screen.queryByRole('tab', { name: /模型配置/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('对话模型选择')).not.toBeInTheDocument();

    // Real Brain Runtime tab shows :3081 online, model, 4 atomic tools, safety belt quota & cooldown
    fireEvent.click(screen.getByRole('tab', { name: /大脑运行态/ }));
    expect(screen.getByText('board-provider / board-brain-v1')).toBeInTheDocument();
    expect(screen.getByText('read_body_context')).toBeInTheDocument();
    expect(screen.getByText('screen_surface')).toBeInTheDocument();
    expect(screen.getByText('body_feedback')).toBeInTheDocument();
    expect(screen.getByText('sleep_silent')).toBeInTheDocument();
    expect(screen.getByText('2 / 6')).toBeInTheDocument();
    expect(screen.getByText('45.0 s')).toBeInTheDocument();

    // Spatial station map shows resident_dsh and system1_gate (no legacy orchestrator)
    fireEvent.click(screen.getByRole('button', { name: /展开具身工位地图/ }));
    await waitFor(() => {
      expect(screen.getByText('常驻中心大脑 (dsh)')).toBeInTheDocument();
      expect(screen.getByText('端侧看屏快筛 (System 1)')).toBeInTheDocument();
      expect(screen.getByAltText('记忆智能体搬运中的真实画面')).toBeInTheDocument();
    });
  });

  it('sends chat with wait=true and immediately displays confirmed reply without losing message', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/api/agent/chat')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            delegated_to: 'resident_dsh',
            reply: '已核实板端状态，一切正常。',
            turn: {
              id: 'turn-live-99',
              ts: 1735200100,
              time: '15:52:00',
              source: 'desktop_studio',
              user_text: '汇报当前状态',
              final_reply: '已核实板端状态，一切正常。',
              ok: true,
              error: '',
              model_tier: 'resident_dsh',
              model_name: 'board-brain-v1',
              total_ms: 310,
              tool_calls: [{ name: 'read_body_context', arguments: {}, result: { ok: true } }],
            },
          }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => MOCK_OVERVIEW,
      } as Response;
    });

    render(<AgentStudioPanel />);
    await waitFor(() => expect(screen.getByText(/常驻 dsh :3081 · 在线/)).toBeInTheDocument());

    const input = screen.getByPlaceholderText('直接对板端常驻 dsh 说点什么…') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '汇报当前状态' } });
    fireEvent.click(screen.getByRole('button', { name: /发送/ }));

    await waitFor(() => {
      expect(screen.getByText('已核实板端状态，一切正常。')).toBeInTheDocument();
    });

    const chatCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/api/agent/chat'));
    expect(chatCall).toBeDefined();
    const sentBody = JSON.parse(String((chatCall?.[1] as RequestInit)?.body ?? '{}')) as Record<string, unknown>;
    expect(sentBody.wait).toBe(true);
    expect(sentBody.text).toBe('汇报当前状态');
  });

  it('preserves user message and allows restore when offline without silent failure', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Failed to fetch'));
    render(<AgentStudioPanel />);

    await waitFor(() => {
      expect(screen.getByText(/RDK X5 暂未连接/)).toBeInTheDocument();
    });

    const input = screen.getByPlaceholderText('直接对板端常驻 dsh 说点什么…') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '帮我梳理下今天下午的安排' } });
    fireEvent.click(screen.getByRole('button', { name: /发送/ }));

    await waitFor(() => {
      expect(screen.getByText('帮我梳理下今天下午的安排')).toBeInTheDocument();
      expect(screen.getByText(/发送未完成（消息已保留）/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '放回输入框' }));
    expect(input.value).toBe('帮我梳理下今天下午的安排');
  });
});
