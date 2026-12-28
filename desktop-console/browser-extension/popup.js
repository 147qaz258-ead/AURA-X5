const EXPECTED_EXTENSION_VERSION = "0.4.6";
const AUTO_RELOAD_MODE = new URLSearchParams(location.search).get("auto_reload") === "1";

const byId = (id) => document.getElementById(id);
const AUTO_KEY = "auraAutoArchiveEnabled";
const PROVIDER_NAMES = { chatgpt: "ChatGPT", claude: "Claude", deepseek: "DeepSeek", gemini: "Gemini" };
let activeTabId = null;
let pageSnapshot = null;
let capturing = false;

function showResult(message, tone = "success") {
  const normalizedTone = tone === true ? "error" : tone === false ? "success" : tone;
  const target = byId("result");
  const icon = byId("result-icon");
  const text = byId("result-text");
  if (!message) {
    target.hidden = true;
    return;
  }
  target.hidden = false;
  target.className = "feedback-banner " + normalizedTone;
  icon.textContent = normalizedTone === "error" ? "!" : normalizedTone === "info" ? "…" : "✓";
  text.textContent = message;
}
window.auraShowFeedback = showResult;

function setCaptureDetail(message, tone = "info") {
  const el = byId("capture-detail");
  if (!message) {
    el.hidden = true;
    return;
  }
  el.hidden = false;
  el.className = "inline-status" + (tone === "info" ? "" : " " + tone);
  el.textContent = message;
}

function setConnectionBadge(state, text) {
  byId("connection-badge").className = "conn-badge " + state;
  byId("connection-text").textContent = text;
}

async function checkDesktopConnection(showToast = false) {
  setConnectionBadge("checking", "检测桌面端…");
  if (showToast) showResult("正在握手 AURA 桌面端本地服务…", "info");
  const started = performance.now();
  try {
    const response = await chrome.runtime.sendMessage({ type: "native_ping" });
    const ms = Math.max(1, Math.round(performance.now() - started));
    if (response?.ok) {
      if (response.data?.swVersion !== EXPECTED_EXTENSION_VERSION) {
        setConnectionBadge("checking", "正在升级插件…");
        showResult("检测到新版后台服务，正在自动刷新扩展…", "info");
        chrome.runtime.reload();
        return false;
      }
      if (AUTO_RELOAD_MODE) {
        window.close();
        return true;
      }
      setConnectionBadge("ok", "桌面端已连接");
      if (showToast) showResult(`AURA 桌面端连接正常（协议 V2 · 耗时 ${ms} ms）`, "success");
      return true;
    }
    const reason = response?.error || "连接失败";
    setConnectionBadge("error", "桌面端未连接");
    if (showToast) showResult(`桌面端连接失败：${reason}`, "error");
    return false;
  } catch (error) {
    setConnectionBadge("error", "桌面端未连接");
    if (showToast) showResult(`桌面端连接异常：${error.message || error}`, "error");
    return false;
  }
}

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) throw new Error("无法识别当前浏览器标签页。");
  activeTabId = tab.id;
  return tab;
}

async function resolveAccountOptions() {
  const info = await chrome.tabs.sendMessage(activeTabId, { type: "identify" });
  if (!info?.ok) throw Error("页面未响应，请按 F5 刷新当前 AI 网站后重试。");
  const { identity, provider } = info.data;
  const custom = byId("account").value.trim();
  const account = custom || (identity ? provider + "-" + identity.slice(0, 8) : "auto-" + provider);
  if (custom) {
    await chrome.storage.local.set({ ["account:" + provider]: custom });
  }
  return { account, identity };
}

async function refreshPageStatus() {
  const tab = await getActiveTab();
  try {
    pageSnapshot = await chrome.tabs.sendMessage(tab.id, { type: "get_status" });
  } catch {
    pageSnapshot = {
      ok: false,
      message: "更新扩展后请按 F5 刷新当前 AI 对话页，之后即可全自动同步。",
    };
  }
  const providerName = PROVIDER_NAMES[pageSnapshot.provider] || "AI 网站";
  const pill = byId("page-pill");
  if (pageSnapshot.ok) {
    byId("conversation-title").textContent = pageSnapshot.title;
    byId("page-status").textContent = pageSnapshot.busy
      ? `正在自动滚动读取 ${providerName} 完整历史并同步至桌面端…`
      : pageSnapshot.isStreaming
        ? `${providerName} 正在生成回复，结束后将自动同步至桌面端…`
        : `已识别 ${providerName} 对话 · 浏览或新回复将自动写入桌面端`;
    byId("conversation-meta").textContent = pageSnapshot.busy
      ? `后台同步中 · ${pageSnapshot.externalId}`
      : `当前视口 ${pageSnapshot.messages.length} 条 · ${pageSnapshot.externalId}`;
    pill.className = pageSnapshot.busy || pageSnapshot.isStreaming ? "pill running" : "pill ok";
    pill.textContent = pageSnapshot.busy ? "同步中" : pageSnapshot.isStreaming ? "生成中" : "自动监控";
  } else {
    byId("conversation-title").textContent = "未在 AI 对话页";
    byId("page-status").textContent = pageSnapshot.message || "打开 ChatGPT、DeepSeek、Gemini 或 Claude 对话后自动同步";
    byId("conversation-meta").textContent = "";
    pill.className = "pill idle";
    pill.textContent = "待机";
  }
  if (!capturing) {
    byId("capture").disabled = !pageSnapshot.ok || pageSnapshot.messages.length === 0 || pageSnapshot.isStreaming;
  }
}

async function loadRecentCaptures() {
  const { recentCaptures, lastCapture } = await chrome.storage.local.get(["recentCaptures", "lastCapture"]);
  const list = Array.isArray(recentCaptures) && recentCaptures.length
    ? recentCaptures
    : lastCapture
      ? [lastCapture]
      : [];
  const container = byId("recent-list");
  byId("recent-count").textContent = list.length ? `近 ${list.length} 条` : "";
  if (!list.length) {
    container.innerHTML = '<div class="muted">尚无同步记录；打开任意 AI 对话后会自动出现在这里。</div>';
    return;
  }
  container.replaceChildren();
  for (const item of list.slice(0, 4)) {
    const row = document.createElement("div");
    row.className = "recent-item";
    const title = document.createElement("strong");
    title.textContent = `✓ ${item.title || "未命名对话"}`;
    const meta = document.createElement("small");
    const provider = PROVIDER_NAMES[item.provider] || item.provider || "";
    const assets = item.assetsTotal > 0 ? ` · 附件 ${item.assetsSaved ?? 0}/${item.assetsTotal}` : "";
    const when = item.capturedAt ? new Date(item.capturedAt).toLocaleTimeString() : "";
    meta.textContent = `${provider} · ${item.messageCount ?? 0} 条消息${assets} · ${when}`;
    row.append(title, meta);
    container.append(row);
  }
}

function renderCaptureActivity(activity) {
  if (!activity) return;
  if (Date.now() - (activity.updatedAt || 0) > 5 * 60 * 1000 && activity.state !== "running") return;
  if (activity.state === "running") {
    capturing = true;
    byId("capture").disabled = true;
    byId("capture").textContent = activity.buttonText || "正在同步到桌面端…";
    setCaptureDetail(activity.detail || "正在同步…", "info");
  } else if (activity.state === "done") {
    capturing = false;
    byId("capture").disabled = !pageSnapshot?.ok || pageSnapshot?.isStreaming;
    byId("capture").textContent = "深度滚屏补全当前长对话（可选）";
    setCaptureDetail(activity.detail, "success");
  } else if (activity.state === "error") {
    capturing = false;
    byId("capture").disabled = !pageSnapshot?.ok || pageSnapshot?.isStreaming;
    byId("capture").textContent = "深度滚屏补全当前长对话（可选）";
    setCaptureDetail(activity.detail, "error");
  }
}

async function control(action, extra = {}) {
  const r = await chrome.runtime.sendMessage({ type: "archive_control", action, tab: activeTabId, ...extra });
  if (!r?.ok) throw Error(r?.error || "控制指令失败");
  return r.data;
}

async function progress() {
  const s = await control("status");
  byId("pause").disabled = s?.state !== "running";
  byId("resume").disabled = !(s?.state === "paused" || (s?.state === "finished" && s.failed));
  byId("cancel").disabled = !s || !["paused", "running"].includes(s.state);
  byId("start").disabled = !!s && ["paused", "running"].includes(s.state);
  const badge = byId("job-badge");
  const bar = byId("job-progress-bar");
  if (!s) {
    badge.className = "pill idle";
    badge.textContent = "未开始";
    bar.hidden = true;
    byId("progress").textContent = "尚未开始";
    return;
  }
  const labels = { paused: "已暂停", running: "同步中", finished: "已完成", cancelled: "已取消" };
  badge.className = "pill " + (s.state === "cancelled" ? "idle" : s.state);
  badge.textContent = labels[s.state] || s.state;
  if (s.total > 0) {
    bar.hidden = false;
    bar.max = s.total;
    bar.value = s.done;
  } else {
    bar.hidden = true;
  }
  byId("progress").textContent = [
    PROVIDER_NAMES[s.provider] || s.provider,
    s.account,
    labels[s.state],
    `${s.done} / ${s.total} 已写入桌面端`,
    s.failed ? `${s.failed} 失败` : "",
    s.reason,
  ]
    .filter(Boolean)
    .join(" · ");
}

byId("auto-archive").addEventListener("change", async (event) => {
  const enabled = event.target.checked;
  await chrome.storage.local.set({ [AUTO_KEY]: enabled });
  byId("auto-status-hint").textContent = enabled
    ? "打开对话或 AI 回复完成后自动加密写入桌面端，无需手动操作"
    : "已暂停全自动收录；重新开启后将自动同步新对话";
  showResult(enabled ? "已开启全自动静默归档。" : "已暂停全自动归档。", enabled ? "success" : "info");
});

byId("account").addEventListener("change", async () => {
  if (!pageSnapshot?.provider) return;
  const val = byId("account").value.trim();
  const key = "account:" + pageSnapshot.provider;
  if (val) {
    await chrome.storage.local.set({ [key]: val });
    showResult(`已保存自定义账号标识「${val}」。`, "success");
  } else {
    await chrome.storage.local.remove(key);
    showResult("已恢复全自动账号识别模式。", "info");
  }
});

const ACTION_FEEDBACK = {
  start: { busy: "正在启动全站同步…", done: "已启动全站历史自动同步。" },
  pause: { busy: "正在暂停…", done: "已暂停历史同步。" },
  resume: { busy: "正在恢复…", done: "已恢复历史同步。" },
  cancel: { busy: "正在取消…", done: "已取消历史同步。" },
};
for (const action of ["start", "pause", "resume", "cancel"]) {
  const button = byId(action);
  const defaultLabel = button.textContent;
  button.onclick = async () => {
    const meta = ACTION_FEEDBACK[action];
    button.disabled = true;
    button.textContent = meta.busy;
    showResult(meta.busy, "info");
    try {
      const extra = ["start", "resume"].includes(action) ? await resolveAccountOptions() : {};
      await control(action, extra);
      showResult(meta.done, "success");
      await progress();
    } catch (e) {
      showResult(e.message || "操作失败", "error");
    } finally {
      button.textContent = defaultLabel;
      await progress().catch(() => {});
    }
  };
}

byId("capture").onclick = async () => {
  const btn = byId("capture");
  capturing = true;
  btn.disabled = true;
  btn.textContent = "正在深度滚屏补全…";
  showResult("正在自动滚屏读取完整历史和附件并写入桌面端…", "info");
  setCaptureDetail("正在滚动加载完整历史与附件…", "info");
  try {
    const options = await resolveAccountOptions();
    const ok = await checkDesktopConnection(false);
    if (!ok) throw Error("AURA 桌面端未响应，请确认桌面控制台已启动。");
    const result = await chrome.tabs.sendMessage(activeTabId, {
      type: "collect",
      externalId: pageSnapshot.externalId,
      ...options,
    });
    if (!result?.ok) throw Error(result?.error || "深度补全未完成");
    const data = result.data || {};
    const count = data.itemCount ?? 0;
    const assetText = data.assetsTotal > 0 ? `，附件 ${data.assetsSaved}/${data.assetsTotal}` : "";
    const msg = `桌面端已入库：「${data.title || pageSnapshot.title}」共 ${count} 条消息${assetText}。`;
    showResult(msg, "success");
    setCaptureDetail("✓ " + msg, "success");
    const entry = {
      title: data.title || pageSnapshot.title,
      provider: pageSnapshot.provider,
      externalId: pageSnapshot.externalId,
      account: options.account,
      capturedAt: data.capturedAt || new Date().toISOString(),
      messageCount: count,
      assetsTotal: data.assetsTotal || 0,
      assetsSaved: data.assetsSaved || 0,
      recordId: data.id,
    };
    const prev = (await chrome.storage.local.get("recentCaptures")).recentCaptures || [];
    const recentCaptures = [
      entry,
      ...prev.filter((r) => !(r.provider === entry.provider && r.externalId === entry.externalId)),
    ].slice(0, 8);
    await chrome.storage.local.set({ lastCapture: entry, recentCaptures });
    await loadRecentCaptures();
  } catch (e) {
    showResult(e.message || "深度补全失败", "error");
    setCaptureDetail("✗ " + (e.message || "深度补全失败"), "error");
  } finally {
    capturing = false;
    btn.textContent = "深度滚屏补全当前长对话（可选）";
    btn.disabled = !pageSnapshot?.ok || pageSnapshot?.messages?.length === 0 || pageSnapshot?.isStreaming;
  }
};

byId("connection-badge").addEventListener("click", () => void checkDesktopConnection(true));

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local") return;
  if (changes.captureActivity?.newValue) renderCaptureActivity(changes.captureActivity.newValue);
  if (changes.recentCaptures?.newValue || changes.lastCapture?.newValue) void loadRecentCaptures();
});

async function init() {
  const connected = await checkDesktopConnection(false);
  if (AUTO_RELOAD_MODE && !connected) return;
  await refreshPageStatus();
  const keys = [AUTO_KEY, "captureActivity"];
  if (pageSnapshot?.provider) keys.push("account:" + pageSnapshot.provider);
  const stored = await chrome.storage.local.get(keys);
  const autoOn = stored[AUTO_KEY] !== false;
  byId("auto-archive").checked = autoOn;
  byId("auto-status-hint").textContent = autoOn
    ? "打开对话或 AI 回复完成后自动加密写入桌面端，无需手动操作"
    : "已暂停全自动收录；重新开启后将自动同步新对话";
  if (pageSnapshot?.provider) byId("account").value = stored["account:" + pageSnapshot.provider] || "";
  if (stored.captureActivity) renderCaptureActivity(stored.captureActivity);
  await Promise.all([progress(), loadRecentCaptures()]);
  setInterval(() => progress().catch(() => {}), 2000);
}
init().catch((e) => showResult(e.message, "error"));
