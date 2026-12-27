const cast = [
  { name: '鲸鱼娘', action: '品茶', greeting: '休息一下，喝口茶吧。' },
  { name: '白龙娘', action: '读书', greeting: '书翻到哪一页啦？' },
  { name: '双子猫', action: '打盹', greeting: '再陪我看一颗星吧。' },
];

export function mountCompanions(world, room, reduced, dockEl = null) {
  const add = (parent, id, pose, place) => {
    const friend = cast[id];
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'companion ' + place;
    button.dataset.friend = id;
    button.style.setProperty('--column', id * 50 + '%');
    button.innerHTML = '<i aria-hidden="true"></i><span role="status"></span>';
    parent.append(button);
    let timer;
    const set = (next) => {
      button.dataset.pose = next;
      button.style.setProperty('--row', next * 50 + '%');
      button.setAttribute('aria-label', friend.name + ' · ' + ['招手', '趴在边缘', friend.action][next]);
    };
    set(pose);
    button.addEventListener('click', () => {
      if (world.inert || world.closest('.arriving,.gazing')) return;
      clearTimeout(timer);
      const caption = button.lastElementChild;
      const next = (+button.dataset.pose + 2) % 3;
      set(next);
      caption.textContent =
        next === 0
          ? friend.name + '来啦！'
          : next === 2
            ? friend.greeting
            : ['茶香飘过来啦。', '让我翻一翻～', '刚才谁叫我？'][id];
      if (!reduced.matches) {
        const art = button.firstElementChild;
        art.getAnimations().forEach((a) => a.cancel());
        art.animate(
          [
            { transform: 'translateY(0)' },
            { transform: 'translateY(-10px)', offset: 0.28 },
            { transform: 'translateY(1px)', offset: 0.62 },
            { transform: 'translateY(-2px)', offset: 0.81 },
            { transform: 'none' },
          ],
          { duration: 470, easing: 'ease-out' },
        );
      }
      timer = setTimeout(() => {
        caption.textContent = '';
        set(pose);
      }, 2700);
    });
  };

  if (room === 'now') {
    const hostDock = dockEl || world.querySelector('.dock');
    if (hostDock) {
      const shelf = document.createElement('div');
      shelf.className = 'shelf';
      hostDock.append(shelf);
      [1, 2, 2].forEach((pose, i) => add(shelf, i, pose, 'perched'));
    }
  } else if (room === 'calendar') {
    add(world.querySelector('.panel'), 1, 1, 'bookmark');
  } else if (room === 'memory') {
    add(world, 2, 2, 'dream');
  } else if (room === 'playground') {
    // Full-width playground panel should stay clean without background character bleed-through.
    return;
  } else {
    add(world, room === 'hw' ? 2 : 0, room === 'hw' ? 0 : 2, 'host');
  }
}
