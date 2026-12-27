const monthFormatter = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'long' });
const dayFormatter = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' });
const dateKey = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
const fromKey = key => {
  const [year, month, day] = key.split('-').map(Number);
  return new Date(year, month - 1, day, 12);
};

const lunarFormat = new Intl.DateTimeFormat('zh-CN-u-ca-chinese', { month: 'long', day: 'numeric' });
function lunar(date) {
  if (lunarFormat.resolvedOptions().calendar !== 'chinese') return { short: '', full: '' };
  const parts = lunarFormat.formatToParts(date);
  const n = Number(parts.find(part => part.type === 'day')?.value);
  const month = parts.find(part => part.type === 'month')?.value;
  const number = '一二三四五六七八九十'[(n - 1) % 10];
  const day = n === 20 ? '二十' : n === 30 ? '三十' : (n <= 10 ? '初' : n <= 19 ? '十' : '廿') + number;
  return { short: n === 1 ? month : day, full: '农历' + month + day };
}

const syncFormatter = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

export function mountCalendar({ $, empty, escape, delivered }) {
  let today = dateKey(new Date());
  let selected = today;
  let month = today.slice(0, 7);
  let state = { events: [], last_synced: null, online: false };
  let privateMode = false, gridKey = '', agendaKey = '';
  const days = $('#month-days');
  const agenda = $('#calendar-list');

  function next(now) {
    if (privateMode || state.private) return '';
    const current = `${dateKey(now)}T${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    const start = event => `${event.date}T${event.start_time}`;
    const items = state.events.filter(event => start(event) >= current);
    const item = items.reduce((first, event) => !first || start(event) < start(first) ? event : first, null);
    if (!item) return state.last_synced ? '今天没有后续安排' : '';
    const day = item.date === today ? '今天' : dayFormatter.format(fromKey(item.date));
    return `${day} ${item.start_time} · ${item.title}`;
  }

  function render() {
    const first = fromKey(`${month}-01`);
    const offset = (first.getDay() + 6) % 7;
    const hidden = privateMode || state.private;
    const events = hidden ? [] : state.events;
    const label = state.demo
      ? '演示日历'
      : state.online
        ? '已同步桌面日历'
        : state.unreachable
          ? '未连接到设备日历服务'
          : state.last_synced
            ? '离线缓存'
            : state.configured === false
              ? '尚未与电脑配对'
              : '等待同步';
    const stamp = !state.demo && state.last_synced && Number.isFinite(Date.parse(state.last_synced))
      ? ` · 上次 ${syncFormatter.format(new Date(state.last_synced))}`
      : '';
    const sync = $('#calendar-sync');
    if (sync && sync.textContent !== label + stamp) sync.textContent = label + stamp;
    if (sync && sync.dataset.online !== String(Boolean(state.online))) sync.dataset.online = String(Boolean(state.online));

    const key = month + today + events.map(e => e.date).join(',');
    if (key !== gridKey) {
      gridKey = key;
      const counts = new Map();
      for (const event of events) counts.set(event.date, (counts.get(event.date) || 0) + 1);
      const year = first.getFullYear(), index = first.getMonth();
      const focused = document.activeElement?.dataset.date;
      $('#month-title').textContent = monthFormatter.format(first);
      const rows = Math.ceil((offset + new Date(year, index + 1, 0).getDate()) / 7);
      days.style.setProperty('--weeks', rows);
      days.innerHTML = Array.from({ length: rows * 7 }, (_, i) => {
        const date = new Date(year, index, i + 1 - offset, 12);
        const key = dateKey(date);
        const count = counts.get(key) || 0;
        const aria = `${dayFormatter.format(date)}${count ? '，' + count + ' 项安排' : ''}`;
        return `<button type="button" class="day${date.getMonth() === index ? '' : ' outside'}" data-date="${key}" aria-label="${aria}" aria-pressed="${key === selected}"${key === today ? ' aria-current="date"' : ''}${count ? ' data-event' : ''}><b>${date.getDate()}</b><small>${lunar(date).short}</small></button>`;
      }).join('');
      if (focused) days.querySelector(`[data-date="${focused}"]`)?.focus({ preventScroll: true });
    } else {
      const prior = days.querySelector('[aria-pressed=true]');
      if (prior?.dataset.date !== selected) {
        prior?.setAttribute('aria-pressed', 'false');
        days.querySelector(`[data-date="${selected}"]`)?.setAttribute('aria-pressed', 'true');
      }
    }

    const items = events
      .filter(event => event.date === selected)
      .sort((a, b) => String(a.start_time || '').localeCompare(String(b.start_time || '')));
    const signature = JSON.stringify([today, selected, Boolean(state.last_synced), Boolean(state.unreachable), state.configured, hidden, items]);
    if (signature === agendaKey) return;
    agendaKey = signature;
    $('#agenda-date').textContent = dayFormatter.format(fromKey(selected));
    $('#lunar-date').textContent = lunar(fromKey(selected)).full;
    $('#agenda-count').textContent = state.last_synced && !hidden ? `${items.length} 项安排` : '';

    let markup;
    if (items.length) {
      markup = items.map(item => {
        const time = item.start_time ? `${item.start_time}${item.end_time ? ` – ${item.end_time}` : ''}` : '全天';
        const meta = item.project;
        return `<article class="agenda-item"><time>${escape(time)}</time><strong>${escape(item.title)}</strong>${meta ? `<small>${escape(meta)}</small>` : ''}</article>`;
      }).join('');
    } else if (hidden) {
      markup = empty('calendar', '隐私休眠已开启', '回到「此刻」唤醒后即可查看日程');
    } else if (state.last_synced) {
      markup = empty('calendar', selected === today ? '今天没有安排' : '当天没有安排', '在电脑端日历新增日程后会自动同步到这里');
    } else {
      const detail = state.unreachable
        ? '尚未连接到设备服务；连接电脑并完成配对后会自动同步日程。'
        : '在电脑端打开「配对向导」绑定本设备后即可同步。';
      markup = `<div class="empty">${empty('calendar', '尚未同步桌面日历', detail).replace(/^<div class="empty">|<\/div>$/g, '')}<button type="button" class="button compact" data-action="open-pairing-help">查看连接指引</button></div>`;
    }

    if (agenda.dataset.markup !== markup) {
      agenda.innerHTML = markup;
      agenda.dataset.markup = markup;
      agenda.scrollTop = 0;
    }
  }

  function show(date, direction = 0, focus = false, animate = true) {
    selected = date;
    month = date.slice(0, 7);
    render();
    if (focus) days.querySelector(`[data-date="${selected}"]`)?.focus({ preventScroll: true });
    if (animate && direction && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      for (const animation of days.getAnimations()) animation.cancel();
      days.animate(
        [{ transform: `translateX(${direction * 12}px)`, opacity: 0.6 }, { transform: 'translateX(0)', opacity: 1 }],
        { duration: 160, easing: 'cubic-bezier(.22, 1, .36, 1)' },
      );
    }
  }

  return {
    select: show,
    today() { show(today); },
    step(direction) {
      const date = fromKey(`${month}-01`);
      const next = new Date(date.getFullYear(), date.getMonth() + direction, 1, 12);
      if (next.getFullYear() < 1900 || next.getFullYear() > 9998) return;
      const last = new Date(next.getFullYear(), next.getMonth() + 1, 0, 12).getDate();
      next.setDate(Math.min(fromKey(selected).getDate(), last));
      show(dateKey(next), direction);
    },
    key(event) {
      const shifts = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
      if (!Object.hasOwn(shifts, event.key)) return;
      event.preventDefault();
      const date = fromKey(event.target.dataset.date);
      date.setDate(date.getDate() + shifts[event.key]);
      show(dateKey(date), 0, true);
    },
    clock(now) {
      const next = dateKey(now);
      if (today === next) return;
      const followedToday = selected === today;
      today = next;
      if (followedToday) show(today);
      else render();
    },
    sync(next) {
      const previousIds = new Set(state.events.map(event => event.id));
      const didSync = !state.private && !next.private && !privateMode && state.last_synced && next.online && next.events.some(event => !previousIds.has(event.id));
      state = { ...next, unreachable: false };
      render();
      if (didSync) delivered(next.events.find(event => !previousIds.has(event.id)));
    },
    disconnected() {
      state = { ...state, online: false, unreachable: true };
      render();
    },
    privacy(value) {
      privateMode = value;
      render();
    },
    next,
    render,
  };
}
