import { mountCompanions } from './companions.js?v=2';
import { mountProjection } from './projection.js?v=1';
import { launch } from './flight.js?v=5';
import { mountSky } from './sky.js?v=2';
import { mountCalendar } from './calendar.js?v=5';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const demo = new URLSearchParams(location.search).has('demo');
const stage = $('#stage');
const rooms = [
  { id: 'now', label: '此刻', icon: 'orbit', pose: 'idle', line: '我在这里，有事就叫我。' },
  { id: 'calendar', label: '日历', icon: 'calendar', pose: 'read', line: '选一天，我帮你翻翻安排。' },
  { id: 'inbox', label: '收件箱', icon: 'inbox', pose: 'work', line: '手头有杂事的话，交给我吧。' },
  { id: 'memory', label: '投屏', icon: 'scan', pose: 'read', line: '想找之前的记录？我来翻翻。' },
  { id: 'hw', label: '设置', icon: 'chip', pose: 'think', line: '声音、角色和舵机都在这儿调整。' },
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
};
const icon = name => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const empty = (symbol, title, detail = '') => `<div class="empty">${icon(symbol)}<strong>${escape(title)}</strong>${detail ? `<span>${escape(detail)}</span>` : ''}</div>`;
const text = (selector, value) => { const el = $(selector); if (el.textContent !== value) el.textContent = value; };
const replace = (selector, markup) => {
  const el = $(selector);
  if (el.dataset.markup === markup) return;
  el.innerHTML = markup;
  el.dataset.markup = markup;
};

const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
const ease = 'cubic-bezier(.22, 1, .36, 1)';
const params = new URLSearchParams(location.search);
const lite = !params.has('3d') && (params.has('lite') || location.hostname==='127.0.0.1' && location.port==='18080');
stage.classList.toggle('lite',lite);
mountSky(stage, reduceMotion);

function makeWorld(room) {
  const world = document.createElement('section');
  world.className = 'world';
  world.dataset.room = room.id;
  world.innerHTML = `

    <header class="world-header">
      <div class="wordmark"><span class="brand-icon">${icon('orbit')}</span><div class="brand-text"><span class="brand-name">AURA X5</span><span class="brand-detail">COMPANION</span></div></div>
      <div class="head-right"><div class="status" data-tone="offline"><i></i><span>连接中</span></div>${room.id === 'now' ? '<button class="gaze paint-toggle" data-action="palette" aria-expanded="false" aria-controls="paint-box">装扮</button><button class="gaze gaze-toggle" data-action="gaze" aria-label="观星模式" aria-pressed="false">' + icon('spark') + '观星</button>' : '<div class="clock"><time class="clock-time">--:--</time><span class="clock-date"></span></div>'}</div>
    </header>
    <nav class="dock" aria-label="场景导航">
      ${rooms.map(item => `<button class="nav-button" data-nav="${item.id}"${item === room ? ' aria-current="page"' : ''}>${icon(item.icon)}${item.label}</button>`).join('')}
    </nav>`;
  world.insertBefore($(`#room-${room.id}`).content.cloneNode(true), $('.dock', world));
  for (const el of $$('[data-icon], [data-heading]', world)) el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon || el.dataset.heading));
  mountCompanions(world,room.id,reduceMotion);
  world.hidden = true;
  stage.append(world);
  room.world = world;
}

for (const room of rooms) makeWorld(room);
const projection = mountProjection({ $, replace, icon });
if (demo) $('#face-follow-entry').hidden=true;
let active=rooms[0];
const pilot=launch(stage,reduceMotion,lite);
stage.dataset.room=active.id;
let busy = false;
let gesture = null;
let ignoreClickUntil = 0;
let socket;
let snapshot = {};
let privacy = false;
let pcOnline = false;
let lastSkitNonce = null;
let noticeTimer;
function react(pose, line, duration = 2300) {
  if (busy) return;
  if (active.id==='now') pilot.react(pose,line,duration);
  else if (active.id!=='memory') {
    const toast=$('#announcement');
    toast.textContent=line;
    toast.className='notice';
    clearTimeout(noticeTimer);
    noticeTimer=setTimeout(()=>toast.className='visually-hidden',duration);
  }
}

function paint(id, animate=true) {
  if (!['0','1','2'].includes(id)) id='0';
  for (const b of $$('[data-paint]')) b.setAttribute('aria-pressed',String(b.dataset.paint===id));
  pilot.paint(Number(id),animate);
  if (animate) {
    try { localStorage.setItem('aura-paint',id); } catch { /* kiosk */ }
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
  $('#paint-box').hidden = !open;
  $('.paint-toggle').setAttribute('aria-expanded',String(open));
}

function switchRoom(next, drag=0) {
  if (!next || next === active || busy) return;
  if (gesture) {
    if (gesture.frame) cancelAnimationFrame(gesture.frame);
    clearPreview(gesture);
    gesture=null;
  }
  const old=active;
  $('#announcement').className='visually-hidden';
  const keyboard=old.world.contains(document.activeElement) && document.activeElement.matches('.nav-button:focus-visible');
  setGazing(false);
  palette(false);
  pilot.skip();
  pilot.room(next.id);
  old.world.hidden=true;
  old.world.inert=true;
  old.world.style.transform=next.world.style.transform='';
  active=next;
  expose(active,true);
  if (old.id==='memory' || active.id==='memory') {
    projection.open(active.id==='memory',snapshot);
    if (old.id==='memory') stage.dispatchEvent(new Event('sky-resume'));
  }
  renderRoom(snapshot);
  if (!reduceMotion.matches) {
    const panel = $('.panel:not([hidden])',next.world);
    const direction = Math.sign(rooms.indexOf(next)-rooms.indexOf(old));
    if (panel && next.id!=='memory') {
      panel.getAnimations().forEach(a=>a.cancel());
      panel.animate([{transform:offset(direction*(drag ? 32 : 15)),opacity:.7},{transform:'none',opacity:1}],
        {duration:lite ? 145 : 210,easing:ease});
    }
  }
  if (keyboard) $('[aria-current="page"]',next.world).focus({preventScroll:true});
}

function sibling(direction) { return rooms[rooms.indexOf(active) + direction]; }

stage.addEventListener('pointerdown', event => {
  if (stage.classList.contains('arriving')) {ignoreClickUntil=performance.now()+350;pilot.skip(); return;}
  if (busy || !event.isPrimary || event.button !== 0) return;
  const rapidTap = event.pointerType === 'touch' && performance.now() < ignoreClickUntil;
  ignoreClickUntil = 0;

  const scroller = event.target.closest('[data-scroll]');
  gesture = {
    pointer: event.pointerId, x: event.clientX, y: event.clientY,
    started: performance.now(), month: Boolean(event.target.closest('[data-month-gesture]')),
    scroller, scrollTop: scroller?.scrollTop, mouse: event.pointerType === 'mouse',
    rapidTap: rapidTap ? event.target.closest('button') : null,
    dx: 0, visual: 0, next: null, axis: null, frame: 0,
  };
});

function clearPreview(drag) {
  if (drag.next) {
    drag.next.world.hidden = true;
    drag.next.world.style.transform = '';
  }
}

function previewSwipe(drag) {
  drag.frame = 0;
  if (!drag.dx) {
    clearPreview(drag);
    drag.next = null;
    drag.visual = 0;
    active.world.style.transform = '';
    return;
  }
  const dir = -Math.sign(drag.dx);
  const next = sibling(dir);
  if (next !== drag.next) {
    clearPreview(drag);
    drag.next = next;
    if (next) { expose(next, false); }
  }
  const w = stage.clientWidth;
  drag.visual = Math.sign(drag.dx) * Math.min(next ? w * .72 : 30, Math.abs(drag.dx) * (next ? 1 : .18));
  active.world.style.transform = offset(drag.visual);
  if (next) next.world.style.transform = offset(dir * w + drag.visual);
}

stage.addEventListener('pointermove', event => {
  const drag = gesture;
  if (!drag || drag.pointer !== event.pointerId) return;
  drag.dx = event.clientX - drag.x;
  const dy = event.clientY - drag.y;
  if (!drag.axis && Math.max(Math.abs(drag.dx), Math.abs(dy)) >= 10) {
    drag.axis = Math.abs(drag.dx) > Math.abs(dy) * 1.15 ? 'x' : 'y';
    if (drag.axis === 'x' || (drag.mouse && drag.scroller)) stage.setPointerCapture(drag.pointer);
  }
  if (drag.axis === 'y' && drag.mouse && drag.scroller) drag.scroller.scrollTop = drag.scrollTop - dy;
  if (drag.axis !== 'x' || drag.month || lite || reduceMotion.matches || drag.frame) return;
  drag.frame = requestAnimationFrame(() => previewSwipe(drag));
});

async function endGesture(event) {
  const drag = gesture;
  if (!drag || event.pointerId !== drag.pointer) return;
  gesture = null;
  if (drag.frame) cancelAnimationFrame(drag.frame);
  if (!drag.axis) {
    // Chromium can suppress a native click on the first tap immediately after a swipe.
    if (event.type === 'pointerup' && drag.rapidTap && event.target.closest('button') === drag.rapidTap) {
      ignoreClickUntil = performance.now() + 280;
      drag.rapidTap.click();
    }
    return;
  }
  if (drag.axis === 'x' || (drag.mouse && drag.scroller)) ignoreClickUntil = performance.now() + 280;
  if (drag.axis !== 'x') return;
  const canceled = event.type !== 'pointerup';
  const distance = Math.abs(drag.dx);
  const deliberate = !canceled && (distance >= 68 || distance >= 30 && distance / Math.max(1, performance.now() - drag.started) > .48);
  if (drag.month) {
    if (deliberate) calendar.step(-Math.sign(drag.dx));
    return;
  }
  if (!lite && !reduceMotion.matches) previewSwipe(drag);
  const next = sibling(-Math.sign(drag.dx));
  if (deliberate && next && next !== active) {
    await switchRoom(next, -drag.visual);
    return;
  }
  if (!drag.visual || reduceMotion.matches) return;
  busy = true;
  const rollback = [transition(active.world, [offset(drag.visual), offset(0)], 280)];
  if (drag.next) {
    const offscreen = -Math.sign(drag.dx) * stage.clientWidth;
    rollback.push(transition(drag.next.world, [offset(offscreen + drag.visual), offset(offscreen)], 280));
  }
  await wait(rollback);
  active.world.style.transform = '';
  clearPreview(drag);
  clean(rollback);
  busy = false;
}
window.addEventListener('pointerup', endGesture);
window.addEventListener('pointercancel', endGesture);
stage.addEventListener('lostpointercapture', event => {
  if (event.target === stage) endGesture(event);
});

const calendar = mountCalendar({ $, empty, escape, delivered: deliverSchedule });

function showNextSchedule(now = new Date()) {
  const upcoming = privacy ? '' : calendar.next(now);
  if ($('#next-calendar').hidden !== !upcoming) $('#next-calendar').hidden = !upcoming;
  text('#next-calendar', upcoming);
}

async function deliverSchedule(event) {
  if (privacy) return;
  const message = '新安排已经送到日历了。';
  $('#announcement').textContent = message;
  if (busy || gesture || document.hidden) return;
  react('read', message);
  const date = document.querySelector(`.world[data-room="calendar"] [data-date="${CSS.escape(event.date)}"]`);
  if (active.id === 'calendar') date?.animate([{ boxShadow: 'inset 0 0 0 2px var(--accent)' }, { boxShadow: 'inset 0 0 0 0 transparent' }], { duration: 750 });
}

async function refreshCalendar() {
  try {
    const response = await fetch('/api/timeline', { cache: 'no-store', signal: AbortSignal.timeout(3000) });
    if (!response.ok) throw new Error('Calendar unavailable');
    const data = await response.json();
    if (!Array.isArray(data.events)) throw new Error('Invalid calendar response');
    calendar.sync(data);
    showNextSchedule();
  } catch (_) {
    calendar.disconnected();
  } finally {
    setTimeout(refreshCalendar, 3000);
  }
}

function send(payload) {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(payload));
  return true;
}

function command(name, extra = {}) {
  if (demo && name === 'toggle_privacy') {
    renderState({...snapshot, privacy_shield:!privacy});
    updateConnection('offline', '演示模式');
    return true;
  }
  if (send({ type: 'ui_command', command: name, ...extra })) return true;
  react('think', '设备连接已断开。');
  return false;
}

const validCommands = new Set(['capture_now', 'turntable_left', 'turntable_center', 'turntable_right', 'turntable_nod', 'turntable_privacy']);
function setGazing(enabled) {
  stage.classList.toggle('gazing', enabled);
  $('.gaze-toggle').setAttribute('aria-pressed',String(enabled));
  const home = rooms[0].world;
  for (const el of $$('.panel, .dock', home)) el.inert = enabled;
}

let gestureHudTimer;
let volumeHudTimer;
let volumeDragTimer;

function showGestureHud(label) {
  const hud = $('#gesture-hud');
  if (!hud || !label) return;
  hud.textContent = label;
  hud.hidden = false;
  clearTimeout(gestureHudTimer);
  gestureHudTimer = setTimeout(() => { hud.hidden = true; }, 2200);
}

function volumePct(value) {
  return Math.max(0, Math.min(100, Math.round(((Number(value) - 135) / (191 - 135)) * 100)));
}

function showVolumeHud(value) {
  const hud = $('#volume-hud');
  if (!hud) return;
  const pct = volumePct(value);
  $('#volume-hud-fill').style.width = `${pct}%`;
  $('#volume-hud-val').textContent = `${pct}%`;
  hud.hidden = false;
  clearTimeout(volumeHudTimer);
  volumeHudTimer = setTimeout(() => { hud.hidden = true; }, 1900);
}

const actionHandlers = {
  'replay': () => {palette(false);pilot.replay();},
  'palette': () => palette($('#paint-box').hidden),
  'controls': () => projection.toggle(),
  'fit': () => projection.fit(),
  'journal': () => { projection.journal(snapshot); renderRoom(snapshot); },
  'gaze': () => setGazing(!stage.classList.contains('gazing')),
  'open-calendar': () => switchRoom(rooms[1]),
  'today': () => calendar.today(),
  'prev-month': () => calendar.step(-1),
  'next-month': () => calendar.step(1),
  'pet': () => {
    const sleeping = privacy || snapshot?.character?.state === 'SLEEPING';
    send({ type: 'ui_touch_event', action: sleeping ? 'wake' : 'pet' });
    react(sleeping ? 'happy' : 'happy', sleeping ? '醒来啦，我一直在你桌边。' : '我在，今天也一起加油！');
  },
  'voice-talk': () => {
    const vstate = snapshot?.voice?.state || '';
    if (vstate === 'SPEAKING') {
      send({ type: 'voice_control', action: 'stop', source: 'touch' });
      react('idle', '好，先停下来啦。');
    } else {
      send({ type: 'voice_control', action: 'wake', source: 'touch' });
      react('happy', '请讲，我在听～');
    }
  },
  'voice-mute': () => {
    const muted = Boolean(snapshot?.voice?.muted);
    send({ type: 'voice_control', action: 'mute', muted: !muted });
    showGestureHud(!muted ? '麦克风已静音' : '麦克风已恢复监听');
  },
  'voice-test': () => {
    send({ type: 'voice_control', action: 'say', text: '你好呀，我是你的桌面伙伴小星，现在声音和状态一切正常！', emotion: 'HAPPY', source: 'touch_test' });
    showGestureHud('正在播放语音试音…');
  },
  'privacy': () => {
    const isSleep = privacy || snapshot?.character?.state === 'SLEEPING';
    send({ type: 'character_state', state: isSleep ? 'IDLE' : 'SLEEPING', line: isSleep ? '我回来啦！' : '我先眯一会儿。' });
    if (command('toggle_privacy') && !demo) react(isSleep ? 'happy' : 'sleep', isSleep ? '恢复陪伴模式。' : '进入休眠与隐私保护。');
  },
};

stage.addEventListener('click', event => {
  if (busy || event.detail && performance.now() < ignoreClickUntil) { event.preventDefault(); return; }
  if (stage.classList.contains('arriving')) {pilot.skip(); return;}
  if (stage.classList.contains('gazing')) {
    setGazing(false);
    return;
  }
  if (!event.target.closest('.paint-toggle,.cast')) palette(false);
  const btn = event.target.closest('button');
  if (!btn) return;

  const { action, nav, date, command: cmd, decision, paint: color, profile, charDemo } = btn.dataset;
  if (btn.dataset.filter) {
    taskFilter=btn.dataset.filter;
    for (const control of $$('[data-filter]')) control.setAttribute('aria-pressed',String(control===btn));
    renderRoom(snapshot);
    $('#task-list').scrollTop=0;
  }
  if (nav) switchRoom(rooms.find(room => room.id === nav));
  if (date) calendar.select(date);
  if (color !== undefined) paint(color);
  if (profile) {
    send({ type: 'voice_control', action: 'profile', profile });
    showGestureHud(`已切换声线：${btn.textContent}`);
  }
  if (charDemo) {
    send({ type: 'character_state', state: charDemo, hold_s: charDemo === 'SLEEPING' || charDemo === 'IDLE' ? null : 4.5 });
    showGestureHud(`角色状态 · ${btn.textContent}`);
  }
  if (action) actionHandlers[action]?.();
  if (validCommands.has(cmd)) {
    if (cmd === 'capture_now' && privacy) react('sleep', '请先退出隐私模式。');
    else if (command(cmd) && cmd === 'capture_now') react('work', '已请求提取屏幕日程。');
  }
  if (decision && !btn.hidden && !btn.disabled) {
    if (snapshot.approval_id && send({ type: 'ui_decision', decision, approval_id: snapshot.approval_id })) {
      for (const control of $$('[data-decision]')) control.disabled = true;
    } else react('think', '设备连接已断开，操作未发送。');
  }
});

stage.addEventListener('input', event => {
  if (event.target?.id === 'volume-slider') {
    const val = Number(event.target.value);
    text('#volume-value', `${volumePct(val)}%`);
    showVolumeHud(val);
    clearTimeout(volumeDragTimer);
    volumeDragTimer = setTimeout(() => {
      send({ type: 'voice_control', action: 'volume', value: val, persist: true });
    }, 120);
  }
});

stage.addEventListener('keydown', event => {

  if (event.key === 'Escape') { setGazing(false); palette(false); pilot.skip(); if(active.id==='memory') projection.open(true,snapshot); }
  if (event.target.closest('[data-date]')) calendar.key(event);
  if (!event.target.closest('[data-month-gesture]') && (event.key === 'PageUp' || event.key === 'PageDown')) {
    event.preventDefault();
    switchRoom(sibling(event.key === 'PageDown' ? 1 : -1));
  }
});

let taskFilter='all';
let connection='';
function updateConnection(tone, label) {
  if (connection===tone+label) return;
  connection=tone+label;
  for (const status of $$('.status')) {
    status.dataset.tone = tone;
    if (status.lastElementChild.textContent !== label) status.lastElementChild.textContent = label;
  }
}

function renderState(data) {
  const previous = snapshot;
  snapshot = data;
  pcOnline = Boolean(data.connected_pc);
  const previousPrivacy = privacy;
  privacy = Boolean(data.privacy_shield);
  if (privacy !== previousPrivacy) {
    pilot.privacy(privacy);
    calendar.privacy(privacy);
    text('#privacy-label', privacy ? '恢复观看' : '隐私模式');
    showNextSchedule();
  }
  if (data.kill_latched) updateConnection('stop', '急停已触发');
  else if (privacy) updateConnection('privacy', '隐私保护');
  else updateConnection('online', pcOnline ? '电脑已连接' : '设备在线');

  const waiting = Boolean(data.approval_id && !data.kill_latched && !privacy);
  for (const button of $$('[data-decision]')) {
    const firstOffer = button.hidden && waiting;
    button.hidden = !waiting;
    if (firstOffer || button.hidden || previous.approval_id !== data.approval_id) button.disabled = !waiting;
  }
  $('[data-action="open-calendar"]').hidden = Boolean(waiting);
  if (waiting || data.kill_latched) {
    palette(false);
    if (stage.classList.contains('arriving')) pilot.skip();
    if (stage.classList.contains('gazing')) setGazing(false);
  }
  $('.paint-toggle').disabled = $('.gaze-toggle').disabled = Boolean(waiting || data.kill_latched);
  if (data.kill_latched && !previous.kill_latched || waiting && previous.status_banner !== data.status_banner) {
    switchRoom(rooms[0]);
  }
  const showProposal = Boolean(data.action_type && data.action_type !== 'standby' && !privacy);
  stage.classList.toggle('proposal', showProposal);
  text('#window-name', privacy ? '预览已隐藏' : data.window_title || '我的桌面');
  text('#proposal-title', privacy ? '我先休息一会儿' : showProposal && data.proposal_title ? data.proposal_title : (Number($('#stage').dataset.hour) >= 18 ? '晚上好，搭档。' : '今天也一起工作吧'));
  text('#proposal-summary', privacy ? '桌面预览已隐藏。需要时可以恢复。' : showProposal && data.proposal_summary ? data.proposal_summary : '轻触搭档打个招呼，挥手可切换页面或调节音量。');

  // Sync unified 8-state living character, voice captions & gesture gaze
  const ch = data.character || {};
  const v = data.voice || ch.voice || {};
  const g = data.gesture || ch.gesture || {};
  const cState = privacy ? 'SLEEPING' : (ch.state || 'IDLE');
  const cLabel = privacy ? '隐私休眠' : (ch.label || '待机陪伴');
  const pill = $('#char-state-pill');
  if (pill) {
    pill.dataset.state = cState;
    text('#char-state-label', cLabel);
  }
  pilot.setLiveState(cState, v.energy || 0);
  if (g.gaze) pilot.setGaze(g.gaze.x, g.gaze.y, Boolean(g.gaze.active));

  const talkBtn = $('#btn-voice-talk');
  if (talkBtn) {
    const labelNode = [...talkBtn.childNodes].find(n => n.nodeType === Node.TEXT_NODE);
    const nextLabel = v.state === 'SPEAKING' ? '停止播报' : v.state === 'LISTENING' && cState === 'LISTENING' ? '正在倾听…' : '开口说话';
    if (labelNode) labelNode.textContent = nextLabel;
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

  renderRoom(data);

  if (typeof data.skit_nonce === 'number' && data.skit_nonce !== lastSkitNonce) {
    if (lastSkitNonce !== null && data.active_skit === 'task_done') react('happy', '后台有一项任务完成了。');
    lastSkitNonce = data.skit_nonce;
  }
}

const taskLabels = { done:'已完成',completed:'已完成',running:'执行中',queued:'排队中',failed:'失败',error:'失败',canceled:'已取消',cancelled:'已取消' };
function renderRoom(data) {
  if (active.id==='inbox') {
    const tasks = !privacy && Array.isArray(data.taskboard) ? data.taskboard : [];
    const list = tasks.filter(task => {
      const status=String(task.status).toLowerCase();
      const group = ['done','completed'].includes(status) ? 'done' :
        ['failed','error','cancelled','canceled'].includes(status) ? 'failed' : 'active';
      return taskFilter==='all' || taskFilter===group;
    });
    text('#task-count', privacy ? '' : `${list.length} 项任务`);
    replace('#task-list',list.length ? list.map(task => `<article class="list-item"><span class="label">${taskLabels[String(task.status).toLowerCase()] || '待处理'}</span><strong>${escape(task.title || task.id || '后台任务')}</strong></article>`).join('') : empty('inbox',privacy?'隐私模式已开启':taskFilter==='all'?'收件箱是空的':'暂无此类任务'));
  } else if (active.id==='memory') {
    projection.update(data);
    if ($('#journal').hidden) return;
    const memories = !privacy && Array.isArray(data.memory_journal) ? data.memory_journal : [];
    text('#memory-count',`${memories.length} 条记录`);
    replace('#memory-list',memories.length ? memories.map(item => `<article class="list-item"><span class="label">${escape(item.time)}</span><div><strong>${escape(item.text)}</strong><div class="label">${escape(item.agent || '记忆')}</div></div></article>`).join('') : empty('book','暂无记录'));
  } else if (active.id==='hw') {
    const telemetry = data.edge_ai || {};
    const ch = data.character || {};
    const v = data.voice || ch.voice || {};
    const g = data.gesture || ch.gesture || {};
    text('#metric-bpu', `语音:${v.online ? '在线' : '启动中'} · 手势:${g.online ? '在线' : '待机'}`);
    text('#metric-llm', telemetry.local_llm_ready ? 'Qwen2.5 端侧在线' : '本地模型待机');
    text('#metric-pose', `${ch.label || '待机陪伴'}${g.last_label ? ' · ' + g.last_label : ''}`);
    const temp = typeof data.soc_temp_c === 'number' ? `${data.soc_temp_c.toFixed(1)} °C` : '温度未知';
    text('#metric-temp', `${temp} · ${data.turntable_angle ?? '–'}°`);
    text('#hw-state-badge', ch.state || 'IDLE');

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
      btn.setAttribute('aria-pressed', String(btn.dataset.profile === v.profile));
    }
    for (const btn of $$('[data-char-demo]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.charDemo === (ch.state || 'IDLE')));
    }
  }
}

function connect() {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  socket = new WebSocket(`${scheme}://${location.hostname || '127.0.0.1'}:8765`);
  socket.addEventListener('message', event => {
    let data;
    try { data = JSON.parse(event.data); } catch (_) { return; }
    if (data?.type === 'ui_state') renderState(data);
    else if (data?.type === 'decision' && data.decision === 'reject') react('think', '这项提议已拒绝。');
    else if (data?.type === 'ui_navigate') {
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
      showGestureHud(data.label);
    } else if (data?.type === 'volume_hud') {
      showVolumeHud(data.volume);
    } else if (data?.type === 'character_line' && data.line) {
      const poseMap = { HAPPY: 'happy', SURPRISED: 'happy', SLEEPING: 'sleep', THINKING: 'think', LISTENING: 'read', SPEAKING: 'happy' };
      react(poseMap[data.state] || 'idle', data.line, 2800);
    }
  });
  socket.addEventListener('close', () => {
    pcOnline = false;
    renderState({privacy_shield:privacy});
    lastSkitNonce = null;
    updateConnection('offline', '设备未连接');
    for (const button of $$('[data-decision]')) button.disabled = true;
    setTimeout(connect, 1800);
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

expose(active,true);
try { paint(localStorage.getItem('aura-paint'),false); } catch { paint('0',false); }
pilot.replay();
calendar.render();
if (!demo) void refreshCalendar();
replace('#task-list', empty('inbox', '等待任务同步'));
replace('#memory-list', empty('book', '等待记忆同步'));
replace('#preview-hint', `${icon('screen')}<strong>等待桌面画面</strong>`);
clock();
setInterval(clock, 12000);
if (demo) {
  const now = new Date();
  const events = [[0,'10:00','月度计划'],[0,'15:30','传感器联调'],[0,'20:00','交互设计评审'],[2,'14:00','团队周会'],[4,'10:30','原型评审'],[6,'09:30','版本发布']].map(([offset,start_time,title],id) => {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate()+offset);
    const date = [d.getFullYear(),d.getMonth()+1,d.getDate()].map(n=>String(n).padStart(2,'0')).join('-');
    return {id,date,start_time,title};
  });
  calendar.sync({events, demo:true, last_synced:now.toISOString(),online:false});
  renderState({type:'ui_state', action_type:'standby',window_title:'个人时间日历',
    taskboard:[{title:'整理设计评审记录',status:'running'},{title:'生成本周日程摘要',status:'queued'},{title:'同步会议笔记',status:'done'}],
    memory_journal:[{time:'15:30',text:'完成传感器联调，整理测试结果。',agent:'鲸鱼娘'},{time:'10:00',text:'把交互设计评审加入了今天的日历。',agent:'白龙娘'}]});
  updateConnection('offline','演示模式');
  showNextSchedule();
} else connect();
