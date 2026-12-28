import { beforeEach, describe, expect, it } from 'vitest';
import {
  DEFAULT_AURA_HUB_URL,
  classifyProactiveObserveResponse,
  getAuraHubBaseUrl,
  proposalSchedule,
  setAuraHubBaseUrl,
} from './auraConsole';

describe('proposed calendar entries', () => {
  it('requires an explicit date, local time and title', () => {
    for (const start_at of [undefined, '2026-12-15', '2026-02-29T12:00', '2026-12-15T25:00']) {
      expect(() => proposalSchedule({ title: '评审', start_at })).toThrow();
    }
    expect(() => proposalSchedule({ title: ' ', start_at: '2026-12-15T09:30' })).toThrow();
    expect(proposalSchedule({ title: ' 评审 ', start_at: '2026-12-15T09:30' }))
      .toEqual({ title: '评审', date: '2026-12-15', start: '09:30' });
  });

  it('uses the PC local day and wall time for offset timestamps', () => {
    const start_at = new Date(2026, 11, 15, 0, 30).toISOString();
    expect(proposalSchedule({ title: '评审', start_at }))
      .toEqual({ title: '评审', date: '2026-12-15', start: '00:30' });
  });
});

describe('auraConsole RDK X5 board defaults and observe classification', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('defaults Hub URL to the RDK X5 board instead of PC localhost', () => {
    expect(getAuraHubBaseUrl()).toBe(DEFAULT_AURA_HUB_URL);
    expect(getAuraHubBaseUrl()).not.toContain('127.0.0.1');
    setAuraHubBaseUrl('http://192.168.50.88:18080');
    expect(getAuraHubBaseUrl()).toBe('http://192.168.50.88:18080');
  });

  it('distinguishes System 1 silent filtering from resident dsh wakeups', () => {
    const s1 = classifyProactiveObserveResponse(
      {
        ok: true,
        skipped: true,
        system1_filtered: true,
        system1_signals: { passed: false, tokens_saved: 640, reason: '静态代码页面未变化' },
      },
      'VS Code',
    );
    expect(s1.kind).toBe('system1_filtered');
    expect(s1.message).toContain('已被 System 1 静默过滤');
    expect(s1.message).toContain('640');

    const dsh = classifyProactiveObserveResponse(
      {
        ok: true,
        delegated_to: 'resident_dsh',
        skipped: false,
        reason: 'delegated_to_resident_dsh',
      },
      '微信 - 项目群',
    );
    expect(dsh.kind).toBe('dsh_woken');
    expect(dsh.message).toContain('已唤醒常驻 dsh 处理');
  });
});
