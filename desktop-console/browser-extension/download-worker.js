importScripts("download-source.js");

const DOWNLOAD_KEY = "auraAiDownloads";
const DOWNLOAD_ENABLED = "auraAiDownloadsEnabled";
let downloadQueue = Promise.resolve();

async function downloadEnabled() {
  return (await chrome.storage.local.get(DOWNLOAD_ENABLED))[DOWNLOAD_ENABLED] === true &&
    await chrome.permissions.contains({ permissions: ["downloads"] });
}

async function observeDownload(id) {
  if (!await downloadEnabled()) return;
  const [item] = await chrome.downloads.search({ id });
  const record = AuraDownloadSource.classify(item);
  if (!record) return;
  const previous = (await chrome.storage.local.get(DOWNLOAD_KEY))[DOWNLOAD_KEY] || [];
  const records = [record, ...previous.filter(old => old.id !== record.id)].slice(0, 200);
  await chrome.storage.local.set({ [DOWNLOAD_KEY]: records });
}

function queueDownload(id) {
  downloadQueue = downloadQueue.catch(() => {}).then(() => observeDownload(id));
  return downloadQueue;
}

function bindDownloadListener() {
  if (!chrome.downloads?.onChanged) return;
  if (!chrome.downloads.onChanged.hasListener(onDownloadChanged))
    chrome.downloads.onChanged.addListener(onDownloadChanged);
}
function onDownloadChanged(delta) {
  if (delta.state?.current === "complete")
    void queueDownload(delta.id).catch(error => console.warn("AURA download tracking:", error.message));
}
bindDownloadListener();
chrome.permissions.onAdded.addListener(bindDownloadListener);
chrome.permissions.onRemoved.addListener(removed => {
  if (removed.permissions?.includes("downloads"))
    void chrome.storage.local.set({ [DOWNLOAD_ENABLED]: false });
});

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  // These controls are only callable by the extension's own popup, never a website.
  if (sender.tab || sender.id !== chrome.runtime.id || !sender.url?.startsWith(chrome.runtime.getURL("popup.html")))
    return false;
  if (!["download_status", "download_toggle", "download_show", "download_clear"].includes(message?.type))
    return false;
  (async () => {
    if (message.type === "download_toggle") {
      if (message.enabled && !await chrome.permissions.contains({ permissions: ["downloads"] }))
        throw new Error("尚未授予下载访问权限");
      await chrome.storage.local.set({ [DOWNLOAD_ENABLED]: message.enabled === true });
      bindDownloadListener();
    }
    if (message.type === "download_clear")
      await chrome.storage.local.remove(DOWNLOAD_KEY);
    const records = (await chrome.storage.local.get(DOWNLOAD_KEY))[DOWNLOAD_KEY] || [];
    if (message.type === "download_show") {
      if (!await downloadEnabled()) throw new Error("请先开启文件发现");
      if (!records.some(record => record.id === message.id)) throw new Error("下载记录不存在");
      const [item] = await chrome.downloads.search({ id: message.id });
      if (!AuraDownloadSource.classify(item)) throw new Error("文件已移动、删除或来源无法识别");
      await chrome.downloads.show(message.id);
    }
    return { ok: true, enabled: await downloadEnabled(), records };
  })().then(reply).catch(error => reply({ ok: false, error: error.message }));
  return true;
});
