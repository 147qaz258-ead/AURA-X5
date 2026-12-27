/**
 * Shared runtime state, connection-aware helpers, friendly labels,
 * and single-channel HUD scheduler for the 7-inch AURA-X5 companion UI.
 */

export const CHAR_STATE_LABELS = {
  IDLE: '待机陪伴',
  LISTENING: '正在倾听',
  THINKING: '思考中',
  SPEAKING: '正在回复',
  HAPPY: '开心',
  SURPRISED: '惊喜',
  SLEEPING: '休眠中',
  INTERACTING: '互动中',
};

export function formatCharStateLabel(state, fallback = '待机陪伴') {
  const key = String(state || '').toUpperCase();
  return CHAR_STATE_LABELS[key] || fallback;
}

export function createHudManager({ gestureHud, volumeHud, volumeFill, volumeVal, announcement }) {
  let activeTimer = null;

  function clearAll() {
    clearTimeout(activeTimer);
    activeTimer = null;
    if (gestureHud) gestureHud.hidden = true;
    if (volumeHud) volumeHud.hidden = true;
  }

  function showToast(message, { tone = 'info', duration = 2400 } = {}) {
    const clean = String(message ?? '').trim();
    if (!clean) return;
    clearAll();
    if (announcement) announcement.textContent = clean;
    if (gestureHud) {
      gestureHud.dataset.tone = tone;
      gestureHud.textContent = clean;
      gestureHud.hidden = false;
      activeTimer = setTimeout(() => {
        gestureHud.hidden = true;
        activeTimer = null;
      }, duration);
    }
  }

  function showVolume(pct, duration = 1800) {
    const clamped = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    clearAll();
    if (volumeFill) volumeFill.style.width = `${clamped}%`;
    if (volumeVal) volumeVal.textContent = `${clamped}%`;
    if (volumeHud) {
      volumeHud.hidden = false;
      activeTimer = setTimeout(() => {
        volumeHud.hidden = true;
        activeTimer = null;
      }, duration);
    }
  }

  return {
    clearAll,
    showToast,
    showVolume,
  };
}

export function createRuntimeBus() {
  let wsConnected = false;
  let pcOnline = false;
  let apiOnline = false;
  const listeners = new Set();

  function snapshot() {
    const mode = wsConnected || apiOnline ? (pcOnline ? 'paired_online' : 'board_only') : 'offline';
    return { wsConnected, pcOnline, apiOnline, mode };
  }

  function notify() {
    const state = snapshot();
    for (const fn of listeners) {
      try {
        fn(state);
      } catch {
        // Isolate subscriber errors
      }
    }
  }

  return {
    getState: snapshot,
    setWsConnected(value) {
      const next = Boolean(value);
      if (wsConnected === next) return;
      wsConnected = next;
      if (!next) pcOnline = false;
      notify();
    },
    setPcOnline(value) {
      const next = Boolean(value);
      if (pcOnline === next) return;
      pcOnline = next;
      notify();
    },
    setApiOnline(value) {
      const next = Boolean(value);
      if (apiOnline === next) return;
      apiOnline = next;
      notify();
    },
    subscribe(fn) {
      listeners.add(fn);
      fn(snapshot());
      return () => listeners.delete(fn);
    },
  };
}
