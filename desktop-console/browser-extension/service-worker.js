importScripts("download-worker.js", "content/archive-dom.js");

const SW_VERSION = "0.4.6";
const NATIVE_HOST = "com.aura.desktop";
const MAX_BATCH_BYTES = 700_000;
const SUPPORTED_PROVIDERS = new Set(["chatgpt", "claude", "deepseek", "gemini"]);

function utf8Size(value) {
  return new TextEncoder().encode(JSON.stringify(value)).length;
}

function splitMessages(base, messages) {
  const batches = [];
  let current = [];
  for (const message of messages) {
    const candidate = [...current, message];
    const probe = { ...base, messages: candidate, complete: false, commitPartial: false };
    if (current.length >= 64 || (current.length > 0 && utf8Size(probe) > MAX_BATCH_BYTES)) {
      batches.push(current);
      current = [message];
    } else {
      current = candidate;
    }
    if (utf8Size({ ...base, messages: current, complete: false, commitPartial: false }) > MAX_BATCH_BYTES) {
      throw new Error("单条消息过大，超过浏览器原生消息通道限制。");
    }
  }
  if (current.length) batches.push(current);
  return batches;
}

// Reuse one native process during a batch. Closing the idle port lets MV3 suspend normally.
let channel, idle;
const inFlight = new Map();
function sendNative(request) {
  if (!channel) {
    const port = chrome.runtime.connectNative(NATIVE_HOST);
    channel = port;
    port.onMessage.addListener((response) => {
      const pending = inFlight.get(response.requestId);
      if (!pending) return;
      inFlight.delete(response.requestId);
      clearTimeout(pending.timer);
      if (response.ok) pending.resolve(response);
      else pending.reject(Error(response.error?.message || "AURA 本地归档失败"));
      if (!inFlight.size)
        idle = setTimeout(() => {
          if (channel === port) {
            channel = null;
            port.disconnect();
          }
        }, 20000);
    });
    port.onDisconnect.addListener(() => {
      const message = chrome.runtime.lastError?.message || "Native Host 已断开";
      if (channel !== port) return;
      channel = null;
      for (const pending of inFlight.values()) {
        clearTimeout(pending.timer);
        pending.reject(Error(message));
      }
      inFlight.clear();
    });
  }
  clearTimeout(idle);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      inFlight.delete(request.requestId);
      if (!inFlight.size && channel) {
        channel.disconnect();
        channel = null;
      }
      reject(Error("AURA 本地连接超时，请确认桌面控制台已启动"));
    }, 90000);
    inFlight.set(request.requestId, { resolve, reject, timer });
    try {
      channel.postMessage(request);
    } catch (e) {
      clearTimeout(timer);
      inFlight.delete(request.requestId);
      reject(e);
    }
  });
}

const delay = (ms) => new Promise((r) => setTimeout(r, ms));
const taskKey = "archiveJob";
let running = false,
  active;
async function native(type, fields) {
  const res = await sendNative({ requestId: crypto.randomUUID(), type, ...fields });
  return res.data;
}
async function ready() {
  const ping = await sendNative({ requestId: crypto.randomUUID(), type: "ping" });
  if (ping.protocolVersion !== 2) throw Error("请先安装支持 V2 的 AURA Native Host");
}
async function storePage(payload, account) {
  if (
    !payload?.ok ||
    !SUPPORTED_PROVIDERS.has(payload.provider) ||
    !payload.messages.length ||
    payload.isStreaming
  )
    throw Error("会话未就绪");
  const { provider, externalId, url, capturedAt } = payload;
  const base = {
    provider,
    externalId,
    url,
    capturedAt,
    title: [...payload.title].slice(0, 125).join(""),
    parserVersion: payload.adapterVersion,
    generation: crypto.randomUUID(),
    expectedMessageCount: payload.messages.length,
    complete: false,
    completeSourceVerified: false,
  };
  await ready();
  const groups = splitMessages(base, payload.messages);
  let record;
  for (let i = 0; i < groups.length; i++) {
    const nodes = Object.create(null);
    const messages = groups[i].map(({ parent, active, assets, ...m }) => {
      nodes[m.externalId] = { parent, active, assets };
      return m;
    });
    const data = await native("archive_batch", {
      account,
      capture: { ...base, messages, commitPartial: i === groups.length - 1 },
      meta: { nodes, continuous: payload.continuous === true },
    });
    record = data.record;
  }
  await chrome.storage.local.set({
    lastCapture: {
      title: record.title,
      provider,
      capturedAt: record.capturedAt,
      messageCount: record.itemCount,
      recordId: record.id,
      status: record.status,
    },
  });
  return record;
}
async function tell(tabId, type, extra = {}) {
  const answer = await chrome.tabs.sendMessage(tabId, { type, ...extra });
  if (!answer?.ok) throw Error(answer?.error || "页面没有响应");
  return answer.data;
}
async function current() {
  return active || (await chrome.storage.local.get(taskKey))[taskKey];
}
async function checkpoint(job, entries = [], resume = false) {
  await chrome.storage.local.set({ [taskKey]: job });
  const { id, provider, account, state, directory, reason } = job;
  const data = await native("sync_job", {
    job: { id, provider, account, state, directory, reason, entries, resume },
  });
  if (job.state === "running" && data.state === "paused") {
    job.state = "paused";
    await chrome.storage.local.set({ [taskKey]: job });
    if (job.tab) await tell(job.tab, "stop_collect").catch(() => {});
  }
}
async function navigate(job, url) {
  if (job.state !== "running") throw Error("已暂停");
  const existing = job.tab && (await chrome.tabs.get(job.tab).catch(() => null));
  if (
    existing &&
    !existing.active &&
    existing.url?.startsWith(job.origin + "/") &&
    existing.url.split(/[?#]/)[0] === job.lastUrl
  ) {
    await chrome.tabs.update(job.tab, { url });
  } else {
    job.tab = (await chrome.tabs.create({ url: "about:blank", active: false })).id;
    await delay(350);
    if (job.state !== "running") throw Error("已暂停");
    await chrome.tabs.update(job.tab, { url });
  }
  job.lastUrl = url;
  await chrome.storage.local.set({ [taskKey]: job });
  for (let i = 0; i < 60; i++) {
    await delay(550);
    if (job.state !== "running") throw Error("已暂停");
    const tab = await chrome.tabs.get(job.tab);
    if (tab.status !== "complete") continue;
    if (!tab.url?.startsWith(job.origin + "/") || /\/(auth|login)\//.test(tab.url))
      throw Error("登录失效，请重新登录");
    const info = await tell(job.tab, "identify", { owned: true }).catch(() => null);
    if (!info || info.provider !== job.provider) continue;
    if (job.identity && job.identity !== info.identity) {
      if (i < 12) continue;
      throw Error("账号标识变化，请核对登录状态");
    }
    await delay(900);
    return job.tab;
  }
  throw Error("页面加载超时");
}
async function execute(job) {
  if (running) return;
  running = true;
  active = job;
  const heartbeat = setInterval(() => {
    if (job.state === "running") checkpoint(job).catch(() => {});
  }, 15000);
  try {
    await ready();
    await checkpoint(job, [], job.resuming === true);
    delete job.resuming;
    while (job.sections.length && job.state === "running") {
      const url = job.sections[0];
      const tab = await navigate(job, url);
      const data = await tell(tab, "discover", { account: job.account, identity: job.identity });
      const known = new Set(job.entries.map((x) => x.id));
      const fresh = data.entries.filter(
        (e) => !known.has(e.id) && AuraArchiveDOM.entry(e.url, job.origin)?.id === e.id,
      );
      if (url === job.start)
        job.sections.push(...data.sections.filter((s) => s !== url && s.startsWith(job.origin + "/g/")));
      for (let i = 0; i < fresh.length; i += 250) {
        const batch = fresh.slice(i, i + 250);
        await checkpoint(job, batch);
        job.entries.push(...batch.map(({ title, ...e }) => e));
      }
      if (job.state !== "running") break;
      job.sections.shift();
      job.directory = "partial";
      await checkpoint(job);
    }
    if (!job.entries.length) throw Error("未识别到历史会话，请展开目录后重试");
    for (const entry of job.entries) {
      if (job.state !== "running") break;
      if (entry.state === "done" || entry.state === "failed") continue;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const tab = await navigate(job, entry.url);
          await tell(tab, "collect", { externalId: entry.id, identity: job.identity, account: job.account });
          entry.state = "done";
          delete entry.reason;
          break;
        } catch (e) {
          if (job.state !== "running" || /登录|账号|5 GB|本地连接|Native Host|已暂停/.test(e.message))
            throw e;
          if (attempt === 0) {
            await delay(1800);
            continue;
          }
          entry.state = "failed";
          entry.reason = e.message;
        }
      }
      await checkpoint(job, [entry]);
      if (
        job.entries
          .filter((e) => e.state !== "pending")
          .slice(-3)
          .filter((e) => e.state === "failed").length === 3
      )
        throw Error("连续三次失败，请检查网页状态");
    }
    if (job.state === "running") job.state = "finished";
  } catch (e) {
    if (job.state === "running") {
      job.state = "paused";
      job.reason = e.message;
    }
  } finally {
    clearInterval(heartbeat);
    const tab = job.tab && (await chrome.tabs.get(job.tab).catch(() => null));
    if (tab && !tab.active && tab.url?.split(/[?#]/)[0] === job.lastUrl)
      await chrome.tabs.remove(job.tab).catch(() => {});
    delete job.tab;
    await checkpoint(job).catch(() => {});
    running = false;
    active = null;
  }
}
async function control(m) {
  const job = await current();
  if (m.action === "status") {
    if (!job) return null;
    return {
      state: job.state,
      provider: job.provider,
      account: job.account,
      reason: job.reason,
      total: job.entries.length,
      done: job.entries.filter((e) => e.state === "done").length,
      failed: job.entries.filter((e) => e.state === "failed").length,
    };
  }
  if (["pause", "cancel"].includes(m.action)) {
    if (!job) return;
    job.state = m.action === "pause" ? "paused" : "cancelled";
    if (job.tab) await tell(job.tab, "stop_collect").catch(() => {});
    if (m.action === "cancel") {
      job.entries = [];
      job.sections = [];
    }
    await checkpoint(job);
    return;
  }
  if (running) throw Error("已有任务，请先暂停或等待结束");
  if (m.action === "resume") {
    if (!job || job.state === "cancelled") throw Error("没有可恢复任务");
    const tab = await chrome.tabs.get(m.tab);
    if (!tab.url?.startsWith(job.origin + "/")) throw Error("请先打开任务对应的网站并确认账号");
    const actual = await tell(m.tab, "identify");
    if (m.account !== job.account || (job.identity && job.identity !== actual.identity))
      throw Error("请使用原账号恢复同步");
    job.reason = null;
    job.state = "running";
    job.resuming = true;
    for (const entry of job.entries) if (entry.state === "failed") entry.state = "pending";
    void execute(job);
    return;
  }
  if (job && ["paused", "running"].includes(job.state)) throw Error("请先恢复或取消已有任务");
  const tab = await chrome.tabs.get(m.tab);
  const origin = new URL(tab.url).origin;
  const provider = AuraArchiveDOM.site(origin);
  if (!provider || tab.incognito) throw Error("请打开受支持的普通浏览器窗口");
  const info = await tell(m.tab, "identify");
  const start = tab.url.split(/[?#]/)[0];
  await ready();
  void execute({
    id: crypto.randomUUID(),
    provider,
    origin,
    account: m.account,
    identity: info.identity,
    start,
    sections: [start],
    entries: [],
    directory: "unknown",
    state: "running",
  });
}
async function fetchAndStoreAsset(req, senderOrigin) {
  const { record, message, key, transfer, url, kind, name } = req || {};
  const target = new URL(url);
  if (target.protocol !== "https:" || !AuraArchiveDOM.isAllowedAssetUrl(target, senderOrigin, kind)) {
    throw Error("附件域名未授权(" + target.hostname + ")");
  }
  const response = await fetch(target, {
    credentials: target.origin === senderOrigin ? "include" : "omit",
    redirect: "follow",
    signal: AbortSignal.timeout(90000),
  });
  if (response.url) {
    const finalUrl = new URL(response.url);
    if (!AuraArchiveDOM.isAllowedAssetUrl(finalUrl, senderOrigin, kind)) {
      throw Error("附件重定向域名未授权(" + finalUrl.hostname + ")");
    }
  }
  const mime = response.headers.get("content-type") || "";
  if (
    !response.ok ||
    !response.body ||
    /text\/html/i.test(mime) ||
    (kind === "image" && (!/^image\//i.test(mime) || (/^image\/svg\+xml/i.test(mime) && !/\.svg$/i.test(name || ""))))
  ) {
    throw Error("未获取原文件");
  }
  const reader = response.body.getReader();
  const buffer = new Uint8Array(384 * 1024);
  let size = 0,
    index = 0,
    offset = 0;
  async function flush(last) {
    let raw = "";
    for (let i = 0; i < offset; i += 8192) {
      raw += String.fromCharCode(...buffer.subarray(i, Math.min(i + 8192, offset)));
    }
    const res = await native("asset_chunk", {
      request: { record, message, key, transfer, op: "write", data: btoa(raw), index: index++, size, last, mime },
    });
    offset = 0;
    return res;
  }
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    for (let pos = 0; pos < value.length; ) {
      if (offset === buffer.length) await flush(false);
      const n = Math.min(buffer.length - offset, value.length - pos);
      buffer.set(value.subarray(pos, pos + n), offset);
      pos += n;
      offset += n;
      size += n;
    }
  }
  const declared = Number(response.headers.get("content-length"));
  if (!size || (declared > 0 && !response.headers.get("content-encoding") && declared !== size)) {
    throw Error("附件传输不完整");
  }
  return await flush(true);
}

let badgeResetTimer = null;
function updateBadge(tabId, state, text) {
  if (!chrome.action?.setBadgeText) return;
  clearTimeout(badgeResetTimer);
  const colors = { syncing: "#2563eb", ok: "#16a34a", error: "#dc2626" };
  const target = typeof tabId === "number" ? { tabId } : {};
  chrome.action.setBadgeBackgroundColor({ ...target, color: colors[state] || "#475569" }).catch(() => {});
  chrome.action.setBadgeText({ ...target, text: text || "" }).catch(() => {});
  if (state === "ok") {
    badgeResetTimer = setTimeout(() => {
      chrome.action.setBadgeText({ ...target, text: "" }).catch(() => {});
    }, 5000);
  }
}

chrome.runtime.onMessage.addListener((m, sender, reply) => {
  if (
    !["native_ping", "archive_page", "archive_chunk", "archive_fetch_asset", "archive_control", "archive_badge"].includes(
      m?.type,
    )
  )
    return false;
  (async () => {
    if (sender.id !== chrome.runtime.id) throw Error("来源无效");
    if (m.type === "archive_badge") {
      updateBadge(sender.tab?.id, m.state, m.text);
      return { ok: true };
    }
    if (m.type === "native_ping") {
      await ready();
      return { swVersion: SW_VERSION };
    }
    if (m.type === "archive_control") {
      if (sender.tab || sender.url !== chrome.runtime.getURL("popup.html")) throw Error("请从插件启动");
      return control(m);
    }
    let senderUrl = sender.tab?.url || sender.url;
    if (sender.tab?.id) {
      const liveTab = await chrome.tabs.get(sender.tab.id).catch(() => null);
      if (liveTab?.url) senderUrl = liveTab.url;
    }
    if (!sender.tab || sender.tab.incognito || !AuraArchiveDOM.site(senderUrl))
      throw Error("未授权的页面来源");
    if (m.type === "archive_chunk") return native("asset_chunk", { request: m.request });
    if (m.type === "archive_fetch_asset") {
      return fetchAndStoreAsset(m.request, new URL(senderUrl).origin);
    }
    const payloadEntry = AuraArchiveDOM.entry(m.payload?.url, new URL(senderUrl).origin);
    if (!payloadEntry || payloadEntry.id !== m.payload?.externalId) {
      throw Error("对话链接与来源不匹配");
    }
    return storePage(m.payload, m.account);
  })()
    .then((data) => reply({ ok: true, data }))
    .catch((e) => reply({ ok: false, error: e.message }));
  return true;
});
async function recover() {
  const job = await current();
  if (!running && job?.state === "running") {
    // After a restart tab IDs may refer to a different page.
    delete job.tab;
    if (!job.identity) {
      job.state = "paused";
      job.reason = "请核对当前账号后继续";
      await checkpoint(job);
      return;
    }
    void execute(job);
  }
}
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "aura-recover") void recover();
});
chrome.runtime.onStartup.addListener(recover);
chrome.alarms.create("aura-recover", { periodInMinutes: 1 });
