const monthFormatter = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'long' });
const dayFormatter = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' });
const dateKey = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
const fromKey = key => {
  const [year, month, day] = key.split('-').map(Number);
  return new Date(year, month - 1, day, 12);
};

const lunarFormat = new Intl.DateTimeFormat('zh-CN-u-ca-chinese', {month:'long',day:'numeric'});
function lunar(date) {
  if (lunarFormat.resolvedOptions().calendar !== 'chinese') return {short:'',full:''};
  const parts = lunarFormat.formatToParts(date);
  const n = Number(parts.find(part=>part.type==='day')?.value);
  const month = parts.find(part=>part.type==='month')?.value;
  const number = '一二三四五六七八九十'[(n-1)%10];
  const day = n===20 ? '二十' : n===30 ? '三十' : (n<=10?'初':n<=19?'十':'廿')+number;
  return {short:n===1 ? month : day, full:'农历'+month+day};
}

const syncFormatter = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

export function mountCalendar({ $, empty, escape, delivered }) {
  let today = dateKey(new Date());
  let selected = today;
  let month = today.slice(0, 7);
  let state = { events: [], last_synced: null, online: false };
  let privateMode=false, gridKey='', agendaKey='';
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
    const label = state.demo ? '演示日历' : state.online ? '已同步' : state.last_synced || state.unreachable ? '日历离线' : state.configured === false ? '尚未配对' : '正在同步';
    const stamp = !state.demo && state.last_synced && Number.isFinite(Date.parse(state.last_synced)) ? ` · 上次 ${syncFormatter.format(new Date(state.last_synced))}` : '';
    const sync = $('#calendar-sync');
    if (sync.textContent !== label + stamp) sync.textContent = label + stamp;
    if (sync.dataset.online !== String(state.online)) sync.dataset.online=String(state.online);
    const key = month+today+events.map(e=>e.date).join(',');
    if (key !== gridKey) {
      gridKey=key;
      const counts=new Map();
      for (const event of events) counts.set(event.date,(counts.get(event.date)||0)+1);
      const year = first.getFullYear(), index = first.getMonth();
      const focused = document.activeElement?.dataset.date;
      $('#month-title').textContent = monthFormatter.format(first);
      const rows=Math.ceil((offset+new Date(year,index+1,0).getDate())/7);
      days.style.setProperty('--weeks',rows);
      days.innerHTML = Array.from({ length: rows*7 }, (_, i) => {
        const date = new Date(year, index, i + 1 - offset, 12);
        const key = dateKey(date);
        const count=counts.get(key)||0;
        const label = `${dayFormatter.format(date)}${count ? '，'+count+' 项安排' : ''}`;
        return `<button class="day${date.getMonth() === index ? '' : ' outside'}" data-date="${key}" aria-label="${label}" aria-pressed="${key === selected}"${key === today ? ' aria-current="date"' : ''}${count ? ' data-event' : ''}><b>${date.getDate()}</b><small>${lunar(date).short}</small></button>`;
      }).join('');
      if (focused) days.querySelector(`[data-date="${focused}"]`)?.focus({preventScroll:true});
    } else {
      const prior = days.querySelector('[aria-pressed=true]');
      if (prior?.dataset.date !== selected) {
        prior?.setAttribute('aria-pressed','false');
        days.querySelector(`[data-date="${selected}"]`)?.setAttribute('aria-pressed','true');
      }
    }
    const items = events.filter(event => event.date === selected)
      .sort((a, b) => String(a.start_time || '').localeCompare(String(b.start_time || '')));
    const signature = JSON.stringify([today,selected,!!state.last_synced,hidden,items]);
    if (signature===agendaKey) return;
    agendaKey=signature;
    $('#agenda-date').textContent = dayFormatter.format(fromKey(selected));
    $('#lunar-date').textContent = lunar(fromKey(selected)).full;
    $('#agenda-count').textContent = state.last_synced && !hidden ? `${items.length} 项安排` : '';
    const markup = items.length ? items.map(item => {
      const time = item.start_time ? `${item.start_time}${item.end_time ? ` – ${item.end_time}` : ''}` : '全天';
      const meta = item.project;
      return `<article class="agenda-item"><time>${escape(time)}</time><strong>${escape(item.title)}</strong>${meta ? `<small>${escape(meta)}</small>` : ''}</article>`;
    }).join('') : empty('calendar', hidden ? '隐私模式已开启' : state.last_synced ? (selected === today ? '今天没有安排' : '当天没有安排') : '等待桌面日历同步');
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
      days.animate([{ transform: `translateX(${direction * 12}px)`, opacity: .6 }, { transform: 'translateX(0)', opacity: 1 }],
        { duration: 160, easing: 'cubic-bezier(.22, 1, .36, 1)' });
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
      state = next;
      render();
      if (didSync) delivered(next.events.find(event => !previousIds.has(event.id)));
    },
    disconnected() { state = { ...state, online: false, unreachable: true }; render(); },
    privacy(value) { privateMode=value; render(); },
    next,
    render,
  };
}
