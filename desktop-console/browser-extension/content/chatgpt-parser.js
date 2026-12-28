(function (root) {
  "use strict";

  const ADAPTER_VERSION = "chatgpt-dom-v4";
  const LEGACY_MESSAGE_SELECTOR = '[data-message-author-role="user"], [data-message-author-role="assistant"]';
  // 2026-12 ChatGPT 改版：消息容器与角色标题（h4[data-conversation-role]）分离，回合由 data-turn-key 标识。
  const MODERN_MESSAGE_SELECTOR = "[data-user-message-bubble], [data-chatgpt-assistant-response]";
  const MESSAGE_SELECTOR = LEGACY_MESSAGE_SELECTOR + ", " + MODERN_MESSAGE_SELECTOR;

  function roleOf(node) {
    const legacy = node.getAttribute("data-message-author-role");
    if (legacy === "user" || legacy === "assistant") return legacy;
    if (node.hasAttribute("data-chatgpt-assistant-response")) return "assistant";
    if (node.hasAttribute("data-user-message-bubble")) return "user";
    return "";
  }

  // 稳定锚点：旧版 data-message-id → 新版单元键（助手）→ 回合键 + transcript 键，最后才退回序号。
  function anchorId(node, index) {
    const role = roleOf(node);
    const legacyId =
      node.getAttribute("data-message-id") ||
      node.closest("[data-message-id]")?.getAttribute("data-message-id");
    if (legacyId) return legacyId;
    if (role === "assistant") {
      const unitKey = node.getAttribute("data-content-search-unit-key");
      if (unitKey) return unitKey;
    }
    const turnKey = node.closest("[data-turn-key]")?.getAttribute("data-turn-key");
    if (turnKey) {
      if (role === "assistant") {
        const transcriptKey =
          node.getAttribute("data-transcript-key") ||
          node.closest("[data-transcript-key]")?.getAttribute("data-transcript-key");
        if (transcriptKey) return turnKey + ":" + transcriptKey + ":assistant";
      }
      return turnKey + ":" + (role || "message");
    }
    return (role || "message") + "-" + index;
  }

  function orderTurns(rows) {
    const questionTurns = new Set(),
      answers = new Map();
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (row.active === false) return rows;
      const m = row.externalId.match(/^([^:]+):(user|(?:\d+:)?assistant)$/);
      if (!m) continue;
      if (m[2] === "user" && row.role === "user") {
        if (questionTurns.has(m[1])) return rows;
        questionTurns.add(m[1]);
      } else if (m[2] !== "user" && row.role === "assistant") {
        if (answers.has(m[1])) return rows;
        answers.set(m[1], i);
      }
    }
    const pairedAnswerIndices = new Set();
    for (const [turn, index] of answers.entries()) {
      if (questionTurns.has(turn)) pairedAnswerIndices.add(index);
    }
    if (pairedAnswerIndices.size === 0) return rows;
    const ordered = [];
    for (let i = 0; i < rows.length; i++) {
      if (pairedAnswerIndices.has(i)) continue;
      const row = rows[i];
      ordered.push(row);
      const m = row.externalId.match(/^([^:]+):user$/);
      if (m && row.role === "user" && answers.has(m[1])) {
        ordered.push(rows[answers.get(m[1])]);
      }
    }
    return ordered.length === rows.length ? ordered : rows;
  }

  function messageTime(node) {
    const value =
      node.getAttribute("data-message-created-at") ||
      node.closest("[data-message-id]")?.getAttribute("data-message-created-at") ||
      node.getAttribute("data-created-at") ||
      node.getAttribute("data-message-timestamp") ||
      node.querySelector("time[datetime]:not(pre time, code time, .markdown time)")?.getAttribute("datetime");
    if (!value) return null;
    const epoch = /^\d{10}(?:\.\d+)?$/.test(value)
      ? Number(value) * 1000
      : /^\d{13}$/.test(value)
        ? Number(value)
        : /^\d{4}-\d\d-\d\dT\d\d:\d\d.*(?:Z|[+-]\d\d:\d\d)$/i.test(value)
          ? Date.parse(value)
          : NaN;
    return Number.isFinite(epoch) ? new Date(epoch).toISOString() : null;
  }

  function cleanMessageText(element) {
    const clone = element.cloneNode(true);
    const images = element.querySelectorAll("img");
    clone.querySelectorAll("img").forEach((img, i) => {
      if (root.AuraArchiveDOM?.isUiImage(images[i])) img.remove();
    });
    clone
      .querySelectorAll(
        "button, svg, [aria-hidden='true'], [data-testid*='message-action'], [data-testid*='copy'], [data-conversation-role]",
      )
      .forEach((node) => node.remove());

    clone.querySelectorAll("a[href]").forEach((anchor) => {
      const href = anchor.getAttribute("href") || "";
      const text = (anchor.innerText || anchor.textContent || "").trim();
      if (!href || href.startsWith("javascript:")) return;
      let absoluteUrl;
      try {
        absoluteUrl = new URL(href, location.href);
      } catch {
        return;
      }
      if (!["http:", "https:"].includes(absoluteUrl.protocol)) return;
      if (
        anchor.hasAttribute("download") ||
        anchor.querySelector("img") ||
        /\/files?[-/]|\/sandbox\//.test(absoluteUrl.pathname)
      ) {
        anchor.replaceWith(document.createTextNode(text || "[附件]"));
        return;
      }
      absoluteUrl.search = "";
      absoluteUrl.hash = "";
      anchor.replaceWith(
        document.createTextNode(text ? "[" + text + "](" + absoluteUrl.href + ")" : absoluteUrl.href),
      );
    });

    clone.querySelectorAll("img").forEach((image) => {
      const alt = image.getAttribute("alt") || "图片附件";
      let ref = "";
      try {
        const u = new URL(image.getAttribute("src"));
        if (u.protocol === "https:" && !u.search && !u.hash) ref = "(" + u.origin + u.pathname + ")";
      } catch {
        /* Local or temporary resource. */
      }
      image.replaceWith(document.createTextNode("[" + alt + "]" + ref));
    });

    clone.querySelectorAll(".katex").forEach((math) => {
      const tex = math.querySelector('annotation[encoding="application/x-tex"]')?.textContent;
      if (tex) math.replaceWith(document.createTextNode("$" + tex + "$"));
    });
    clone.querySelectorAll("table").forEach((table) => {
      const rows = Array.from(table.rows, (row) =>
        Array.from(row.cells, (c) => (c.textContent || "").trim().replaceAll("|", "\\|")),
      );
      if (rows.length) {
        rows.splice(
          1,
          0,
          rows[0].map(() => "---"),
        );
        table.replaceWith(
          document.createTextNode("\n" + rows.map((r) => "| " + r.join(" | ") + " |").join("\n") + "\n"),
        );
      }
    });
    clone.querySelectorAll("h1,h2,h3,h4,h5,h6,li,p,br").forEach((el) => {
      if (el.closest("pre")) return;
      el.before(
        document.createTextNode(
          "\n" +
            (el.tagName === "LI"
              ? "- "
              : el.tagName.startsWith("H")
                ? "#".repeat(Number(el.tagName[1])) + " "
                : ""),
        ),
      );
      if (el.tagName !== "BR") el.after(document.createTextNode("\n"));
    });
    clone.querySelectorAll("pre").forEach((pre) => {
      const code = pre.querySelector("code");
      const source = (code || pre).innerText || (code || pre).textContent || "";
      const languageClass = code?.className.match(/language-([\w+-]+)/)?.[1] || "";
      const fence =
        "\n\n" +
        String.fromCharCode(96).repeat(3) +
        languageClass +
        "\n" +
        source.trimEnd() +
        "\n" +
        String.fromCharCode(96).repeat(3) +
        "\n\n";
      pre.replaceWith(document.createTextNode(fence));
    });

    return (clone.innerText || clone.textContent || "")
      .replace(/\u00a0/g, " ")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function conversationIdFromUrl(url) {
    const parsed = new URL(url);
    const match = parsed.pathname.match(/\/c\/([^/]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function parseConversation(doc, locationLike) {
    const rawUrl = String(locationLike?.href || "");
    const hostname = String(locationLike?.hostname || "");
    if (!["chatgpt.com", "chat.openai.com"].includes(hostname)) {
      return { ok: false, code: "unsupported_site", message: "当前页面不是受支持的 ChatGPT 网站。" };
    }
    let parsedUrl;
    try {
      parsedUrl = new URL(rawUrl);
    } catch {
      return { ok: false, code: "invalid_url", message: "当前页面地址无效。" };
    }
    const url = parsedUrl.origin + parsedUrl.pathname;

    const externalId = conversationIdFromUrl(url);
    if (!externalId) {
      return {
        ok: false,
        code: "not_a_conversation",
        message: "请先打开一段已有的 ChatGPT 对话，再进行归档。",
      };
    }

    const nodes = Array.from(doc.querySelectorAll(MESSAGE_SELECTOR)).filter((node) => {
      return !node.parentElement?.closest(MESSAGE_SELECTOR);
    });

    const messages = [];
    const seenIds = new Map();
    nodes.forEach((node, index) => {
      const role = roleOf(node);
      if (role !== "user" && role !== "assistant") return;
      const assets = root.AuraArchiveDOM?.assets(node) || [];
      const content = cleanMessageText(node) || (assets.length ? "[附件]" : "");
      if (!content) return;

      const baseId = anchorId(node, index);
      const count = seenIds.get(baseId) || 0;
      seenIds.set(baseId, count + 1);
      const externalMessageId = count === 0 ? baseId : baseId + "#p" + (count + 1);
      const sourceTimestamp = messageTime(node);

      messages.push({
        externalId: externalMessageId,
        assets,
        role,
        ordinal: messages.length,
        content,
        sourceTimestamp,
      });
    });

    if (messages.length === 0) {
      return {
        ok: false,
        code: "no_messages_found",
        message: "页面中没有找到可归档的用户或助手消息。页面结构可能已变化。",
      };
    }

    const pageTitle = (doc.title || "").replace(/\s*[|–-]\s*ChatGPT\s*$/i, "").trim();
    const title =
      !pageTitle || pageTitle.toLowerCase() === "chatgpt"
        ? messages.find((message) => message.role === "user")?.content.slice(0, 64) || "ChatGPT 对话"
        : pageTitle;
    const isStreaming = Boolean(
      doc.querySelector(
        'button[data-testid="stop-button"], button[aria-label*="Stop generating" i], button[aria-label*="停止生成"], button[aria-label*="停止回答"], button[aria-label="停止"], [data-composer-primary-action][aria-label*="停止"], [data-composer-primary-action][aria-label*="Stop" i]',
      ),
    );

    return {
      ok: true,
      provider: "chatgpt",
      externalId,
      url,
      title,
      adapterVersion: ADAPTER_VERSION,
      capturedAt: new Date().toISOString(),
      isStreaming,
      coverage: "visible_window",
      coverageNote:
        "ChatGPT 长对话可能使用滑动窗口/虚拟化。当前 parser 只读取已挂载的 DOM 消息，未读取完整历史索引，因此本次只保存为部分内容。",
      messages,
    };
  }

  root.AuraChatgptParser = {
    ADAPTER_VERSION,
    parseConversation,
    anchorId,
    orderTurns,
  };
})(globalThis);
