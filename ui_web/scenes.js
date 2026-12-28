import { mountCompanions } from './companions.js?v=3';
import { mountProjection } from './projection.js?v=2';
import { launch } from './flight.js?v=5';
import { mountSky } from './sky.js?v=2';
import { mountCalendar } from './calendar.js?v=6';
import { mountPlayground } from './playground.js?v=5';
import { createHudManager, createRuntimeBus, formatCharStateLabel } from './runtime_bus.js?v=1';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const demo = new URLSearchParams(location.search).has('demo');
const stage = $('#stage');

const rooms = [
  { id: 'now', label: '此刻', icon: 'orbit', pose: 'idle', line: '我在这里，有事就叫我。' },
  { id: 'calendar', label: '日历', icon: 'calendar', pose: 'read', line: '选一天，我帮你翻翻安排。' },
  { id: 'playground', label: '工坊', icon: 'spark', pose: 'work', line: '这里是大家一起干活的工坊。' },
  { id: 'inbox', label: '收件箱', icon: 'inbox', pose: 'work', line: '手头有杂事的话，交给我吧。' },
  { id: 'memory', label: '投屏', icon: 'scan', pose: 'read', line: '想看电脑画面或最近记忆？点这里就行。' },
  { id: 'hw', label: '设置', icon: 'chip', pose: 'think', line: '声音、状态和朝向都在这里调整。' },
];

const paths = {
  orbit: '<circle cx="12" cy="12" r="3"/><ellipse cx="12" cy="12" rx="10" ry="6" transform="rotate(-35 12 12)"/><path d="M20 5v4m-2-2h4"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m-13 4h.01m4 0h.01m4 0h.01m-8 3h.01m4 0h.01"/>',
  inbox: '<path d="M3 13l3-8h12l3 8v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zm0 0h5l2 3h4l2-3h5"/>',
  book: '<path d="M12 7C9 4 5 4 3 5v14c3-1 6-1 9 2 3-3 6-3 9-2V5c-3-1-6-1-9 2v14m-6-11 3 1m-3 3 3 1m6-4 3-1m-3 5 3-1"/>',
  chip: '<rect x="5" y="5" width="14" height="14" rx="3"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
  spark: '<path d="M12 2c.9 6 3.1 8.1 9 9-5.9.9-8.1 3-9 9-.9-6-3.1-8.1-9-9 5.9-.9 8.1-3 9-9Zm7 14v6m-3-3h6M4 3v4M2 5h4"/>',
  check: '<path d="m5 12 5 5L20 7"/>',
  eye: '<path d="M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/>',
  left: '<path d="m15 6-6 6 6 6"/>',
  right: '<path d="m9 6 6 6-6 6"/>',
  scan: '<path d="M8 4H5a1 1 0 0 0-1 1v3m12-4h3a1 1 0 0 1 1 1v3M4 16v3a1 1 0 0 0 1 1h3m8 0h3a1 1 0 0 0 1-1v-3M4 12h16"/>',
  send: '<path d="m21 3-4 18-5-7-9-4 18-7ZM12 14l9-11"/>',
  search: '<circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 5 5"/>',
  screen: '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v4m-5 0h10"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3m-4 0h8"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
};
const icon = name => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const empty = (symbol, title, detail = '') => `<div class="empty">${icon(symbol)}<strong>${escape(title)}</strong>${detail ? `<span>${escape(detail)}</span>` : ''}</div>`;
const text = (selector, value) => { const el = $(selector); if (el && el.textContent !== value) el.textContent = value; };
const replace = (selector, markup) => {
  const el = $(selector);
  if (!el || el.dataset.markup === markup) return;
  el.innerHTML = markup;
  el.dataset.markup = markup;
};

const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
const ease = 'cubic-bezier(.22, 1, .36, 1)';
const params = new URLSearchParams(location.search);
const lite = !params.has('3d') && (params.has('lite') || (location.hostname === '127.0.0.1' && location.port === '18080'));
stage.classList.toggle('lite', lite);
mountSky(stage, reduceMotion);

const runtimeBus = createRuntimeBus();
const hud = createHudManager({
  gestureHud: $('#gesture-hud'),
  volumeHud: $('#volume-hud'),
  volumeFill: $('#volume-hud-fill'),
  volumeVal: $('#volume-hud-val'),
  announcement: $('#announcement'),
});

// Single shared navigation dock owned directly by #stage so active tab and visible room can never diverge.
const sharedDock = document.createElement('nav');
sharedDock.className = 'dock';
sharedDock.setAttribute('aria-label', '场景导航');
sharedDock.dataset.noSwipe = '1';
sharedDock.innerHTML = rooms
  .map(item => `<button type="button" class="nav-button" data-nav="${item.id}">${icon(item.icon)}<span>${item.label}</span></button>`)
  .join('');

function makeWorld(room) {
  const world = document.createElement('section');
  world.className = 'world';
  world.dataset.room = room.id;
  world.innerHTML = `
    <header class="world-header">
      <div class="wordmark"><span class="brand-icon">${icon('orbit')}</span><div class="brand-text"><span class="brand-name">AURA X5</span><span class="brand-detail">桌面搭档</span></div></div>
      <div class="head-right"><button type="button" class="status" data-action="open-pairing-help" data-tone="offline" title="查看设备连接与配对指引"><i></i><span>连接中</span></button>${room.id === 'now' ? '<button type="button" class="gaze paint-toggle" data-action="palette" aria-expanded="false" aria-controls="paint-box">装扮</button><button type="button" class="gaze gaze-toggle" data-action="gaze" aria-label="观星模式" aria-pressed="false">' + icon('spark') + '观星</button>' : '<div class="clock"><time class="clock-time">--:--</time><span class="clock-date"></span></div>'}</div>
    </header>`;
  world.append($(`#room-${room.id}`).content.cloneNode(true));
  for (const el of $$('[data-icon], [data-heading]', world)) {
    el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon || el.dataset.heading));
  }
  mountCompanions(world, room.id, reduceMotion, room.id === 'now' ? sharedDock : null);
  world.hidden = true;
  world.inert = true;
  world.setAttribute('aria-hidden', 'true');
  stage.append(world);
  room.world = world;
}

for (const room of rooms) makeWorld(room);
stage.append(sharedDock);

const projection = mountProjection({ $, replace, icon, dockEl: sharedDock });
const playground = mountPlayground({
  $,
  replace,
  runtimeBus,
  onNotify: (msg, tone) => hud.showToast(msg, { tone }),
});
if (!demo) playground.bind();
if (demo) {
  const faceEntry = $('#face-follow-entry');
  if (faceEntry) faceEntry.hidden = true;
}

const initialRoomId = params.get('room');
let active = rooms.find(r => r.id === initialRoomId) || rooms[0];
const pilot = launch(stage, reduceMotion, lite);
stage.dataset.room = active.id;

let busy = false;
let activeRollback = null;
let gesture = null;
let ignoreClickUntil = 0;
let submittedApprovalId = null;
let roomBeforeProposal = null;
let socket;
let reconnectTimer = null;
let snapshot = {};
let privacy = false;
let pcOnline = false;
let lastSkitNonce = null;
let latestProactiveNotice = null;
let latestPairingCode = null;
let calendarTimer = null;

function syncDockSelection(roomId) {
  for (const btn of $$('.nav-button', sharedDock)) {
    const isCurrent = btn.dataset.nav === roomId;
    if (isCurrent) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  }
  const shelf = $('.shelf', sharedDock);
  if (shelf) shelf.hidden = roomId !== 'now';
}

function react(pose, line, duration = 2400, tone = 'info') {
  if (busy) return;
  const cleanLine = String(line ?? '').replace(/\*\*([^*]+)\*\*/g, '$1').replace(/^#{1,6}\s+/gm, '').trim();
  if (!cleanLine) return;
  if (active.id === 'now') pilot.react(pose, cleanLine, duration);
  else hud.showToast(cleanLine, { tone, duration });
}

function paint(id, animate = true) {
  if (!['0', '1', '2'].includes(id)) id = '0';
  for (const b of $$('[data-paint]')) b.setAttribute('aria-pressed', String(b.dataset.paint === id));
  pilot.paint(Number(id), animate);
  if (animate) {
    try { localStorage.setItem('aura-paint', id); } catch { /* kiosk */ }
  }
}

const offset = x => `translate3d(${x}px, 0, 0)`;
const transition = (el, frames, duration, easing = ease) => el.animate(frames, { duration, easing, fill: 'both' });
const wait = animations => Promise.allSettled(animations.map(animation => animation.finished));
const clean = animations => animations.forEach(animation => animation.cancel());

function expose(room, interactive) {
  room.world.hidden = false;
  room.world.inert = !interactive;
  room.world.setAttribute('aria-hidden', String(!interactive));
}

function palette(open) {
  const box = $('#paint-box');
  const toggle = $('.paint-toggle');
  if (box) box.hidden = !open;
  if (toggle) toggle.setAttribute('aria-expanded', String(open));
}

function openPairingHelp(code = null) {
  const modal = $('#pairing-modal');
  if (!modal) return;
  const codeBox = $('#pairing-code-box');
  const digitsEl = $('#pairing-code-digits');
  const summaryEl = $('#pairing-status-summary');
  const activeCode = code || latestPairingCode;
  if (codeBox && digitsEl) {
    codeBox.hidden = !activeCode;
    if (activeCode) digitsEl.textContent = activeCode;
  }
  if (summaryEl) {
    const rt = runtimeBus.getState();
    summaryEl.textContent =
      rt.mode === 'paired_online'
        ? '当前状态：已连接电脑，日历与主动提醒同步正常。'
        : rt.mode === 'board_only'
          ? '当前状态：设备主控服务在线，等待与电脑端完成配对连接。'
          : '当前状态：尚未连接到本地设备主控服务（端口 8765 / 18080）。';
  }
  modal.hidden = false;
}

function closePairingHelp() {
  const modal = $('#pairing-modal');
  if (modal) modal.hidden = true;
}

function renderProactiveCard() {
  const card = $('#proactive-card');
  if (!card) return;
  const show = Boolean(latestProactiveNotice && !privacy);
  card.hidden = !show;
  if (show) {
    text('#proactive-card-title', latestProactiveNotice.title || '主动提醒');
    text('#proactive-card-body', latestProactiveNotice.body || '');
  }
}

function cancelRollback() {
  if (activeRollback) {
    const { animations, drag } = activeRollback;
    activeRollback = null;
    clean(animations);
    active.world.style.transform = '';
    if (drag) clearPreview(drag);
  }
  busy = false;
}

function isProposalWaiting() {
  return Boolean(snapshot.approval_id && !snapshot.kill_latched && !privacy);
}

const DEFAULT_DECISION_BUTTONS = [
  { decision: 'approve', label: '批准', primary: true },
  { decision: 'snooze', label: '延后', primary: false },
  { decision: 'reject', label: '忽略', primary: false },
];
const INTENT_TO_DECISION = {
  accept: 'approve',
  snooze: 'snooze',
  dismiss: 'reject',
};

function renderDecisionButtons(data, previous, waiting) {
  const buttons = $$('[data-decision]');
  const customButtons = Array.isArray(data.card_buttons)
    ? data.card_buttons.filter(item => item && typeof item === 'object' && item.label)
    : [];
  const useCustom = waiting && customButtons.length > 0;
  const offerChanged = previous.approval_id !== data.approval_id;

  buttons.forEach((button, idx) => {
    const firstOffer = button.hidden && waiting;
    if (!waiting) {
      button.hidden = true;
      button.disabled = true;
      delete button.dataset.buttonId;
      return;
    }
    if (useCustom) {
      const spec = customButtons[idx];
      if (!spec) {
        button.hidden = true;
        button.disabled = true;
        delete button.dataset.buttonId;
        return;
      }
      const mappedDecision = INTENT_TO_DECISION[spec.intent] || DEFAULT_DECISION_BUTTONS[idx]?.decision || 'reject';
      const isPrimary = spec.intent === 'accept';
      button.dataset.decision = mappedDecision;
      if (spec.id) button.dataset.buttonId = String(spec.id);
      else delete button.dataset.buttonId;
      button.classList.toggle('primary', isPrimary);
      button.innerHTML = `${isPrimary ? icon('check') : ''}${escape(String(spec.label))}`;
      button.hidden = false;
    } else {
      const fallback = DEFAULT_DECISION_BUTTONS[idx] || DEFAULT_DECISION_BUTTONS[0];
      button.dataset.decision = fallback.decision;
      delete button.dataset.buttonId;
      button.classList.toggle('primary', fallback.primary);
      button.innerHTML = `${fallback.primary ? icon('check') : ''}${escape(fallback.label)}`;
      button.hidden = false;
    }
    if (firstOffer || offerChanged) {
      button.disabled = submittedApprovalId === data.approval_id;
    }
  });
}

function submitDecision(decision, buttonId = null) {
  if (!['approve', 'snooze', 'reject'].includes(decision)) return false;
  const aid = snapshot.approval_id;
  if (!aid || submittedApprovalId === aid || !isProposalWaiting()) return false;
  const payload = { type: 'ui_decision', decision, approval_id: aid };
  if (buttonId) payload.button_id = String(buttonId);
  if (send(payload)) {
    submittedApprovalId = aid;
    for (const control of $$('[data-decision]')) control.disabled = true;
    return true;
  }
  notifyOffline('审批操作');
  return false;
}

function switchRoom(next, drag = 0) {
  cancelRollback();
  if (!next || next === active || busy) return;
  if (gesture) {
    if (gesture.frame) cancelAnimationFrame(gesture.frame);
    if (gesture.cardEl) gesture.cardEl.style.transform = '';
    clearPreview(gesture);
    gesture = null;
  }
  const old = active;
  hud.clearAll();
  const keyboard = document.activeElement?.matches('.nav-button:focus-visible');
  setGazing(false);
  palette(false);
  pilot.skip();
  pilot.room(next.id);

  old.world.hidden = true;
  old.world.inert = true;
  old.world.setAttribute('aria-hidden', 'true');
  old.world.style.transform = next.world.style.transform = '';

  active = next;
  expose(active, true);
  syncDockSelection(active.id);

  if (old.id === 'memory' || active.id === 'memory') {
    projection.open(active.id === 'memory', snapshot);
    if (old.id === 'memory') stage.dispatchEvent(new Event('sky-resume'));
  }
  renderRoom(snapshot);

  if (!reduceMotion.matches) {
    const panel = $('.panel:not([hidden])', next.world);
    const direction = Math.sign(rooms.indexOf(next) - rooms.indexOf(old));
    if (panel && next.id !== 'memory') {
      panel.getAnimations().forEach(a => a.cancel());
      panel.animate(
        [{ transform: offset(direction * (drag ? 32 : 15)), opacity: 0.7 }, { transform: 'none', opacity: 1 }],
        { duration: lite ? 145 : 210, easing: ease },
      );
    }
  }
  if (keyboard) $('[aria-current="page"]', sharedDock)?.focus({ preventScroll: true });
}

function sibling(direction) { return rooms[rooms.indexOf(active) + direction]; }

function isInteractiveControl(target) {
  return Boolean(target?.closest('.dock, button, input, select, textarea, a, [data-no-swipe]'));
}

stage.addEventListener('pointerdown', event => {
  if (stage.classList.contains('arriving')) {
    pilot.skip();
    // Never swallow clicks on real buttons/controls during arrival animation.
    if (isInteractiveControl(event.target)) {
      cancelRollback();
      ignoreClickUntil = 0;
      return;
    }
    ignoreClickUntil = performance.now() + 260;
    return;
  }
  if (!event.isPrimary || event.button !== 0) return;
  cancelRollback();
  if (isInteractiveControl(event.target)) {
    ignoreClickUntil = 0;
    return;
  }

  ignoreClickUntil = 0;

  const scroller = event.target.closest('[data-scroll]');
  const cardEl = active.id === 'now' && isProposalWaiting() ? event.target.closest('.focus-card') : null;
  gesture = {
    pointer: event.pointerId,
    x: event.clientX,
    y: event.clientY,
    started: performance.now(),
    month: Boolean(event.target.closest('[data-month-gesture]')),
    proposalCard: Boolean(cardEl),
    cardEl,
    scroller,
    scrollTop: scroller?.scrollTop,
    mouse: event.pointerType === 'mouse',
    dx: 0,
    dy: 0,
    visual: 0,
    next: null,
    nextDir: 0,
    axis: null,
    frame: 0,
  };
});

function clearPreview(drag) {
  if (drag.next) {
    drag.next.world.hidden = true;
    drag.next.world.inert = true;
    drag.next.world.setAttribute('aria-hidden', 'true');
    drag.next.world.style.transform = '';
  }
}

function previewSwipe(drag) {
  drag.frame = 0;
  if (drag.proposalCard && drag.cardEl) {
    const clamped = Math.sign(drag.dx) * Math.min(72, Math.abs(drag.dx) * 0.6);
    drag.cardEl.style.transform = clamped ? offset(clamped) : '';
    return;
  }
  if (!drag.dx) {
    clearPreview(drag);
    drag.next = null;
    drag.nextDir = 0;
    drag.visual = 0;
    active.world.style.transform = '';
    return;
  }
  const dir = -Math.sign(drag.dx);
  const next = sibling(dir);
  if (next !== drag.next) {
    clearPreview(drag);
    drag.next = next;
    drag.nextDir = next ? dir : 0;
    if (next) expose(next, false);
  }
  const w = stage.clientWidth;
  drag.visual = Math.sign(drag.dx) * Math.min(next ? w * 0.72 : 30, Math.abs(drag.dx) * (next ? 1 : 0.18));
  active.world.style.transform = offset(drag.visual);
  if (next) next.world.style.transform = offset(dir * w + drag.visual);
}

stage.addEventListener('pointermove', event => {
  const drag = gesture;
  if (!drag || drag.pointer !== event.pointerId) return;
  drag.dx = event.clientX - drag.x;
  drag.dy = event.clientY - drag.y;
  if (!drag.axis && Math.max(Math.abs(drag.dx), Math.abs(drag.dy)) >= 14) {
    drag.axis = Math.abs(drag.dx) > Math.abs(drag.dy) * 1.25 ? 'x' : 'y';
    if (drag.axis === 'x' || (drag.mouse && drag.scroller)) {
      try { stage.setPointerCapture(drag.pointer); } catch { /* synthetic pointer */ }
    }
  }
  if (drag.axis === 'y' && drag.mouse && drag.scroller) drag.scroller.scrollTop = drag.scrollTop - drag.dy;
  if (drag.axis !== 'x' || drag.month || reduceMotion.matches || drag.frame) return;
  if (!drag.proposalCard && lite) return;
  drag.frame = requestAnimationFrame(() => previewSwipe(drag));
});

async function endGesture(event) {
  const drag = gesture;
  if (!drag || event.pointerId !== drag.pointer) return;
  gesture = null;
  if (drag.frame) cancelAnimationFrame(drag.frame);
  try {
    if (stage.hasPointerCapture?.(drag.pointer)) stage.releasePointerCapture(drag.pointer);
  } catch { /* ignore */ }
  if (drag.cardEl) drag.cardEl.style.transform = '';
  if (!drag.axis) return;
  if (drag.proposalCard) {
    const canceled = event.type !== 'pointerup';
    const adx = Math.abs(drag.dx);
    const ady = Math.abs(drag.dy);
    if (!canceled && drag.axis === 'x' && adx >= 84 && adx > ady * 1.5) {
      submitDecision(drag.dx > 0 ? 'approve' : 'reject');
    }
    return;
  }
  if (drag.axis === 'x' || (drag.mouse && drag.scroller)) ignoreClickUntil = performance.now() + 220;
  if (drag.axis !== 'x') return;
  const canceled = event.type !== 'pointerup';
  const distance = Math.abs(drag.dx);
  const deliberate = !canceled && (distance >= 68 || (distance >= 30 && distance / Math.max(1, performance.now() - drag.started) > 0.48));
  if (drag.month) {
    if (deliberate) calendar.step(-Math.sign(drag.dx));
    return;
  }
  if (!lite && !reduceMotion.matches) previewSwipe(drag);
  const next = sibling(-Math.sign(drag.dx));
  if (deliberate && next && next !== active) {
    switchRoom(next, -drag.visual);
    return;
  }
  if (!drag.visual || reduceMotion.matches) {
    active.world.style.transform = '';
    clearPreview(drag);
    return;
  }
  busy = true;
  const rollback = [transition(active.world, [offset(drag.visual), offset(0)], 260)];
  if (drag.next) {
    const offscreen = (drag.nextDir || -Math.sign(drag.dx) || 1) * stage.clientWidth;
    rollback.push(transition(drag.next.world, [offset(offscreen + drag.visual), offset(offscreen)], 260));
  }
  activeRollback = { animations: rollback, drag };
  try {
    await wait(rollback);
    if (activeRollback?.animations === rollback) {
      active.world.style.transform = '';
      clearPreview(drag);
      clean(rollback);
    }
  } finally {
    if (activeRollback?.animations === rollback) {
      activeRollback = null;
      busy = false;
    }
  }
}

window.addEventListener('pointerup', endGesture);
window.addEventListener('pointercancel', endGesture);
stage.addEventListener('lostpointercapture', event => {
  if (event.target === stage) void endGesture(event);
});

const calendar = mountCalendar({ $, empty, escape, delivered: deliverSchedule });

function showNextSchedule(now = new Date()) {
  const upcoming = privacy ? '' : calendar.next(now);
  const el = $('#next-calendar');
  if (el && el.hidden !== !upcoming) el.hidden = !upcoming;
  text('#next-calendar', upcoming);
}

async function deliverSchedule(event) {
  if (privacy) return;
  const message = `新安排已同步：${event.start_time || ''} ${event.title || ''}`.trim();
  if (busy || gesture || document.hidden) return;
  react('read', message);
  const date = document.querySelector(`.world[data-room="calendar"] [data-date="${CSS.escape(event.date)}"]`);
  if (active.id === 'calendar') {
    date?.animate([{ boxShadow: 'inset 0 0 0 2px var(--accent)' }, { boxShadow: 'inset 0 0 0 0 transparent' }], { duration: 750 });
  }
}

async function refreshCalendar(manual = false) {
  clearTimeout(calendarTimer);
  if (!manual && active.id !== 'calendar' && active.id !== 'now') {
    calendarTimer = setTimeout(() => void refreshCalendar(false), 12000);
    return false;
  }
  try {
    const response = await fetch('/api/timeline', { cache: 'no-store', signal: AbortSignal.timeout(3000) });
    if (!response.ok) throw new Error('Calendar unavailable');
    const data = await response.json();
    if (!Array.isArray(data.events)) throw new Error('Invalid calendar response');
    calendar.sync(data);
    showNextSchedule();
    if (manual) hud.showToast('桌面日历已同步', { tone: 'info' });
    return true;
  } catch {
    calendar.disconnected();
    if (manual) hud.showToast('暂未连接到设备日历服务，请检查连接指引', { tone: 'warn' });
    return false;
  } finally {
    calendarTimer = setTimeout(() => void refreshCalendar(false), active.id === 'calendar' ? 5000 : 12000);
  }
}

function send(payload) {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(payload));
  return true;
}

function notifyOffline(actionName = '此操作') {
  const msg = `设备服务未连接，无法执行${actionName}`;
  if (active.id === 'now') pilot.react('think', msg, 2400);
  else hud.showToast(msg, { tone: 'warn' });
}

function command(name, extra = {}, label = '设备控制') {
  if (demo && name === 'toggle_privacy') {
    renderState({ ...snapshot, privacy_shield: !privacy });
    updateConnection('offline', '演示模式');
    return true;
  }
  if (send({ type: 'ui_command', command: name, ...extra })) return true;
  notifyOffline(label);
  return false;
}

const validCommands = new Set([
  'capture_now',
  'turntable_left',
  'turntable_center',
  'turntable_right',
  'turntable_nod',
  'turntable_privacy',
]);

function setGazing(enabled) {
  stage.classList.toggle('gazing', enabled);
  $('.gaze-toggle')?.setAttribute('aria-pressed', String(enabled));
  const home = rooms[0].world;
  for (const el of $$('.panel', home)) el.inert = enabled;
  sharedDock.inert = enabled;
}

let volumeDragTimer;
function volumePct(value) {
  return Math.max(0, Math.min(100, Math.round(((Number(value) - 135) / (191 - 135)) * 100)));
}

const actionHandlers = {
  'replay': () => { palette(false); pilot.replay(); },
  'palette': () => palette($('#paint-box')?.hidden),
  'controls': () => projection.toggle(),
  'fit': () => projection.fit(),
  'journal': () => { projection.journal(snapshot); renderRoom(snapshot); },
  'gaze': () => setGazing(!stage.classList.contains('gazing')),
  'open-calendar': () => switchRoom(rooms[1]),
  'open-pairing-help': () => openPairingHelp(),
  'close-pairing-help': () => closePairingHelp(),
  'dismiss-proactive': () => {
    latestProactiveNotice = null;
    renderProactiveCard();
  },
  'retry-connect': () => {
    closePairingHelp();
    hud.showToast('正在重新连接设备服务…', { tone: 'info' });
    connect(true);
    void refreshCalendar(false);
    void playground.refresh();
  },
  'sync-calendar': () => { void refreshCalendar(true); },
  'today': () => calendar.today(),
  'prev-month': () => calendar.step(-1),
  'next-month': () => calendar.step(1),
  'pet': () => {
    const sleeping = privacy || snapshot?.character?.state === 'SLEEPING';
    send({ type: 'ui_touch_event', action: sleeping ? 'wake' : 'pet' });
    react('happy', sleeping ? '醒来啦，我一直在你桌边。' : '我在，今天也一起加油！');
  },
  'voice-talk': () => {
    const vstate = snapshot?.voice?.state || '';
    if (vstate === 'SPEAKING') {
      if (send({ type: 'voice_control', action: 'stop', source: 'touch' })) {
        react('idle', '好，先停下来啦。');
      } else {
        notifyOffline('停止播报');
      }
      return;
    }
    if (send({ type: 'voice_control', action: 'wake', source: 'touch' })) {
      react('happy', '请讲，我在听～');
    } else {
      react('think', '语音服务未连接，请先确认设备在线。', 2600, 'warn');
    }
  },
  'voice-mute': () => {
    const muted = Boolean(snapshot?.voice?.muted);
    if (send({ type: 'voice_control', action: 'mute', muted: !muted })) {
      hud.showToast(!muted ? '已请求静音麦克风' : '已请求恢复麦克风监听', { tone: 'info' });
    } else {
      notifyOffline('静音切换');
    }
  },
  'voice-test': () => {
    if (send({ type: 'voice_control', action: 'say', text: '你好呀，我是你的桌面伙伴小星，现在声音和状态一切正常！', emotion: 'HAPPY', source: 'touch_test' })) {
      hud.showToast('正在播放语音试音…', { tone: 'info' });
    } else {
      notifyOffline('语音试音');
    }
  },
  'privacy': () => {
    const isSleep = privacy || snapshot?.character?.state === 'SLEEPING';
    if (demo) {
      command('toggle_privacy', {}, '休眠切换');
      return;
    }
    if (!send({ type: 'character_state', state: isSleep ? 'IDLE' : 'SLEEPING', line: isSleep ? '我回来啦！' : '我先眯一会儿。' })) {
      notifyOffline('休眠切换');
      return;
    }
    if (command('toggle_privacy', {}, '休眠切换')) {
      react(isSleep ? 'happy' : 'sleep', isSleep ? '恢复陪伴模式。' : '进入休眠与隐私保护。');
    }
  },
};

function handleActionClick(event) {
  const modal = $('#pairing-modal');
  if (modal && !modal.hidden && !event.target.closest('.pairing-modal-card')) {
    closePairingHelp();
    return;
  }
  const btn = event.target.closest('button');
  if (btn) cancelRollback();
  if (busy || (!btn && event.detail && performance.now() < ignoreClickUntil)) {
    event.preventDefault();
    return;
  }
  if (stage.classList.contains('arriving')) {
    pilot.skip();
  }
  if (stage.classList.contains('gazing') && !event.target.closest('.gaze-toggle')) {
    setGazing(false);
    return;
  }
  if (!event.target.closest('.paint-toggle,.cast')) palette(false);
  if (!btn || btn.disabled) return;

  const { action, nav, date, command: cmd, decision, paint: color, profile, charDemo } = btn.dataset;
  if (btn.dataset.filter) {
    taskFilter = btn.dataset.filter;
    for (const control of $$('[data-filter]')) control.setAttribute('aria-pressed', String(control === btn));
    renderRoom(snapshot);
    const tl = $('#task-list');
    if (tl) tl.scrollTop = 0;
  }
  if (nav) {
    switchRoom(rooms.find(room => room.id === nav));
    return;
  }
  if (date) calendar.select(date);
  if (color !== undefined) paint(color);
  if (profile) {
    if (send({ type: 'voice_control', action: 'profile', profile })) {
      hud.showToast(`已请求切换声线：${btn.textContent}`, { tone: 'info' });
    } else {
      notifyOffline('切换声线');
    }
  }
  if (charDemo) {
    if (send({ type: 'character_state', state: charDemo, hold_s: charDemo === 'SLEEPING' || charDemo === 'IDLE' ? null : 4.5 })) {
      hud.showToast(`已切换表情：${btn.textContent}`, { tone: 'info' });
    } else {
      notifyOffline('切换表情');
    }
  }
  if (action) actionHandlers[action]?.();
  if (validCommands.has(cmd)) {
    if (cmd === 'capture_now' && privacy) react('sleep', '请先退出休眠保护。');
    else if (command(cmd, {}, '云台控制') && cmd === 'capture_now') react('work', '已请求提取屏幕日程。');
  }
  if (decision && !btn.hidden && !btn.disabled) {
    submitDecision(decision, btn.dataset.buttonId || null);
  }
}

document.addEventListener('click', handleActionClick);

stage.addEventListener('input', event => {
  if (event.target?.id === 'volume-slider') {
    const val = Number(event.target.value);
    const pct = volumePct(val);
    text('#volume-value', `${pct}%`);
    hud.showVolume(pct);
    clearTimeout(volumeDragTimer);
    volumeDragTimer = setTimeout(() => {
      if (!send({ type: 'voice_control', action: 'volume', value: val, persist: true })) {
        hud.showToast('设备未连接，音量调整尚未同步', { tone: 'warn' });
      }
    }, 150);
  }
});

document.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    closePairingHelp();
    setGazing(false);
    palette(false);
    pilot.skip();
    if (active.id === 'memory') projection.open(true, snapshot);
  }
  if (event.target.closest('[data-date]')) calendar.key(event);
  if (!event.target.closest('[data-month-gesture]') && (event.key === 'PageUp' || event.key === 'PageDown')) {
    event.preventDefault();
    switchRoom(sibling(event.key === 'PageDown' ? 1 : -1));
  }
});

let taskFilter = 'all';
let connection = '';
function updateConnection(tone, label) {
  if (connection === tone + label) return;
  connection = tone + label;
  for (const status of $$('.status')) {
    status.dataset.tone = tone;
    if (status.lastElementChild.textContent !== label) status.lastElementChild.textContent = label;
  }
}

function renderState(data) {
  const previous = snapshot;
  snapshot = data;
  pcOnline = Boolean(data.connected_pc);
  runtimeBus.setPcOnline(pcOnline);

  const previousPrivacy = privacy;
  privacy = Boolean(data.privacy_shield);
  if (privacy !== previousPrivacy) {
    pilot.privacy(privacy);
    calendar.privacy(privacy);
    text('#privacy-label', privacy ? '恢复陪伴' : '休眠');
    showNextSchedule();
  }

  const wsOpen = socket?.readyState === WebSocket.OPEN;
  if (data.kill_latched) updateConnection('stop', '急停保护');
  else if (privacy) updateConnection('privacy', '隐私休眠');
  else if (wsOpen) updateConnection('online', pcOnline ? '电脑已连接' : '设备在线');
  else if (!demo) updateConnection('offline', '设备未连接');

  // Detect 6-digit pairing code broadcast in status_banner
  const banner = String(data.status_banner || '');
  const codeMatch = banner.match(/安全配对码[：:]\s*(\d{3}\s?\d{3})/);
  if (codeMatch && codeMatch[1] !== latestPairingCode) {
    latestPairingCode = codeMatch[1];
    openPairingHelp(latestPairingCode);
  } else if (banner.includes('安全配对已完成')) {
    latestPairingCode = null;
    closePairingHelp();
    hud.showToast('桌面端安全配对已完成', { tone: 'info' });
  }

  const waiting = Boolean(data.approval_id && !data.kill_latched && !privacy);
  if (data.approval_id !== submittedApprovalId) submittedApprovalId = null;
  renderDecisionButtons(data, previous, waiting);
  const guideBtn = $('#btn-connect-guide');
  if (guideBtn) guideBtn.hidden = Boolean(waiting);
  if (waiting || data.kill_latched) {
    palette(false);
    if (stage.classList.contains('arriving')) pilot.skip();
    if (stage.classList.contains('gazing')) setGazing(false);
  }
  const paintToggle = $('.paint-toggle');
  const gazeToggle = $('.gaze-toggle');
  if (paintToggle) paintToggle.disabled = Boolean(waiting || data.kill_latched);
  if (gazeToggle) gazeToggle.disabled = Boolean(waiting || data.kill_latched);
  const prevShowProposal = Boolean(previous.action_type && previous.action_type !== 'standby' && !previousPrivacy);
  const newProposalOffer = waiting && previous.approval_id !== data.approval_id;
  if ((data.kill_latched && !previous.kill_latched) || newProposalOffer) {
    if (newProposalOffer && active && active !== rooms[0]) roomBeforeProposal = active;
    switchRoom(rooms[0]);
  }

  const showProposal = Boolean(data.action_type && data.action_type !== 'standby' && !privacy);
  if (prevShowProposal && !showProposal && roomBeforeProposal && active === rooms[0]) {
    const restoreRoom = roomBeforeProposal;
    roomBeforeProposal = null;
    switchRoom(restoreRoom);
  } else if (!showProposal && !waiting && active !== rooms[0]) {
    roomBeforeProposal = null;
  }
  stage.classList.toggle('proposal', showProposal);
  text('#window-name', privacy ? '预览已隐藏' : data.window_title || (pcOnline ? '我的桌面' : '等待连接电脑'));
  text(
    '#proposal-title',
    privacy
      ? '我先休息一会儿'
      : showProposal && data.proposal_title
        ? data.proposal_title
        : Number(stage.dataset.hour) >= 18
          ? '晚上好，搭档。'
          : '今天也一起工作吧',
  );
  text(
    '#proposal-summary',
    privacy
      ? '桌面预览已隐藏，需要时点下方恢复。'
      : showProposal && data.proposal_summary
        ? data.proposal_summary
        : wsOpen
          ? '轻触搭档打个招呼，或点下方开口说话。'
          : '当前未连上设备服务，点「连接指引」查看如何与电脑配对。',
  );

  const ch = data.character || {};
  const v = data.voice || ch.voice || {};
  const g = data.gesture || ch.gesture || {};
  const cState = privacy ? 'SLEEPING' : (ch.state || 'IDLE');
  const cLabel = privacy ? '隐私休眠' : (ch.label || formatCharStateLabel(cState));
  const pill = $('#char-state-pill');
  if (pill) {
    pill.dataset.state = cState;
    text('#char-state-label', cLabel);
  }
  pilot.setLiveState(cState, v.energy || 0);
  if (g.gaze) pilot.setGaze(g.gaze.x, g.gaze.y, Boolean(g.gaze.active));

  const talkBtn = $('#btn-voice-talk');
  if (talkBtn) {
    const labelNode = $('.btn-text', talkBtn);
    const isListening = v.state === 'LISTENING' && cState === 'LISTENING';
    const isSpeaking = v.state === 'SPEAKING';
    talkBtn.classList.toggle('is-listening', isListening);
    talkBtn.classList.toggle('is-speaking', isSpeaking);
    if (labelNode) {
      labelNode.textContent = isSpeaking ? '停止播报' : isListening ? '正在倾听…' : '开口说话';
    }
  }

  const dlg = $('#voice-dialog');
  const uLine = (v.last_user_text || '').trim();
  const aLine = (v.last_assistant_text || '').trim();
  if (dlg) {
    const hasDialog = Boolean((uLine || aLine) && !privacy);
    dlg.hidden = !hasDialog;
    if (hasDialog) {
      const uEl = $('#dialog-user');
      const aEl = $('#dialog-reply');
      uEl.hidden = !uLine;
      aEl.hidden = !aLine;
      if (uLine) uEl.textContent = `你：${uLine}`;
      if (aLine) aEl.textContent = `小星：${aLine}`;
    }
  }

  renderProactiveCard();
  renderRoom(data);

  if (typeof data.skit_nonce === 'number' && data.skit_nonce !== lastSkitNonce) {
    if (lastSkitNonce !== null && data.active_skit === 'task_done') react('happy', '后台有一项任务完成了。');
    lastSkitNonce = data.skit_nonce;
  }
}

const taskLabels = {
  done: '已完成',
  completed: '已完成',
  running: '进行中',
  queued: '排队中',
  failed: '异常',
  error: '异常',
  canceled: '已取消',
  cancelled: '已取消',
};

function renderRoom(data) {
  const wsOpen = socket?.readyState === WebSocket.OPEN;
  if (active.id === 'inbox') {
    const tasks = !privacy && Array.isArray(data.taskboard) ? data.taskboard : [];
    const list = tasks.filter(task => {
      const status = String(task.status).toLowerCase();
      const group = ['done', 'completed'].includes(status)
        ? 'done'
        : ['failed', 'error', 'cancelled', 'canceled'].includes(status)
          ? 'failed'
          : 'active';
      return taskFilter === 'all' || taskFilter === group;
    });
    text('#task-count', privacy ? '' : `${list.length} 项任务`);
    const emptyMarkup = privacy
      ? empty('inbox', '隐私休眠已开启', '回到「此刻」唤醒后即可查看任务')
      : !wsOpen && !demo
        ? `<div class="empty">${empty('inbox', '尚未连接到设备服务', '连接电脑并配对后，来自电脑和语音助手的任务会同步到这里').replace(/^<div class="empty">|<\/div>$/g, '')}<button type="button" class="button compact" data-action="open-pairing-help">查看连接指引</button></div>`
        : empty('inbox', taskFilter === 'all' ? '收件箱是空的' : '暂无此类任务');
    replace(
      '#task-list',
      list.length
        ? list
            .map(
              task =>
                `<article class="list-item"><span class="label">${taskLabels[String(task.status).toLowerCase()] || '待处理'}</span><strong>${escape(task.title || task.id || '后台任务')}</strong></article>`,
            )
            .join('')
        : emptyMarkup,
    );
  } else if (active.id === 'memory') {
    projection.update(data);
    if ($('#journal')?.hidden) return;
    const memories = !privacy && Array.isArray(data.memory_journal) ? data.memory_journal : [];
    text('#memory-count', `${memories.length} 条记录`);
    replace(
      '#memory-list',
      memories.length
        ? memories
            .map(
              item =>
                `<article class="list-item"><span class="label">${escape(item.time)}</span><div><strong>${escape(item.text)}</strong><div class="label">${escape(item.agent || '记忆')}</div></div></article>`,
            )
            .join('')
        : empty('book', '暂无记忆记录', wsOpen || demo ? '对话或日程沉淀后的记忆会显示在这里' : '连接设备后自动同步近期记忆'),
    );
  } else if (active.id === 'hw') {
    const telemetry = data.edge_ai || {};
    const ch = data.character || {};
    const v = data.voice || ch.voice || {};
    const g = data.gesture || ch.gesture || {};
    const currentState = ch.state || 'IDLE';
    text('#metric-bpu', wsOpen ? `语音：${v.online ? '在线' : '待机'} · 手势：${g.online ? '在线' : '待机'}` : '等待设备连接');
    text('#metric-llm', wsOpen ? (telemetry.local_llm_ready ? '本地模型在线' : '本地模型待机') : '服务离线');
    text('#metric-pose', `${ch.label || formatCharStateLabel(currentState)}${g.last_label ? ' · ' + g.last_label : ''}`);
    const temp = typeof data.soc_temp_c === 'number' ? `${data.soc_temp_c.toFixed(1)} °C` : '--';
    text('#metric-temp', wsOpen ? `${temp} · ${data.turntable_angle ?? '--'}°` : '--');
    text('#hw-state-badge', wsOpen ? formatCharStateLabel(currentState) : '未连接');

    const slider = $('#volume-slider');
    if (slider && typeof v.volume === 'number' && document.activeElement !== slider) {
      slider.value = String(v.volume);
      text('#volume-value', `${volumePct(v.volume)}%`);
    }
    const muteBtn = $('#btn-voice-mute');
    if (muteBtn) {
      muteBtn.setAttribute('aria-pressed', String(Boolean(v.muted)));
      muteBtn.textContent = v.muted ? '已静音' : '静音';
    }
    for (const btn of $$('[data-profile]')) {
      btn.setAttribute('aria-pressed', String(wsOpen && btn.dataset.profile === v.profile));
    }
    for (const btn of $$('[data-char-demo]')) {
      btn.setAttribute('aria-pressed', String(wsOpen && btn.dataset.charDemo === currentState));
    }
  }
}

function connect(force = false) {
  clearTimeout(reconnectTimer);
  if (force && socket) {
    try { socket.close(); } catch { /* ignore */ }
  }
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  socket = new WebSocket(`${scheme}://${location.hostname || '127.0.0.1'}:8765`);
  socket.addEventListener('open', () => {
    runtimeBus.setWsConnected(true);
    updateConnection('online', pcOnline ? '电脑已连接' : '设备在线');
    renderRoom(snapshot);
  });
  socket.addEventListener('message', event => {
    let data;
    try { data = JSON.parse(event.data); } catch { return; }
    if (data?.type === 'ui_state') {
      renderState(data);
    } else if (data?.type === 'decision') {
      if (data.decision === 'reject') react('think', '已忽略这项建议。');
      else if (data.decision === 'snooze') react('idle', '好的，已延后，稍后再看。');
      else if (data.decision === 'approve') react('happy', '已采纳，正在处理。');
    } else if (data?.type === 'ui_navigate') {
      if (data.room) {
        const target = rooms.find(r => r.id === data.room);
        if (target) switchRoom(target);
      } else if (typeof data.delta === 'number') {
        const idx = (rooms.indexOf(active) + data.delta + rooms.length) % rooms.length;
        switchRoom(rooms[idx]);
      }
    } else if (data?.type === 'voice_energy') {
      pilot.setEnergy(data.energy || 0);
    } else if (data?.type === 'gaze_target') {
      pilot.setGaze(data.x, data.y, true);
    } else if (data?.type === 'gesture_hud') {
      hud.showToast(data.label, { tone: 'info' });
    } else if (data?.type === 'volume_hud') {
      hud.showVolume(volumePct(data.volume));
    } else if (data?.type === 'agent_event') {
      playground.onEvent(data.event);
    } else if (data?.type === 'proactive_report' && data.reply) {
      const cleanReply = String(data.reply).replace(/\*\*([^*]+)\*\*/g, '$1').trim();
      latestProactiveNotice = {
        title: String(data.reason || '').startsWith('wakeup:') ? '定时提醒' : '伙伴主动汇报',
        body: cleanReply,
      };
      renderProactiveCard();
      react('happy', cleanReply.slice(0, 80), 3600);
    } else if (data?.type === 'character_line' && data.line) {
      const poseMap = {
        HAPPY: 'happy',
        SURPRISED: 'happy',
        SLEEPING: 'sleep',
        THINKING: 'think',
        LISTENING: 'read',
        SPEAKING: 'happy',
      };
      react(poseMap[data.state] || 'idle', data.line, 2800);
    }
  });
  socket.addEventListener('close', () => {
    pcOnline = false;
    runtimeBus.setWsConnected(false);
    runtimeBus.setPcOnline(false);
    renderState({ privacy_shield: privacy });
    lastSkitNonce = null;
    updateConnection('offline', '设备未连接');
    for (const button of $$('[data-decision]')) button.disabled = true;
    reconnectTimer = setTimeout(() => connect(false), 2400);
  });
}

const clockFormat = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const headerDate = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' });
function clock() {
  const now = new Date();
  stage.dataset.hour = now.getHours();
  for (const el of $$('.clock-time')) el.textContent = clockFormat.format(now);
  for (const el of $$('.clock-date')) el.textContent = headerDate.format(now);
  calendar.clock(now);
  showNextSchedule(now);
}

expose(active, true);
syncDockSelection(active.id);
try { paint(localStorage.getItem('aura-paint'), false); } catch { paint('0', false); }
if (active.id === 'now') pilot.replay();
else pilot.room(active.id);
calendar.render();
if (!demo) void refreshCalendar(false);
replace('#task-list', empty('inbox', '等待任务同步'));
replace('#memory-list', empty('book', '等待记忆同步'));
replace('#preview-hint', `${icon('screen')}<strong>等待电脑连接</strong><span>连接电脑并配对后，这里会实时显示桌面画面</span><button type="button" class="button compact" data-action="open-pairing-help">查看连接指引</button>`);
clock();
setInterval(clock, 12000);

if (demo) {
  const now = new Date();
  const events = [
    [0, '10:00', '月度计划'],
    [0, '15:30', '传感器联调'],
    [0, '20:00', '交互设计评审'],
    [2, '14:00', '团队周会'],
    [4, '10:30', '原型评审'],
    [6, '09:30', '版本发布'],
  ].map(([offsetDays, start_time, title], id) => {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offsetDays);
    const date = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, '0')).join('-');
    return { id, date, start_time, title };
  });
  calendar.sync({ events, demo: true, last_synced: now.toISOString(), online: false });
  renderState({
    type: 'ui_state',
    action_type: 'standby',
    window_title: '个人时间日历',
    taskboard: [
      { title: '整理设计评审记录', status: 'running' },
      { title: '生成本周日程摘要', status: 'queued' },
      { title: '同步会议笔记', status: 'done' },
    ],
    memory_journal: [
      { time: '15:30', text: '完成传感器联调，整理测试结果。', agent: '鲸鱼娘' },
      { time: '10:00', text: '把交互设计评审加入了今天的日历。', agent: '白龙娘' },
    ],
  });
  updateConnection('offline', '演示模式');
  showNextSchedule();
} else {
  connect(false);
}
