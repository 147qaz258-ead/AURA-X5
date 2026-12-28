(function (root) {
  "use strict";
  const hosts = {
    chatgpt: ["chatgpt.com", "chat.openai.com"],
    claude: ["claude.ai"],
    gemini: ["gemini.google.com"],
    deepseek: ["chat.deepseek.com"],
    grok: ["grok.com"],
    qwen: ["chat.qwen.ai", "www.qwen.ai", "tongyi.aliyun.com"],
    kimi: ["kimi.com", "www.kimi.com", "kimi.moonshot.cn"],
    doubao: ["www.doubao.com", "doubao.com"],
    perplexity: ["www.perplexity.ai", "perplexity.ai"],
    minimax: ["agent.minimax.io", "www.minimax.io"],
    copilot: ["copilot.microsoft.com"],
    yuanbao: ["yuanbao.tencent.com"],
    genspark: ["www.genspark.ai", "genspark.ai"],
    zhipu: ["chatglm.cn", "www.chatglm.cn"]
  };
  function source(value) {
    try {
      let u = new URL(value);
      if (u.protocol === "blob:") u = new URL(u.pathname);
      if (u.protocol !== "https:") return null;
      const provider = Object.keys(hosts).find(key => hosts[key].includes(u.hostname));
      if (!provider) return null;
      return { provider, url: u.origin + u.pathname };
    } catch { return null; }
  }
  function classify(item) {
    if (!item || item.incognito || item.state !== "complete" || !item.exists ||
        !item.filename || !Number.isInteger(item.id)) return null;
    // Referrer identifies the initiating page, whereas the download URL may be a CDN.
    const origin = source(item.referrer) || source(item.url) || source(item.finalUrl);
    if (!origin) return null;
    const name = item.filename.split(/[\\/]/).pop();
    return {
      id: item.id, provider: origin.provider, sourceUrl: origin.url,
      name, bytes: Number.isFinite(item.fileSize) && item.fileSize >= 0 ? item.fileSize : null,
      mime: item.mime || "", completedAt: item.endTime || item.startTime || null,
      // No signed URLs, query strings, credentials, or local absolute paths stored.
      status: "downloaded"
    };
  }
  root.AuraDownloadSource = { classify, source };
})(globalThis);
