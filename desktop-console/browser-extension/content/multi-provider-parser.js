(function (root) {
  "use strict";
  const PROVIDERS = {
    claude: {
      host: "claude.ai",
      route: /\/chat\/([^/]+)(?:\/|$)/,
      coverageNote:
        "Claude 使用虚拟化消息列表。当前页面只挂载部分消息；本次归档明确标记为部分内容，不代表完整会话。",
    },
    deepseek: {
      host: "chat.deepseek.com",
      route: /\/a\/chat\/s\/([^/]+)(?:\/|$)/,
      coverageNote:
        "当前适配器只读取页面已加载的消息；历史加载方式和完整覆盖尚未验证，因此本次明确保存为部分内容。部分思考区也可能折叠。",
    },
    gemini: {
      host: "gemini.google.com",
      route: /\/(?:u\/\d+\/)?app\/([^/]+)(?:\/|$)/,
      coverageNote:
        "Gemini 按页加载较早的历史消息。当前归档仅包含页面已加载的轮次；向上加载历史后可再次归档。",
    },
  };
  function providerFor(locationLike) {
    const hostname = String(locationLike?.hostname || "");
    return Object.keys(PROVIDERS).find((key) => PROVIDERS[key].host === hostname) || "";
  }
  function cleanText(element, baseUrl) {
    if (!element) return "";
    const clone = element.cloneNode(true);
    const images = element.querySelectorAll("img");
    clone.querySelectorAll("img").forEach((img, i) => {
      if (root.AuraArchiveDOM?.isUiImage(images[i])) img.remove();
    });
    clone
      .querySelectorAll(
        "button, svg, [aria-hidden='true'], .cdk-visually-hidden, .sr-only, [data-testid*='action'], [data-testid*='copy'], [role='toolbar'], .response-footer, .message-actions, .model-response-label-announcer",
      )
      .forEach((node) => node.remove());
    clone.querySelectorAll(".ds-think-content, [class*='think-content'], [class*='reasoning-content']").forEach((think) => {
      const body = (think.innerText || think.textContent || "").trim();
      if (body) think.replaceWith(clone.ownerDocument.createTextNode("\n[思考过程]\n" + body + "\n[/思考过程]\n"));
    });
    clone.querySelectorAll("a[href]").forEach((anchor) => {
      const href = anchor.getAttribute("href") || "";
      const label = (anchor.innerText || anchor.textContent || "").trim();
      try {
        const url = new URL(href, baseUrl);
        if (url.protocol !== "https:") return;
        if (anchor.hasAttribute("download") || anchor.querySelector("img") || /\/files?[-/]|\/file_/.test(url.pathname)) {
          anchor.replaceWith(clone.ownerDocument.createTextNode(label || "[附件]"));
          return;
        }
        anchor.replaceWith(
          clone.ownerDocument.createTextNode(
            label ? "[" + label + "](" + url.origin + url.pathname + ")" : url.origin + url.pathname,
          ),
        );
      } catch {
        /* Keep malformed links as rendered text. */
      }
    });
    clone.querySelectorAll("img").forEach((image) => {
      const alt = image.getAttribute("alt") || "图片附件";
      image.replaceWith(clone.ownerDocument.createTextNode("[" + alt + "]"));
    });
    clone.querySelectorAll(".katex").forEach((math) => {
      const tex = math.querySelector('annotation[encoding="application/x-tex"]')?.textContent;
      if (tex) math.replaceWith(clone.ownerDocument.createTextNode("$" + tex + "$"));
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
          clone.ownerDocument.createTextNode("\n" + rows.map((r) => "| " + r.join(" | ") + " |").join("\n") + "\n"),
        );
      }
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
      pre.replaceWith(clone.ownerDocument.createTextNode(fence));
    });
    return (clone.innerText || clone.textContent || "")
      .replace(/\u00a0/g, " ")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }
  function stableMessageId(node, turnNode, provider, role, index) {
    const own = node.getAttribute("data-message-id") || node.getAttribute("data-id") || node.id;
    const parent =
      turnNode &&
      (turnNode.getAttribute("data-message-id") || turnNode.getAttribute("data-turn-key") || turnNode.id);
    return own || (parent ? parent + "-" + role : provider + "-loaded-" + role + "-" + index);
  }
  function pushMessage(messages, node, role, provider, index, baseUrl, turnNode, contentNode) {
    const assets = root.AuraArchiveDOM?.assets(node) || [];
    const content = cleanText(contentNode || node, baseUrl) || (assets.length ? "[附件]" : "");
    if (!content) return;
    messages.push({
      externalId: stableMessageId(node, turnNode, provider, role, index),
      role,
      ordinal: messages.length,
      content,
      assets,
      sourceTimestamp: node.getAttribute("data-message-created-at") || node.getAttribute("datetime") || null,
    });
  }
  function parseClaude(doc, url, messages) {
    const rows = Array.from(doc.querySelectorAll('[data-testid="transcript-row"]'));
    if (rows.length) {
      rows.forEach((row, index) => {
        const user = row.querySelector('[data-testid="user-message"]');
        const assistant = row.querySelector('[data-testid="assistant-message"]');
        if (user) pushMessage(messages, user, "user", "claude", index, url, row, user);
        if (assistant)
          pushMessage(
            messages,
            assistant,
            "assistant",
            "claude",
            index,
            url,
            row,
            assistant.querySelector(".prose, .standard-markdown") || assistant,
          );
      });
      return;
    }
    const nodes = Array.from(
      doc.querySelectorAll('[data-testid="user-message"], [data-testid="assistant-message"]'),
    );
    nodes.sort((a, b) => {
      const relation = a.compareDocumentPosition(b);
      if (relation & 4) return -1;
      if (relation & 2) return 1;
      return 0;
    });
    nodes.forEach((node, index) => {
      const role = node.getAttribute("data-testid") === "user-message" ? "user" : "assistant";
      const body = role === "assistant" ? node.querySelector(".prose, .standard-markdown") || node : node;
      pushMessage(messages, node, role, "claude", index, url, node.parentElement, body);
    });
  }
  function parseDeepSeek(doc, url, messages) {
    let nodes = Array.from(
      doc.querySelectorAll('[data-message-author-role="user"], [data-message-author-role="assistant"]'),
    );
    if (nodes.length) {
      nodes = nodes.filter(
        (node) =>
          !node.parentElement?.closest(
            '[data-message-author-role="user"], [data-message-author-role="assistant"]',
          ),
      );
      nodes.forEach((node, index) =>
        pushMessage(
          messages,
          node,
          node.getAttribute("data-message-author-role"),
          "deepseek",
          index,
          url,
          node.parentElement,
          node,
        ),
      );
      return;
    }
    const candidates = [
      ...Array.from(doc.querySelectorAll(".ds-user-message")).map((node) => ({ node, role: "user" })),
      ...Array.from(doc.querySelectorAll(".ds-markdown"))
        .filter((node) => !node.closest(".ds-user-message"))
        .filter((node) => !node.parentElement?.closest(".ds-markdown"))
        .map((node) => ({ node, role: "assistant" })),
    ];
    candidates.sort((a, b) => {
      const relation = a.node.compareDocumentPosition(b.node);
      if (relation & 4) return -1;
      if (relation & 2) return 1;
      return 0;
    });
    candidates.forEach(({ node, role }, index) => {
      const turn = node.closest("[data-message-id], [data-id], .ds-message") || node.parentElement;
      pushMessage(messages, node, role, "deepseek", index, url, turn, node);
    });
  }
  function parseGemini(doc, url, messages) {
    const nodes = Array.from(doc.querySelectorAll("user-query, model-response"));
    nodes.sort((a, b) => {
      const relation = a.compareDocumentPosition(b);
      if (relation & 4) return -1;
      if (relation & 2) return 1;
      return 0;
    });
    nodes.forEach((node, index) => {
      const isUser = node.tagName.toLowerCase() === "user-query";
      const role = isUser ? "user" : "assistant";
      const turn = node.closest(".conversation-container") || node.parentElement;
      let body = node;
      if (isUser) body = node.querySelector(".query-text") || node.querySelector(".query-text-line") || node;
      else
        body =
          node.querySelector("structured-content-container.model-response-text") ||
          node.querySelector("message-content .markdown-main-panel") ||
          node.querySelector(".response-content") ||
          node;
      pushMessage(messages, node, role, "gemini", index, url, turn, body);
    });
  }
  function parseConversation(doc, locationLike) {
    const rawUrl = String(locationLike?.href || "");
    const provider = providerFor(locationLike);
    if (!provider)
      return { ok: false, code: "unsupported_site", message: "当前网站尚未安装对应的 AURA 页面适配器。" };
    let parsedUrl;
    try {
      parsedUrl = new URL(rawUrl);
    } catch {
      return { ok: false, code: "invalid_url", message: "当前页面地址无效。" };
    }
    const url = parsedUrl.origin + parsedUrl.pathname;
    const match = parsedUrl.pathname.match(PROVIDERS[provider].route);
    if (!match || !match[1])
      return { ok: false, code: "not_a_conversation", message: "请先打开该平台的一段已有对话，再进行归档。" };
    const messages = [];
    if (provider === "claude") parseClaude(doc, url, messages);
    if (provider === "deepseek") parseDeepSeek(doc, url, messages);
    if (provider === "gemini") parseGemini(doc, url, messages);
    if (!messages.length)
      return {
        ok: false,
        code: "no_messages_found",
        message: "没有找到可验证的用户/助手消息节点；页面结构可能已变化，未写入任何内容。",
      };
    const suffix =
      provider === "claude"
        ? /\s*[|–-]\s*Claude\s*$/i
        : provider === "deepseek"
          ? /\s*[|–-]\s*DeepSeek\s*$/i
          : /\s*[|–-]\s*Google Gemini\s*$/i;
    const pageTitle = (doc.title || "").replace(suffix, "").trim();
    const title =
      pageTitle && !/^(Claude|DeepSeek|Google Gemini)$/i.test(pageTitle)
        ? pageTitle
        : messages.find((item) => item.role === "user")?.content.slice(0, 64) || provider;
    const isStreaming = Boolean(
      doc.querySelector('[aria-busy="true"], [data-is-streaming="true"], button[aria-label*="Stop" i]'),
    );
    return {
      ok: true,
      provider,
      externalId: decodeURIComponent(match[1]),
      url,
      title,
      adapterVersion: provider + "-dom-v2",
      capturedAt: new Date().toISOString(),
      isStreaming,
      coverage: "visible_window",
      coverageNote: PROVIDERS[provider].coverageNote,
      messages,
    };
  }
  root.AuraMultiProviderParser = { PROVIDERS, providerFor, parseConversation };
})(globalThis);
