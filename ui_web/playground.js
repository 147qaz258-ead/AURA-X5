/**
 * 7-inch Pure-Touch Dual-Side Agent Playground & Activity Inspector.
 * - Connection-aware: never freezes buttons when board API is offline/unreachable.
 * - Every async action uses an explicit timeout and ALWAYS re-renders in `finally`.
 * - User-friendly Chinese terminology by default.
 */
const esc = (v) =>
  String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

const cleanMd = (v) =>
  String(v ?? '')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/^>\s?/gm, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .trim();

const formatTurnQuestion = (raw) => {
  const s = String(raw ?? '').trim();
  if (s.startsWith('[中心智能体主动巡检')) return '✨ 伙伴主动进展汇报';
  if (s.startsWith('[自主定时唤醒触发]')) {
    const m = s.match(/原定唤醒目标：([^\n]+)/);
    return `⏰ 定时提醒：${m ? m[1] : '到点汇报'}`;
  }
  return s;
};

const STATION_LABELS = {
  orchestrator: '对话中枢',
  memory_agent: '记忆整理',
  worker_llm: '任务助手',
  servo_controller: '朝向云台',
  scheduler: '定时提醒',
};

const STATUS_LABELS = {
  done: '已完成',
  running: '进行中',
  error: '未完成',
  scheduled: '等待触发',
  fired: '已提醒',
};

const TABS = [
  { id: 'orchestrator', label: '对话记录' },
  { id: 'tasks', label: '任务交付' },
  { id: 'memory_agent', label: '记忆整理' },
  { id: 'worker_llm', label: '运行动态' },
  { id: 'servo_controller', label: '朝向控制' },
  { id: 'scheduler', label: '定时提醒' },
];

export function mountPlayground({ $, replace, runtimeBus = null, onNotify = null }) {
  let flipped = false;
  let activeTab = 'orchestrator';
  let overview = null;
  let apiOnline = false;
  let timer = null;
  const notesByTab = {};
  const busyActions = new Set();

  function setNote(tab, text, tone = 'info') {
    if (text) notesByTab[tab] = { text, tone };
    else delete notesByTab[tab];
  }

  async function postJson(path, body, timeoutMs = 15000) {
    const resp = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
    const contentType = resp.headers.get('content-type') || '';
    if (!resp.ok) {
      let detail = `服务暂不可用（HTTP ${resp.status}）`;
      if (contentType.includes('application/json')) {
        const errData = await resp.json().catch(() => null);
        if (errData?.error) detail = errData.error;
      }
      throw new Error(detail);
    }
    if (!contentType.includes('application/json')) {
      throw new Error('当前未连接到设备主控服务');
    }
    return resp.json();
  }

  function offlineErrorMessage(actionLabel) {
    return `当前未连接到设备主控服务，无法执行「${actionLabel}」。请确认 AURA-X5 服务已启动后重试。`;
  }

  function renderFront() {
    const rawStations = overview?.playground?.stations || [
      { id: 'orchestrator', label: '对话中枢', state: 'idle', last_summary: apiOnline ? '随时语音对话或点击触发' : '等待连接设备主控' },
      { id: 'memory_agent', label: '记忆整理', state: 'idle', last_summary: apiOnline ? '随时汇总近期记忆' : '等待连接设备主控' },
      { id: 'worker_llm', label: '任务助手', state: 'idle', last_summary: apiOnline ? '随时协助整理计划' : '待连接' },
      { id: 'servo_controller', label: '朝向云台', state: 'idle', last_summary: '90° 正中' },
      { id: 'scheduler', label: '定时提醒', state: 'idle', last_summary: '暂无定时提醒' },
    ];
    const events = overview?.events || [];
    const tasks = overview?.tasks || [];
    const latestMem = [...events]
      .reverse()
      .find((e) => e.agent === 'memory_agent' && (e.kind === 'memory_ingest' || e.kind === 'memory_ingest_start'));
    const memThumb = typeof latestMem?.detail?.thumbnail_b64 === 'string' ? latestMem.detail.thumbnail_b64 : '';
    const servoAngle = Number(overview?.servo?.status?.angle ?? 90);
    const servoPct = Math.max(0, Math.min(100, ((servoAngle - 30) / 120) * 100));
    const wakeCount = (overview?.wakeups || []).filter((w) => w.status === 'scheduled').length;
    const memCount = overview?.memory_service?.stored_memories ?? (overview?.recent_memories || []).length;
    const latestTask = tasks[0];
    const latestProactive = [...events].reverse().find((e) => e.kind === 'proactive_report');
    const totalSeq = overview?.playground?.seq ?? events.length;

    const icons = {
      orchestrator: '✦',
      memory_agent: '📚',
      worker_llm: '⚡',
      servo_controller: '🧭',
      scheduler: '⏰',
    };

    const gridHtml = rawStations
      .map((st) => {
        const friendlyLabel = STATION_LABELS[st.id] || st.label;
        let extra = '';
        if (st.id === 'memory_agent') {
          extra = memThumb
            ? `<div class="pg-carry"><img src="data:image/jpeg;base64,${memThumb}" alt="记忆快照"><span>已整理 ${memCount} 条 · 点击查看</span></div>`
            : `<div class="pg-meta">已记录 ${memCount} 条记忆 · 点击查看</div>`;
        } else if (st.id === 'servo_controller') {
          extra = `<div class="pg-gauge"><span class="pg-gauge-dot" style="left:${servoPct}%"></span></div>
            <div class="pg-meta">当前朝向 ${esc(servoAngle)}° · 点击调节</div>`;
        } else if (st.id === 'scheduler') {
          extra = `<div class="pg-meta">待提醒 ${wakeCount} 项 · 点击管理</div>`;
        } else if (st.id === 'orchestrator') {
          extra = `<div class="pg-meta">共 ${(overview?.turns || []).length} 轮对话 · 点击查看</div>`;
        } else {
          extra = `<div class="pg-meta">已记录 ${totalSeq} 条动态 · 点击查看</div>`;
        }
        return `<button type="button" class="pg-card pg-${esc(st.state || 'idle')}" data-pg-open="${esc(st.id)}">
          <div>
            <div class="pg-card-head"><span>${icons[st.id] || '🤖'}</span><strong>${esc(friendlyLabel)}</strong><i></i></div>
            <p>${esc(cleanMd(st.last_summary || ''))}</p>
          </div>
          ${extra}
        </button>`;
      })
      .join('');

    const sixthSummary = latestTask
      ? `${cleanMd(latestTask.summary || latestTask.goal)}`
      : latestProactive
        ? cleanMd(latestProactive.summary)
        : apiOnline
          ? '点击让伙伴主动汇报进展，或查看已整理的项目计划。'
          : '连上设备后，可在这里触发主动汇报或查看专项助手交付结果。';
    const sixthState = latestTask?.status === 'running' || latestTask?.status === 'done' ? 'active' : 'idle';
    const sixthCard = `<button type="button" class="pg-card pg-${sixthState}" data-pg-open="tasks">
      <div>
        <div class="pg-card-head"><span>🧠</span><strong>主动汇报与任务</strong><i></i></div>
        <p>${esc(sixthSummary)}</p>
      </div>
      <div class="pg-meta">已完成 ${tasks.length} 项交付 · 点击查看</div>
    </button>`;

    const dyn = (overview?.playground?.dynamic_agents || [])
      .map(
        (d) =>
          `<button type="button" class="pg-sub" data-pg-open="tasks">🤖 ${esc(d.label)} · ${esc(
            cleanMd(d.last_summary || '').slice(0, 20),
          )}</button>`,
      )
      .join('');

    replace('#pg-grid', gridHtml + sixthCard + (dyn ? `<div class="pg-dyn-row">${dyn}</div>` : ''));
  }

  function renderBack() {
    const tabsHtml = TABS.map(
      (t) =>
        `<button type="button" class="pg-tab ${activeTab === t.id ? 'active' : ''}" data-pg-tab="${t.id}">${t.label}</button>`,
    ).join('');
    replace('#pg-tabs', tabsHtml);

    let bodyHtml = '';
    if (activeTab === 'orchestrator') {
      const turns = [...(overview?.turns || [])].reverse().slice(0, 10);
      const disPulse = busyActions.has('proactive-pulse') ? 'disabled' : '';
      const disChat = busyActions.has('chat') ? 'disabled' : '';
      const quickBar = `<div class="pg-quick-row">
        <button type="button" class="button compact primary" data-pg-action="proactive-pulse" ${disPulse}>${disPulse ? '汇报中…' : '让伙伴主动汇报'}</button>
        <button type="button" class="button compact" data-pg-chat="帮我根据过往记忆整理一份项目推进计划" ${disChat}>${disChat ? '整理中…' : '整理项目计划'}</button>
        <button type="button" class="button compact" data-pg-chat="请你向左转30度" ${disChat}>左转 30°</button>
        <button type="button" class="button compact" data-pg-chat="请回正到90度" ${disChat}>回正</button>
      </div>`;
      const list = turns.length
        ? turns
            .map((t) => {
              const tools = (t.tool_calls || []).map((c) => `${c.name}`).join(' · ');
              const memN = t.injected_context?.live_context?.recalled_memories?.length ?? 0;
              const replyClean = t.final_reply === '[SILENT]' ? '（巡检完成，当前无需打扰）' : cleanMd(t.final_reply || t.error || '(暂无输出)');
              return `<div class="pg-log ${t.ok ? '' : 'pg-log-err'}">
                <div class="pg-log-head"><strong>${esc(t.time)} · ${t.model_tier === 'local_qwen' ? '本地轻量模型' : '云端模型'}</strong><span>${esc(t.total_ms)}ms · 参考记忆 ${memN} 条</span></div>
                <div class="pg-q">问：${esc(formatTurnQuestion(t.user_text))}</div>
                <div class="pg-a">答：${esc(replyClean)}</div>
                ${tools ? `<div class="pg-tools">已调用能力：${esc(tools)}</div>` : ''}
              </div>`;
            })
            .join('')
        : '<div class="pg-empty">直接对伙伴说话，或点击上方快捷操作即可查看对话与执行过程。</div>';
      bodyHtml = quickBar + list;
    } else if (activeTab === 'tasks') {
      const tasks = overview?.tasks || [];
      const disPulse = busyActions.has('proactive-pulse') ? 'disabled' : '';
      const disChat = busyActions.has('chat') ? 'disabled' : '';
      const bar = `<div class="pg-quick-row">
        <button type="button" class="button compact primary" data-pg-action="proactive-pulse" ${disPulse}>${disPulse ? '巡检中…' : '触发中枢主动巡检'}</button>
      </div>`;
      const list = tasks.length
        ? tasks
            .map(
              (tk) => `<div class="pg-log ${tk.status === 'error' ? 'pg-log-err' : ''}">
                <div class="pg-log-head"><strong>🤖 ${esc(tk.role)} · ${esc(STATUS_LABELS[tk.status] || tk.status)}</strong><span>参考记忆 ${esc(tk.memories_used || 0)} 条 · ${esc((tk.completed_at || tk.created_at || '').slice(11, 19))}</span></div>
                <div class="pg-q">目标：${esc(cleanMd(tk.goal))}</div>
                <div class="pg-a pg-deliverable">${esc(cleanMd(tk.deliverable || tk.summary || tk.error || ''))}</div>
              </div>`,
            )
            .join('')
        : '<div class="pg-empty">还没有任务交付记录。连上设备后，点上方按钮或语音即可让助手整理计划。</div>';
      bodyHtml = bar + list;
    } else if (activeTab === 'memory_agent') {
      const mems = overview?.recent_memories || [];
      const disCons = busyActions.has('consolidate') ? 'disabled' : '';
      const bar = `<div class="pg-quick-row">
        <button type="button" class="button compact primary" data-pg-action="consolidate" ${disCons}>${disCons ? '整理中…' : '立即整理记忆'}</button>
        <span class="pg-muted">已记录 ${overview?.memory_service?.stored_memories ?? mems.length} 条记忆</span>
      </div>`;
      const list = mems.length
        ? mems
            .map(
              (m) => `<div class="pg-log">
                <div class="pg-log-head"><strong>${esc(m.title || m.category)}</strong><span>${esc(m.source_type)}</span></div>
                <div class="pg-a">${esc(cleanMd(m.anchored_memory || m.summary))}</div>
              </div>`,
            )
            .join('')
        : '<div class="pg-empty">暂无记忆记录</div>';
      bodyHtml = bar + list;
    } else if (activeTab === 'worker_llm') {
      const evs = [...(overview?.events || [])].reverse().slice(0, 20);
      bodyHtml = evs.length
        ? evs
            .map(
              (ev) => `<div class="pg-log ${ev.status === 'error' || ev.status === 'blocked' ? 'pg-log-err' : ''}">
                <div class="pg-log-head"><strong>#${ev.seq} [${esc(ev.time)}] ${esc(STATION_LABELS[ev.agent] || ev.agent)}</strong><span>${esc(STATUS_LABELS[ev.status] || ev.status)}</span></div>
                <div class="pg-a">${esc(cleanMd(ev.summary))}</div>
              </div>`,
            )
            .join('')
        : '<div class="pg-empty">暂无运行动态</div>';
    } else if (activeTab === 'servo_controller') {
      const st = overview?.servo?.status || {};
      const follow = overview?.servo?.follow_mode || 'idle';
      const choreo = Boolean(overview?.servo?.auto_choreography);
      const disServo = busyActions.has('servo') ? 'disabled' : '';
      const ctrlBar = `<div class="pg-servo-bar">
        <div class="pg-servo-info">当前朝向 <strong>${esc(st.angle ?? 90)}°</strong> · 人脸跟随：${follow === 'auto' ? '开启' : '关闭'} · 自动动作：${choreo ? '开启' : '关闭'}</div>
        <div class="pg-quick-row">
          <button type="button" class="button compact" data-pg-servo="150" ${disServo}>左 150°</button>
          <button type="button" class="button compact" data-pg-servo="120" ${disServo}>左 120°</button>
          <button type="button" class="button compact primary" data-pg-servo="90" ${disServo}>正中 90°</button>
          <button type="button" class="button compact" data-pg-servo="60" ${disServo}>右 60°</button>
          <button type="button" class="button compact" data-pg-servo="30" ${disServo}>右 30°</button>
          <button type="button" class="button compact" data-pg-action="toggle-follow" ${disServo}>${follow === 'auto' ? '关闭跟随' : '开启跟随'}</button>
          <button type="button" class="button compact" data-pg-action="toggle-choreo" ${disServo}>${choreo ? '关闭自动动作' : '开启自动动作'}</button>
        </div>
      </div>`;
      const traces = [...(overview?.servo?.trace || [])].reverse().slice(0, 12);
      const list = traces.length
        ? traces
            .map(
              (tr) => `<div class="pg-log ${tr.ok ? '' : 'pg-log-err'}">
                <div class="pg-log-head"><strong>#${tr.seq} [${esc(tr.time)}]</strong><span>${tr.ok ? `${tr.from_angle}° → ${tr.applied_angle}°` : `已拦截: ${esc(tr.error)}`}</span></div>
                <div class="pg-tools">${esc(tr.reason)}</div>
              </div>`,
            )
            .join('')
        : '<div class="pg-empty">暂无云台动作记录，连上设备后点上方角度即可测试。</div>';
      bodyHtml = ctrlBar + list;
    } else if (activeTab === 'scheduler') {
      const wks = (overview?.wakeups || []).filter((w) => w.status !== 'cancelled').slice(0, 10);
      const disWk = busyActions.has('test-wakeup') ? 'disabled' : '';
      const bar = `<div class="pg-quick-row">
        <button type="button" class="button compact primary" data-pg-action="test-wakeup" ${disWk}>${disWk ? '设定中…' : '30 秒后提醒汇报'}</button>
        <span class="pg-muted">更多定时提醒可在电脑端配置</span>
      </div>`;
      const list = wks.length
        ? wks
            .map(
              (w) => `<div class="pg-log">
                <div class="pg-log-head"><strong>${w.status === 'scheduled' ? `⏱️ ${w.remaining_s} 秒后` : esc(STATUS_LABELS[w.status] || w.status)}</strong><span>${esc(w.created_by)}</span></div>
                <div class="pg-a">${esc(w.goal)}</div>
                ${w.last_result ? `<div class="pg-tools">汇报：${esc(cleanMd(w.last_result))}</div>` : ''}
              </div>`,
            )
            .join('')
        : '<div class="pg-empty">暂无定时提醒</div>';
      bodyHtml = bar + list;
    }

    const tabNote = notesByTab[activeTab];
    const noteMarkup = tabNote
      ? `<div class="pg-note${tabNote.tone === 'error' ? ' pg-note-err' : ''}">${esc(tabNote.text)}</div>`
      : '';
    replace('#pg-back-body', noteMarkup + bodyHtml);
  }

  function render() {
    const front = $('#pg-front');
    const back = $('#pg-back');
    const flipBtn = $('#pg-flip-btn');
    const modelBtn = $('#pg-model-btn');
    const ipEl = $('#pg-board-ip');
    const offlineBanner = $('#pg-offline-banner');
    if (!front || !back) return;

    front.hidden = flipped;
    back.hidden = !flipped;
    if (offlineBanner) offlineBanner.hidden = apiOnline;
    if (flipBtn) flipBtn.textContent = flipped ? '返回总览' : '查看运行详情';
    if (ipEl) ipEl.textContent = apiOnline && overview?.board_ip ? overview.board_ip : '';

    const primary = overview?.models?.primary_chat_model || 'cloud_llm';
    if (modelBtn) {
      modelBtn.disabled = busyActions.has('model');
      modelBtn.textContent = busyActions.has('model')
        ? '切换中…'
        : primary === 'local_qwen'
          ? '模式: 本地轻量'
          : '模式: 云端模型';
      modelBtn.dataset.tier = primary;
    }

    if (!flipped) renderFront();
    else renderBack();
  }

  async function refresh() {
    try {
      const resp = await fetch('/api/agent/overview', {
        cache: 'no-store',
        signal: AbortSignal.timeout(4000),
      });
      if (!resp.ok) {
        apiOnline = false;
        runtimeBus?.setApiOnline(false);
        render();
        return false;
      }
      const data = await resp.json();
      if (data?.ok) {
        overview = data;
        apiOnline = true;
        runtimeBus?.setApiOnline(true);
        render();
        return true;
      }
      apiOnline = false;
      runtimeBus?.setApiOnline(false);
      render();
      return false;
    } catch {
      apiOnline = false;
      runtimeBus?.setApiOnline(false);
      render();
      return false;
    }
  }

  async function handleAction(target) {
    const openStation = target.dataset.pgOpen;
    if (openStation) {
      activeTab = openStation;
      flipped = true;
      render();
      return;
    }
    if (target.dataset.pgTab) {
      activeTab = target.dataset.pgTab;
      render();
      return;
    }
    if (target.dataset.pgServo !== undefined) {
      if (busyActions.has('servo')) return;
      const tab = 'servo_controller';
      const angle = Number(target.dataset.pgServo);
      if (!apiOnline) {
        const msg = offlineErrorMessage(`转向 ${angle}°`);
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      busyActions.add('servo');
      setNote(tab, `正在调整朝向到 ${angle}°…`);
      render();
      try {
        const res = await postJson('/api/agent/action', {
          type: 'servo',
          angle,
          force: true,
          reason: `触屏控制 ${angle}°`,
          actor: 'kiosk_touch',
        }, 8000);
        setNote(tab, res.ok ? `朝向已调整到 ${res.angle}°` : `朝向受限：${res.error || '操作未生效'}`, res.ok ? 'info' : 'error');
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '朝向控制请求失败', 'error');
      } finally {
        busyActions.delete('servo');
        render();
      }
      await refresh();
      return;
    }
    if (target.dataset.pgChat) {
      if (busyActions.has('chat')) return;
      const tab = activeTab;
      if (!apiOnline) {
        const msg = offlineErrorMessage('派发任务');
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      const text = target.dataset.pgChat;
      busyActions.add('chat');
      setNote(tab, `正在处理：${text.slice(0, 24)}…`);
      render();
      try {
        const res = await postJson('/api/agent/chat', { text, source: 'kiosk_playground', wait: true }, 45000);
        setNote(
          tab,
          res.ok
            ? `已完成（耗时 ${res.turn?.total_ms ?? 0}ms）`
            : `未能完成：${res.turn?.error || res.error || '请检查模型配置'}`,
          res.ok ? 'info' : 'error',
        );
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '请求失败，请确认设备在线', 'error');
      } finally {
        busyActions.delete('chat');
        render();
      }
      await refresh();
      return;
    }
    const act = target.dataset.pgAction;
    if (act === 'proactive-pulse') {
      if (busyActions.has('proactive-pulse')) return;
      const tab = activeTab;
      if (!apiOnline) {
        const msg = offlineErrorMessage('主动汇报');
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      busyActions.add('proactive-pulse');
      setNote(tab, '正在综合近期记忆与日程准备主动汇报…');
      render();
      try {
        const res = await postJson('/api/agent/proactive_pulse', {
          reason: 'kiosk_touch_report',
          force_speak: true,
          wait: true,
        }, 30000);
        setNote(
          tab,
          res.ok && res.reply ? `主动汇报：${cleanMd(res.reply).slice(0, 160)}` : `汇报未完成：${res.error || '请检查模型配置'}`,
          res.ok && res.reply ? 'info' : 'error',
        );
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '汇报请求失败', 'error');
      } finally {
        busyActions.delete('proactive-pulse');
        render();
      }
      await refresh();
    } else if (act === 'consolidate') {
      if (busyActions.has('consolidate')) return;
      const tab = 'memory_agent';
      if (!apiOnline) {
        const msg = offlineErrorMessage('整理记忆');
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      busyActions.add('consolidate');
      setNote(tab, '正在梳理并去重近期记忆（约需 15 秒）…');
      render();
      try {
        const res = await postJson('/api/memory/consolidate', { limit: 12 }, 30000);
        setNote(
          tab,
          res.ok
            ? `整理完成（回顾 ${res.reviewed_count} 条）：${cleanMd(res.memory?.summary || '').slice(0, 90)}`
            : `暂未整理：${res.error || '当前记忆条数不足'}`,
          res.ok ? 'info' : 'error',
        );
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '记忆整理请求失败', 'error');
      } finally {
        busyActions.delete('consolidate');
        render();
      }
      await refresh();
    } else if (act === 'toggle-follow') {
      const tab = 'servo_controller';
      if (!apiOnline) {
        const msg = offlineErrorMessage('切换人脸跟随');
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      const next = overview?.servo?.follow_mode !== 'auto';
      busyActions.add('servo');
      render();
      try {
        const res = await postJson('/api/agent/action', { type: 'face_follow', enabled: next }, 8000);
        setNote(tab, res.ok ? (next ? '已开启人脸跟随' : '已关闭人脸跟随') : (res.error || '切换失败'), res.ok ? 'info' : 'error');
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '切换失败', 'error');
      } finally {
        busyActions.delete('servo');
        render();
      }
      await refresh();
    } else if (act === 'toggle-choreo') {
      const tab = 'servo_controller';
      if (!apiOnline) {
        const msg = offlineErrorMessage('切换自动动作');
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      const next = !overview?.servo?.auto_choreography;
      busyActions.add('servo');
      render();
      try {
        const res = await postJson('/api/agent/models', { auto_servo_choreography: next }, 8000);
        setNote(tab, res.ok ? (next ? '已开启自动动作' : '已关闭自动动作') : (res.error || '切换失败'), res.ok ? 'info' : 'error');
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '切换失败', 'error');
      } finally {
        busyActions.delete('servo');
        render();
      }
      await refresh();
    } else if (act === 'test-wakeup') {
      if (busyActions.has('test-wakeup')) return;
      const tab = 'scheduler';
      if (!apiOnline) {
        const msg = offlineErrorMessage('设定定时提醒');
        setNote(tab, msg, 'error');
        onNotify?.(msg, 'warn');
        render();
        return;
      }
      busyActions.add('test-wakeup');
      setNote(tab, '正在设定 30 秒后定时提醒…');
      render();
      try {
        const res = await postJson('/api/agent/wakeups', {
          goal: '30 秒定时提醒：结合最新记忆与任务进展主动播报',
          after_seconds: 30,
          created_by: 'kiosk_touch',
        }, 8000);
        setNote(tab, res.ok ? '已设定 30 秒后定时提醒（倒计时已开始）' : `设定失败：${res.error || '请稍后重试'}`, res.ok ? 'info' : 'error');
      } catch (e) {
        setNote(tab, e instanceof Error ? e.message : '定时提醒请求失败', 'error');
      } finally {
        busyActions.delete('test-wakeup');
        render();
      }
      await refresh();
    }
  }

  function bind() {
    const panel = $('.pg-panel');
    if (panel) {
      panel.addEventListener('click', (event) => {
        const btn = event.target.closest('button');
        if (!btn || btn.disabled) return;
        if (btn.id === 'pg-flip-btn') {
          flipped = !flipped;
          render();
          return;
        }
        if (btn.id === 'pg-retry-btn') {
          void refresh().then((ok) => {
            onNotify?.(ok ? '已重新连接到设备主控服务' : '仍未检测到设备主控服务', ok ? 'info' : 'warn');
          });
          return;
        }
        if (btn.id === 'pg-pulse-btn') {
          flipped = true;
          activeTab = 'tasks';
          void handleAction({ dataset: { pgAction: 'proactive-pulse' } });
          return;
        }
        if (btn.id === 'pg-model-btn') {
          if (busyActions.has('model')) return;
          if (!apiOnline) {
            const msg = offlineErrorMessage('切换模型模式');
            setNote(activeTab, msg, 'error');
            onNotify?.(msg, 'warn');
            render();
            return;
          }
          const cur = overview?.models?.primary_chat_model || 'cloud_llm';
          const next = cur === 'local_qwen' ? 'cloud_llm' : 'local_qwen';
          busyActions.add('model');
          render();
          void postJson('/api/agent/models', { primary_chat_model: next }, 8000)
            .then((res) => {
              if (res?.ok) {
                if (overview?.models) overview.models.primary_chat_model = next;
                const label = next === 'cloud_llm' ? '云端模型' : '本地轻量模型';
                setNote(activeTab, `已切换至 ${label}`);
                onNotify?.(`已切换至 ${label}`, 'info');
              } else {
                const err = res?.error || '模型切换未生效';
                setNote(activeTab, err, 'error');
                onNotify?.(err, 'warn');
              }
            })
            .catch((e) => {
              const msg = e instanceof Error ? e.message : '切换失败，请确认设备在线';
              setNote(activeTab, msg, 'error');
              onNotify?.(msg, 'warn');
            })
            .finally(() => {
              busyActions.delete('model');
              render();
              void refresh();
            });
          return;
        }
        void handleAction(btn);
      });
    }
    render();
    void refresh();
    timer = setInterval(() => void refresh(), 3000);
  }

  return {
    bind,
    refresh,
    onEvent() {
      void refresh();
    },
    destroy() {
      if (timer) clearInterval(timer);
    },
  };
}
