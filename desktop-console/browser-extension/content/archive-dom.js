// Browser-only data stays in this isolated world. Never persist resource URLs.
(function (root) {
  "use strict";
  const sites = {
    chatgpt: {
      hosts: ["chatgpt.com", "chat.openai.com"],
      route: /\/c\/([\w-]+)\/?$/,
      message: "[data-user-message-bubble],[data-chatgpt-assistant-response],[data-message-author-role]",
      profile:
        '[data-testid="accounts-profile-button"],[data-testid="profile-button"],[aria-label="打开个人资料菜单"],[aria-label*="个人资料菜单"],[aria-label*="profile menu" i]',
    },
    claude: {
      hosts: ["claude.ai"],
      route: /^\/chat\/([\w-]+)\/?$/,
      message: '[data-testid="user-message"],[data-testid="assistant-message"]',
      profile: '[data-testid="user-menu-button"],button[aria-label*="Account" i],button[aria-label*="账户"]',
    },
    deepseek: {
      hosts: ["chat.deepseek.com"],
      route: /^\/a\/chat\/s\/([\w-]+)\/?$/,
      message: "[data-message-author-role],.ds-user-message,.ds-markdown",
      profile: '[data-testid="profile-button"],[class*="user-info"],[class*="avatar"]',
    },
    gemini: {
      hosts: ["gemini.google.com"],
      route: /^\/(?:u\/\d+\/)?app\/([\w-]+)\/?$/,
      message: "user-query,model-response",
      profile:
        'a[aria-label*="Google Account"],a[aria-label*="Google 帐号"],a[aria-label*="Google 账号"],button[aria-label*="Google Account"],button[aria-label*="Google 账号"]',
    },
  };
  function site(url) {
    const u = new URL(url);
    return u.protocol === "https:" && Object.keys(sites).find((k) => sites[k].hosts.includes(u.hostname));
  }
  function entry(url, origin) {
    try {
      const u = new URL(url, origin),
        provider = site(origin);
      if (!provider || u.origin !== new URL(origin).origin || u.username || u.password) return;
      const m = u.pathname.match(sites[provider].route);
      if (m) return { id: m[1], url: u.origin + u.pathname };
    } catch {
      /* Ignore malformed navigation links. */
    }
  }
  function directory(doc, origin) {
    const rows = new Map();
    for (const a of doc.querySelectorAll(
      'nav a[href],aside a[href],[role=navigation] a[href],[data-testid*="sidebar"] a[href],[role=dialog] a[href],main a[href]',
    )) {
      if (
        a.closest(
          "[data-message-author-role],[data-user-message-bubble],[data-chatgpt-assistant-response],model-response,user-query,.ds-markdown,[data-testid=assistant-message]",
        )
      )
        continue;
      const item = entry(a.getAttribute("href"), origin);
      if (item)
        rows.set(item.id, {
          ...item,
          title: (a.textContent || a.title || "").trim().slice(0, 180),
          state: "pending",
        });
    }
    return [...rows.values()];
  }
  const fileHolder = '[data-file-id],[data-filename],[data-testid*="attachment"]';
  function isUiImage(el) {
    if (
      el.closest(
        '[data-testid*="avatar" i],[data-testid*="icon" i],[role="toolbar"],[role="presentation"] > .icon',
      )
    )
      return true;
    if (el.closest("[data-file-id],a[download]") || el.dataset.original || el.dataset.src) return false;
    const src = el.currentSrc || el.getAttribute("src") || "";
    const width = el.naturalWidth || el.width;
    const height = el.naturalHeight || el.height;
    return (
      /^data:image\/svg\+xml/i.test(src) ||
      el.getAttribute("aria-hidden") === "true" ||
      (width > 0 && height > 0 && Math.max(width, height) < 36)
    );
  }
  function bestSrcsetUrl(srcset) {
    if (!srcset) return "";
    let bestUrl = "",
      bestScore = -1;
    for (const part of String(srcset).split(",")) {
      const tokens = part.trim().split(/\s+/).filter(Boolean);
      if (!tokens.length) continue;
      const candidate = tokens[0];
      if (!candidate || /^data:image\/svg\+xml/i.test(candidate)) continue;
      const descriptor = tokens[1] || "";
      const w = descriptor.match(/^(\d+(?:\.\d+)?)w$/i);
      const x = descriptor.match(/^(\d+(?:\.\d+)?)x$/i);
      const score = w ? Number(w[1]) : x ? Number(x[1]) * 1000 : 1;
      if (score >= bestScore) {
        bestScore = score;
        bestUrl = candidate;
      }
    }
    return bestUrl;
  }
  function bestImageCandidate(el) {
    const picture = el.closest("picture");
    if (picture) {
      for (const source of picture.querySelectorAll("source[srcset]")) {
        const picked = bestSrcsetUrl(source.getAttribute("srcset"));
        if (picked) return picked;
      }
    }
    return bestSrcsetUrl(el.getAttribute("srcset"));
  }
  function isPrivateOrLocalHost(hostname) {
    const h = String(hostname || "").toLowerCase();
    if (!h || h === "localhost" || h.endsWith(".localhost") || h.endsWith(".local") || h.endsWith(".internal"))
      return true;
    if (h.includes(":")) return true; // Reject IPv6 literals to avoid loopback/ULA SSRF.
    const ipv4 = h.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
    if (ipv4) {
      const [a, b] = [Number(ipv4[1]), Number(ipv4[2])];
      if (
        a === 0 ||
        a === 10 ||
        a === 127 ||
        (a === 169 && b === 254) ||
        (a === 172 && b >= 16 && b <= 31) ||
        (a === 192 && b === 168) ||
        (a === 100 && b >= 64 && b <= 127)
      )
        return true;
    }
    return false;
  }
  function isAllowedAssetUrl(url, pageOrigin, kind = "file") {
    if (!url) return false;
    if (url.protocol === "blob:") return url.origin === pageOrigin;
    if (url.protocol === "data:") return /^data:image\//i.test(url.href) && !/^data:image\/svg\+xml/i.test(url.href);
    if (url.protocol !== "https:") return false;
    if (
      url.origin === pageOrigin ||
      /(^|\.)(openai\.com|oaiusercontent\.com|oaistatic\.com|googleusercontent\.com|gstatic\.com|claude\.ai|anthropic\.com|deepseek\.com)$/.test(
        url.hostname,
      )
    ) {
      return true;
    }
    return kind === "image" && !isPrivateOrLocalHost(url.hostname);
  }
  function assets(node) {
    const found = new Map();
    const selector =
      'img,video[src],audio[src],video source[src],audio source[src],a[download],a[href*="/files/"],a[href*="/file-"],a[href*="/file_"],a[href*="/estuary/content"],a[href*="oaiusercontent.com"],' +
      fileHolder;
    for (const el of node.querySelectorAll(selector)) {
      if (el.closest('[data-testid*="avatar" i],[role="toolbar"]')) continue;
      if (el.tagName === "IMG" && isUiImage(el)) continue;
      if (
        el.matches(fileHolder + ",a") &&
        (el.querySelector("a[download],video[src],audio[src]") ||
          [...el.querySelectorAll("img")].some((i) => !isUiImage(i)))
      )
        continue;
      const holder = el.closest("[data-file-id]") || el.closest(fileHolder) || el;
      const link = el.closest("a[download]") || holder.querySelector("a[download]");
      const img =
        el.tagName === "IMG" &&
        (!link?.download || /\.(png|jpe?g|gif|webp|avif|bmp|svg)$/i.test(link.download));
      const parent = img && el.closest("a[href]");
      const responsiveBest = img ? bestImageCandidate(el) : "";
      const original =
        el.dataset.original ||
        holder.dataset.original ||
        (parent &&
        /\/(?:files\/|file[-_]|estuary\/content)|\.(?:png|jpe?g|gif|webp|avif)(?:[?#]|$)/i.test(parent.href)
          ? parent.href
          : "");
      const value =
        link?.getAttribute("href") ||
        original ||
        el.dataset.src ||
        responsiveBest ||
        el.currentSrc ||
        el.getAttribute("src") ||
        el.getAttribute("href") ||
        "";
      let url;
      try {
        if (value) url = new URL(value, location.href);
      } catch {
        // Retain the missing asset even if its link is malformed.
      }
      const id =
        holder.dataset.fileId ||
        url?.searchParams.get("id")?.match(/^file[-_][\w-]+$/)?.[0] ||
        (url?.protocol === "https:" && url.pathname.match(/file[-_][\w-]+/)?.[0]);
      const label =
        link?.download ||
        holder.dataset.filename ||
        el.alt ||
        el.textContent?.trim() ||
        (url?.protocol === "https:" && url.pathname.split("/").pop());
      const name =
        (label && !/^(?:data:|blob:|https?:)/i.test(label) ? label.split(/[?#]/)[0] : "").slice(0, 180) ||
        (img ? "图片" : "附件");
      const key = (id || (img ? "image" : "file") + "-" + found.size + "-" + name).slice(0, 125);
      const preview =
        img &&
        !link &&
        !original &&
        (/thumb|preview|resize/i.test(url?.pathname || "") ||
          url?.searchParams.has("w") ||
          url?.searchParams.has("width") ||
          el.hasAttribute("data-thumbnail"));
      const asset = {
        key,
        name,
        kind: img ? "image" : "file",
        mime: el.type || "",
        src: url?.href || "",
        reason:
          !url || /^data:image\/svg\+xml/i.test(url.href)
            ? "缺少原文件链接"
            : preview
              ? "只能取得缩略图"
              : undefined,
      };
      if (!found.has(key) || (!asset.reason && found.get(key).reason)) found.set(key, asset);
    }
    return [...found.values()];
  }
  // Only stable IDs are used as anchors. Identical text from distinct turns must survive.
  function merge(existing, incoming) {
    const known = new Set(existing.map((m) => m.externalId));
    const before = new Map();
    let run = [],
      last = -1,
      gap = existing.length > 0;
    const positions = new Map(existing.map((m, i) => [m.externalId, i]));
    for (const msg of incoming) {
      if (known.has(msg.externalId)) {
        const pos = positions.get(msg.externalId);
        if (pos <= last) throw Error("消息顺序发生变化，已保留上次归档");
        last = pos;
        gap = false;
        before.set(msg.externalId, run);
        run = [];
        const old = existing[pos];
        const media = new Map((old.assets || []).map((a) => [a.key, a]));
        for (const a of msg.assets || []) {
          if (!media.has(a.key) || !a.reason || media.get(a.key).reason) media.set(a.key, a);
        }
        existing[pos] = {
          ...(msg.content.length >= old.content.length ? msg : old),
          assets: [...media.values()],
          sourceTimestamp: msg.sourceTimestamp || old.sourceTimestamp || null,
        };
      } else run.push(msg);
    }
    const messages = [];
    for (const old of existing) messages.push(...(before.get(old.externalId) || []), old);
    return { messages: messages.concat(run), gap };
  }
  function scrollBox(node) {
    for (let el = node?.parentElement; el; el = el.parentElement) {
      if (el.scrollHeight > el.clientHeight + 1 && /auto|scroll|overlay/.test(getComputedStyle(el).overflowY))
        return el;
    }
    return document.scrollingElement || document.documentElement;
  }
  root.AuraArchiveDOM = {
    sites,
    site,
    entry,
    directory,
    isUiImage,
    isAllowedAssetUrl,
    assets,
    merge,
    scrollBox,
  };
})(globalThis);
