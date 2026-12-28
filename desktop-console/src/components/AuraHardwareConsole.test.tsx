import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { invoke } from '@tauri-apps/api/core';
import { AuraHardwareConsole } from './AuraHardwareConsole';

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it('polls without executing, then dispatches the reviewed schedule once through DesktopCapabilityRegistry and acknowledges it', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
  const proposal = {
    id: 'prop-1',
    status: 'approved',
    title: '联调',
    action_type: 'create_calendar_event',
    action_payload: { title: '联调', start_at: '2026-12-15T15:30' },
    execution_grant: 'grant-token-1',
    created_at: '2026-12-14T12:00:00',
  };
  const calls = vi.mocked(invoke);
  calls.mockImplementation(async (cmd, args) => {
    if (cmd === 'paired_proposal' && (args as { op: string }).op === 'list') {
      return { ok: true, proposals: [proposal] };
    }
    if (cmd === 'execute_registered_capability') {
      return { ok: true, message: '日程已保存，2026-12-15 15:30 · 联调', data: {} };
    }
    return { ok: true };
  });
  render(<AuraHardwareConsole onSchedule={vi.fn()} />);
  const execute = await screen.findByRole('button', { name: /在此电脑执行/ });
  expect(calls.mock.calls.filter(([cmd]) => cmd === 'execute_registered_capability')).toHaveLength(0);
  fireEvent.click(execute);
  fireEvent.click(execute);
  await waitFor(() => expect(calls).toHaveBeenCalledWith('paired_proposal', expect.objectContaining({
    op: 'complete',
    args: expect.objectContaining({ ok: true, proposal_id: 'prop-1' }),
  })));
  expect(calls.mock.calls.filter(([cmd]) => cmd === 'execute_registered_capability')).toEqual([
    [
      'execute_registered_capability',
      {
        proposalId: 'prop-1',
        actionType: 'create_calendar_event',
        grantToken: 'grant-token-1',
        payload: { title: '联调', date: '2026-12-15', start: '15:30' },
      },
    ],
  ]);
});

it('allows completing a missing schedule date/time in place before approval', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
  const incompleteProposal = {
    id: 'prop-incomplete',
    status: 'pending_approval',
    title: '待补日期或时间 · 评审',
    summary: '明天评审',
    action_type: 'create_calendar_event',
    action_label: '写入日历',
    action_payload: { title: '方案评审', start_at: '' },
    created_at: '2026-12-14T12:00:00',
  };
  const calls = vi.mocked(invoke);
  calls.mockImplementation(async (cmd, args) => {
    if (cmd === 'paired_proposal') {
      const { op } = args as { op: string };
      if (op === 'list') return { ok: true, proposals: [incompleteProposal] };
      if (op === 'edit') return { ok: true, proposal: { ...incompleteProposal, action_payload: { title: '方案评审', start_at: '2026-12-15T14:30:00' } } };
    }
    return { ok: true };
  });
  render(<AuraHardwareConsole onSchedule={vi.fn()} />);
  const approveButton = await screen.findByRole('button', { name: /批准并执行/ });
  expect(approveButton).toBeDisabled();
  fireEvent.change(screen.getByLabelText('补全日历日期'), { target: { value: '2026-12-15' } });
  fireEvent.change(screen.getByLabelText('补全日历时间'), { target: { value: '14:30' } });
  fireEvent.click(screen.getByRole('button', { name: '保存日程时间' }));
  await waitFor(() => expect(calls).toHaveBeenCalledWith('paired_proposal', expect.objectContaining({
    op: 'edit',
    args: expect.objectContaining({
      proposal_id: 'prop-incomplete',
      action_payload: expect.objectContaining({ title: '方案评审', start_at: '2026-12-15T14:30:00' }),
    }),
  })));
});

it('displays distinct feedback for System 1 silent filter vs resident dsh wake on observe', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
  const calls = vi.mocked(invoke);
  let observeCount = 0;
  calls.mockImplementation(async (cmd, args) => {
    if (cmd === 'proactive_daemon_status') {
      return {
        enabled: true,
        online: true,
        ingestedCount: 4,
        filteredBySystem1Count: 3,
        wokenDshCount: 1,
        proposalsTriggered: 0,
        executedCount: 0,
        syncedMemories: 2,
        lastObserveOutcome: 'system1_filtered',
        lastObserveAt: '19:50:00',
        lastAction: '已被 System 1 静默过滤（节省 Token）：静态页面',
      };
    }
    if (cmd === 'paired_proposal') {
      const { op } = args as { op: string };
      if (op === 'list') return { ok: true, proposals: [], board_dsh_active: true };
      if (op === 'observe') {
        observeCount += 1;
        if (observeCount === 1) {
          return {
            ok: true,
            skipped: true,
            system1_filtered: true,
            system1_signals: { passed: false, tokens_saved: 500, reason: '低变化窗口' },
          };
        }
        return {
          ok: true,
          delegated_to: 'resident_dsh',
          skipped: false,
          reason: 'delegated_to_resident_dsh',
        };
      }
    }
    return { ok: true };
  });

  render(<AuraHardwareConsole onSchedule={vi.fn()} />);

  const input = await screen.findByPlaceholderText(/输入一段消息或工作内容/);
  fireEvent.change(input, { target: { value: '静态页面观察' } });
  fireEvent.click(screen.getByRole('button', { name: '送设备生成建议' }));
  await waitFor(() => {
    expect(screen.getAllByText(/已被 System 1 静默过滤/).length).toBeGreaterThan(0);
  });

  fireEvent.change(input, { target: { value: '明天 15:00 评审' } });
  fireEvent.click(screen.getByRole('button', { name: '送设备生成建议' }));
  await waitFor(() => {
    expect(screen.getAllByText(/已唤醒常驻 dsh 处理/).length).toBeGreaterThan(0);
  });
});
