export function mountProjection({ $, replace, icon, dockEl = null }) {
  const room = $('.world[data-room=memory]');
  const journal = $('#journal');
  const preview = $('#pc-preview');
  const hint = $('#preview-hint');
  const fit = $('[data-action=fit]');
  const tools = $('.projection-tools');
  const getDock = () => dockEl || $('.dock');
  let timer, source = null, visible = false, privacy = false, lastHint;

  function controls(show) {
    clearTimeout(timer);
    const hide = !show && !preview.hidden;
    room.classList.toggle('clean', hide);
    const dock = getDock();
    if (dock) {
      dock.classList.toggle('dock-hidden', hide);
      dock.inert = hide;
    }
    tools.inert = hide;
    if (!hide && !preview.hidden) timer = setTimeout(() => controls(false), 3200);
  }

  function details(open) {
    journal.hidden = !open;
    tools.hidden = open;
    room.classList.toggle('reading', open);
    $('[data-action=journal]', tools).setAttribute('aria-expanded', String(open));
  }

  function clear() {
    source = null;
    if (!preview.hidden || preview.hasAttribute('src')) {
      preview.hidden = fit.hidden = true;
      preview.removeAttribute('src');
      room.classList.remove('streaming');
    }
    controls(true);
  }

  function notice(title, detail, showGuide = false) {
    hint.hidden = false;
    const key = `${title}|${detail}|${showGuide}`;
    if (lastHint === key) return;
    lastHint = key;
    replace(
      '#preview-hint',
      `${icon(privacy ? 'eye' : 'scan')}<strong>${title}</strong><span>${detail}</span>${
        showGuide ? '<button type="button" class="button compact" data-action="open-pairing-help">查看连接指引</button>' : ''
      }`,
    );
  }

  function update(data) {
    privacy = Boolean(data.privacy_shield);
    $('[data-action=journal]', tools).hidden = Boolean(privacy || data.kill_latched);
    if (privacy || data.kill_latched) details(false);
    if (!visible || !journal.hidden) {
      clear();
      return;
    }
    const frame = !privacy && !data.kill_latched && data.connected_pc && data.preview_b64;
    if (!frame) {
      clear();
      if (privacy) notice('休眠隐私保护已开启', '回到「此刻」唤醒后即可恢复投屏');
      else if (data.kill_latched) notice('急停保护已触发', '桌面画面已隐藏');
      else if (!data.connected_pc) notice('等待电脑连接', '在电脑端打开「配对向导」完成连接后，这里会实时显示桌面画面', true);
      else notice('等待桌面画面', '收到电脑画面后会自动全屏显示');
      return;
    }
    if (source === frame) return;
    source = frame;
    preview.src = 'data:image/jpeg;base64,' + frame;
  }

  preview.onload = () => {
    if (!source || !visible || !journal.hidden || !preview.hidden) return;
    preview.hidden = fit.hidden = false;
    hint.hidden = true;
    room.classList.add('streaming');
    controls(true);
  };

  preview.onerror = () => {
    if (!source) return;
    clear();
    notice('画面暂时无法显示', '正在等待下一帧');
  };

  return {
    update,
    open(active, data) {
      visible = active;
      details(false);
      if (!active) {
        const dock = getDock();
        if (dock) {
          dock.classList.remove('dock-hidden');
          dock.inert = false;
        }
      }
      update(data);
    },
    toggle() {
      controls(room.classList.contains('clean'));
    },
    journal(data) {
      details(journal.hidden);
      update(data);
    },
    fit() {
      const full = preview.classList.toggle('fit');
      fit.lastChild.textContent = full ? '铺满屏幕' : '完整画面';
      controls(true);
    },
  };
}
