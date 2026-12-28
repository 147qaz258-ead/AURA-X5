(function () {
  const get = id => document.getElementById(id);
  const send = (type, rest = {}) => chrome.runtime.sendMessage({ type, ...rest });
  const status = get("download-status");
  function render(response) {
    if (!response?.ok) throw new Error(response?.error || "文件发现服务未连接");
    get("download-enabled").checked = response.enabled;
    const list = get("download-list");
    list.replaceChildren();
    status.textContent = response.enabled
      ? "正在监听新完成的 AI 网站下载（只记录来源和文件信息）"
      : "未开启；开启后仅记录可识别 AI 网站的新下载";
    for (const record of response.records.slice(0, 10)) {
      const row = document.createElement("div");
      row.className = "download-item";
      const title = document.createElement("strong");
      title.textContent = record.name;
      const meta = document.createElement("small");
      meta.textContent = record.provider + " · " +
        (record.bytes === null ? "大小未知" : Math.max(1, Math.ceil(record.bytes / 1024)) + " KB");
      const show = document.createElement("button");
      show.className = "secondary";
      show.textContent = "定位原文件";
      show.disabled = !response.enabled;
      show.addEventListener("click", () => send("download_show", { id: record.id }).then(render).catch(fail));
      row.append(title, meta, show);
      list.append(row);
    }
    if (!response.records.length) list.textContent = "尚无已发现的文件";
  }
  function fail(error) {
    status.textContent = error.message;
    window.auraShowFeedback?.(error.message, "error");
  }
  get("download-enabled").addEventListener("change", async event => {
    const enabled = event.target.checked;
    try {
      if (enabled && !await chrome.permissions.request({ permissions: ["downloads"] })) {
        event.target.checked = false;
        status.textContent = "未授予下载访问权限";
        window.auraShowFeedback?.("未授予浏览器下载权限，未开启文件发现。", "error");
        return;
      }
      render(await send("download_toggle", { enabled }));
      window.auraShowFeedback?.(enabled ? "已开启 AI 网站下载文件发现。" : "已关闭下载文件发现。", "success");
    } catch (error) { event.target.checked = !enabled; fail(error); }
  });
  get("download-clear").addEventListener("click", async () => {
    try {
      render(await send("download_clear"));
      window.auraShowFeedback?.("已清除本地 AI 文件发现记录。", "success");
    } catch (error) { fail(error); }
  });
  send("download_status").then(render).catch(fail);
})();
