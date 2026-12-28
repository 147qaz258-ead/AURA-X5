(function () {
  "use strict";
  const dom = AuraArchiveDOM;
  const provider = dom.site(location.href);
  if (!provider) return;
  const config = dom.sites[provider];
  const parser = provider === "chatgpt" ? AuraChatgptParser : AuraMultiProviderParser;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const read = () => parser.parseConversation(document, location);
  let busy = false,
    stopped = false,
    observer,
    timer,
    liveId,
    scope,
    signature;
  async function digest(text) {
    const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(bytes), (x) => x.toString(16).padStart(2, "0")).join("");
  }
  let sessionIdentityCache = null;
  async function fetchSessionIdentity() {
    if (sessionIdentityCache && Date.now() - sessionIdentityCache.at < 60000) {
      return sessionIdentityCache.value;
    }
    const endpoint =
      provider === "chatgpt"
        ? "/api/auth/session"
        : provider === "claude"
          ? "/api/auth/current_account"
          : "";
    if (!endpoint || typeof fetch !== "function") return "";
    try {
      const response = await fetch(endpoint, {
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: typeof AbortSignal !== "undefined" && AbortSignal.timeout ? AbortSignal.timeout(4000) : undefined,
      });
      const mime = response.headers.get("content-type") || "";
      if (!response.ok || !/application\/json/i.test(mime)) return "";
      const data = await response.json();
      const raw =
        provider === "chatgpt"
          ? data?.user?.id || data?.user?.email || ""
          : data?.uuid || data?.id || data?.email_address || "";
      const value = typeof raw === "string" && raw.trim() ? await digest(provider + "|" + raw.trim()) : "";
      sessionIdentityCache = { at: Date.now(), value };
      return value;
    } catch {
      return "";
    }
  }
  async function identity() {
    const fromSession = await fetchSessionIdentity();
    if (fromSession) return fromSession;
    const el = document.querySelector(config.profile);
    const value =
      el?.getAttribute("data-account-id") || el?.textContent?.trim() || el?.getAttribute("aria-label");
    if (
      value &&
      !/^(open )?(profile|account|user)( menu)?$|^(打开)?(个人资料|账户|账号|用户)(菜单)?$/i.test(value.trim())
    ) {
      return await digest(provider + "|" + value.trim());
    }
    return "";
  }
  class SessionSwitchedError extends Error {
    constructor() {
      super("session_switched");
      this.name = "SessionSwitchedError";
    }
  }
  async function check() {
    if (stopped) throw Error("已暂停");
    if (scope?.identity && (await identity()) !== scope.identity) throw Error("账号标识变化，请核对后再继续");
    if (scope?.externalId && dom.entry(location.href, location.origin)?.id !== scope.externalId) {
      if (scope?.auto) throw new SessionSwitchedError();
      throw Error("会话已切换，采集停止");
    }
  }
  async function send(type, extra) {
    const result = await chrome.runtime.sendMessage({ type, ...extra });
    if (!result?.ok) throw Error(result?.error || "归档连接已断开");
    return result.data;
  }
  async function snapshot() {
    for (let i = 0; i < 90; i++) {
      await check();
      const page = read();
      if (page.ok && !page.isStreaming) {
        const seen = new Map();
        for (const m of page.messages) {
          if (/^(?:\w+-loaded-)?(?:user|assistant)-\d+$/.test(m.externalId)) {
            const key = await digest(
              m.role + "\n" + m.content + "\n" + m.assets.map((a) => a.name).join("|"),
            );
            const count = seen.get(key) || 0;
            m.externalId = "text-" + key + "-" + count;
            seen.set(key, count + 1);
          }
        }
        return page;
      }
      if (!page.isStreaming && i > 14) throw Error(page.message || "未找到对话");
      await sleep(600);
    }
    throw Error("等待回答生成超时");
  }
  async function resolveAutoAccount(ident) {
    if (chrome.storage?.local) {
      const customKey = "account:" + provider;
      const stored = (await chrome.storage.local.get(customKey))[customKey];
      if (typeof stored === "string" && stored.trim()) return stored.trim();
    }
    if (ident) return provider + "-" + ident.slice(0, 8);
    return "auto-" + provider;
  }
  async function sendBadge(state, text) {
    if (!chrome.runtime?.sendMessage) return;
    chrome.runtime.sendMessage({ type: "archive_badge", state, text }).catch(() => {});
  }
  function reportActivity(state, buttonText, detail) {
    if (owned || !chrome.storage?.local) return;
    chrome.storage.local
      .set({
        captureActivity: {
          state,
          buttonText,
          detail,
          updatedAt: Date.now(),
        },
      })
      .catch(() => {});
  }
  async function transfer(record, message, a) {
    const req = { record, message, key: a.key, transfer: crypto.randomUUID() };
    const chunk = (data) => send("archive_chunk", { request: { ...req, ...data } });
    if ((await chunk({ op: "status" })).saved) return true;
    try {
      if (!a.src || a.reason === "缺少原文件链接") throw Error(a.reason || "缺少原文件链接");
      const u = new URL(a.src);
      if (!dom.isAllowedAssetUrl(u, location.origin, a.kind)) throw Error("附件域名未授权(" + u.hostname + ")");
      let response;
      try {
        response = await fetch(u, {
          credentials: u.origin === location.origin ? "same-origin" : "omit",
          redirect: "follow",
          signal: typeof AbortSignal !== "undefined" && AbortSignal.timeout ? AbortSignal.timeout(90000) : undefined,
        });
      } catch (fetchErr) {
        if (u.protocol === "https:") {
          const proxied = await send("archive_fetch_asset", {
            request: { ...req, url: u.href, pageOrigin: location.origin, kind: a.kind, name: a.name },
          });
          if (proxied?.saved) return true;
        }
        throw fetchErr;
      }
      if (response.url) {
        const finalUrl = new URL(response.url);
        if (!dom.isAllowedAssetUrl(finalUrl, location.origin, a.kind))
          throw Error("附件重定向域名未授权(" + finalUrl.hostname + ")");
      }
      const mime = response.headers.get("content-type") || "";
      if (
        !response.ok ||
        !response.body ||
        /text\/html/i.test(mime) ||
        (a.kind === "image" &&
          (!/^image\//i.test(mime) || (/^image\/svg\+xml/i.test(mime) && !/\.svg$/i.test(a.name))))
      )
        throw Error("未获取原文件");
      const reader = response.body.getReader();
      let size = 0,
        index = 0,
        offset = 0;
      const buffer = new Uint8Array(384 * 1024);
      async function flush(last) {
        await check();
        let raw = "";
        for (let i = 0; i < offset; i += 8192)
          raw += String.fromCharCode(...buffer.subarray(i, Math.min(i + 8192, offset)));
        await chunk({ op: "write", data: btoa(raw), index: index++, size, last, mime });
        offset = 0;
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
      if (!size || (declared > 0 && !response.headers.get("content-encoding") && declared !== size))
        throw Error("附件传输不完整");
      await flush(true);
      return true;
    } catch (e) {
      if (stopped) throw e;
      await chunk({
        op: "failed",
        reason: e.message.includes("5 GB")
          ? "磁盘不足 5 GB"
          : e.message.includes("未授权")
            ? e.message
            : a.reason || "原件不可用或传输失败，请从导出包补齐",
      });
      if (e.message.includes("5 GB")) throw e;
      return false;
    }
  }
  function dedupeRows(list) {
    const byId = new Map();
    const out = [];
    for (const m of list) {
      const prevIdx = byId.get(m.externalId);
      if (prevIdx === undefined) {
        byId.set(m.externalId, out.length);
        out.push(m);
      } else {
        const old = out[prevIdx];
        const media = new Map((old.assets || []).map((a) => [a.key, a]));
        for (const a of m.assets || []) {
          if (!media.has(a.key) || !a.reason || media.get(a.key).reason) media.set(a.key, a);
        }
        out[prevIdx] = {
          ...((m.content || "").length >= (old.content || "").length ? m : old),
          assets: [...media.values()],
          sourceTimestamp: m.sourceTimestamp || old.sourceTimestamp || null,
        };
      }
    }
    return out;
  }
  function ordered(rows) {
    const unique = dedupeRows(rows);
    return parser.orderTurns?.(unique) || unique;
  }
  async function save(page, rows, continuous = false, transferFiles = true) {
    await check();
    const uniqueRows = dedupeRows(rows);
    const messages = uniqueRows.map((m, ordinal) => ({
      ...m,
      ordinal,
      assets: m.assets.map(({ src, ...a }) => a),
    }));
    reportActivity(
      "running",
      `3/4 写入桌面端 (${messages.length} 条)…`,
      `3/4 正在将 ${messages.length} 条消息写入 AURA 本地加密库…`,
    );
    const record = await send("archive_page", {
      account: scope.account,
      payload: { ...page, messages, continuous, capturedAt: new Date().toISOString() },
    });
    let assetsTotal = 0,
      assetsSaved = 0,
      assetsFailed = 0;
    if (transferFiles) {
      for (const m of uniqueRows) assetsTotal += (m.assets || []).length;
      let done = 0;
      for (const m of uniqueRows) {
        for (const asset of m.assets || []) {
          done += 1;
          reportActivity(
            "running",
            `4/4 加密保存附件 (${done}/${assetsTotal})…`,
            `4/4 正在传输附件 ${done}/${assetsTotal}：${asset.name}`,
          );
          if (await transfer(record.id, m.externalId, asset)) assetsSaved += 1;
          else assetsFailed += 1;
        }
      }
    }
    return { ...record, assetsTotal, assetsSaved, assetsFailed };
  }
  // A stable boundary and overlapping windows give observed coverage, never export verification.
  async function scan() {
    const first = await snapshot();
    const box = dom.scrollBox(document.querySelector(config.message));
    const initial = box.scrollTop;
    let rows = [],
      continuous = true,
      still = 0,
      emptyFrames = 0,
      userInteracted = false;
    const onUserInput = () => {
      if (scope?.auto) userInteracted = true;
    };
    if (scope?.auto) {
      window.addEventListener("wheel", onUserInput, { passive: true, capture: true });
      window.addEventListener("pointerdown", onUserInput, { passive: true, capture: true });
      window.addEventListener("keydown", onUserInput, { passive: true, capture: true });
    }
    try {
      box.scrollTop = box.scrollHeight;
      await sleep(450);
      for (let i = 0; i < 4000; i++) {
        if (userInteracted) {
          return { page: first, rows: ordered(rows), continuous: false, interrupted: true };
        }
        if (scope?.auto && scope?.externalId && dom.entry(location.href, location.origin)?.id !== scope.externalId) {
          return { page: first, rows: ordered(rows), continuous: false, interrupted: true, switched: true };
        }
        let page;
        try {
          page = await snapshot();
          emptyFrames = 0;
        } catch (snapErr) {
          if (snapErr instanceof SessionSwitchedError) {
            return { page: first, rows: ordered(rows), continuous: false, interrupted: true, switched: true };
          }
          // Virtualized ultra-long replies can briefly mount an empty viewport mid-scroll.
          if (rows.length > 0 && box.scrollTop > 1 && ++emptyFrames <= 6) {
            continuous = false;
            box.scrollTop = Math.max(0, box.scrollTop - Math.max(120, box.clientHeight * 0.65));
            await sleep(400);
            continue;
          }
          if (rows.length > 0) {
            return { page: first, rows: ordered(rows), continuous: false };
          }
          throw snapErr;
        }
        const result = dom.merge(rows, page.messages);
        if (result.gap) continuous = false;
        rows = result.gap ? dedupeRows(page.messages.concat(rows)) : result.messages;
        if (i % 3 === 0) {
          reportActivity(
            "running",
            `2/4 正在读取历史 (${rows.length} 条)…`,
            `2/4 正在向上滚动读取历史消息，已捕获 ${rows.length} 条…`,
          );
        }
        if (i % 20 === 19 && !scope.alternate) await save(page, ordered(rows), false, false);
        const top = box.scrollTop,
          height = box.scrollHeight;
        if (top <= 1) {
          await sleep(800);
          if (height === box.scrollHeight && box.scrollTop <= 1 && ++still >= 3) {
            return {
              page: first,
              rows: ordered(rows),
              continuous: continuous && !rows.some((r) => r.externalId.startsWith("text-")),
            };
          }
          if (height !== box.scrollHeight) still = 0;
        } else {
          still = 0;
          box.scrollTop = Math.max(0, top - Math.max(100, box.clientHeight * 0.65));
          await sleep(350);
        }
      }
      return { page: first, rows: ordered(rows), continuous: false };
    } finally {
      if (scope?.auto) {
        window.removeEventListener("wheel", onUserInput, { capture: true });
        window.removeEventListener("pointerdown", onUserInput, { capture: true });
        window.removeEventListener("keydown", onUserInput, { capture: true });
      }
      if (!userInteracted) box.scrollTop = initial;
    }
  }
  function controls(node) {
    // Both roles share a turn in the new layout. Do not bind answer controls to the question.
    if (node.matches("[data-user-message-bubble]")) return;
    const turn =
      node.closest("[data-turn-key]") ||
      node.closest(
        "article,[data-testid^=conversation-turn],[data-testid=transcript-row],.conversation-container,[data-turn-key],[data-turn-transcript]",
      ) ||
      node.parentElement;
    if (!turn) return;
    const previous = turn.querySelector(
      'button[aria-label="Previous response" i],button[aria-label="Previous version" i],button[aria-label="上一个回答"],button[aria-label="上一条回复"],button[aria-label="上一个回复"],button[aria-label="Previous reply" i],button[aria-label="上一个版本"],button[data-testid="previous-response"]',
    );
    const next = turn.querySelector(
      'button[aria-label="Next response" i],button[aria-label="Next version" i],button[aria-label="下一个回答"],button[aria-label="下一条回复"],button[aria-label="下一个回复"],button[aria-label="Next reply" i],button[aria-label="下一个版本"],button[data-testid="next-response"]',
    );
    if (!previous || !next) return;
    const counter = (previous.parentElement?.textContent || "").match(/(\d+)\s*\/\s*(\d+)/);
    if (counter && Number(counter[2]) > 1)
      return { previous, next, current: Number(counter[1]), total: Number(counter[2]) };
  }
  async function branches(main, page) {
    const visited = new Set();
    const graph = new Map(
      main.map((m, i) => [m.externalId, { ...m, parent: main[i - 1]?.externalId, active: true }]),
    );
    async function walk(path, from) {
      const scroll = dom.scrollBox(document.querySelector(config.message));
      const start = scroll.scrollTop;
      try {
        scroll.scrollTop = 0;
        for (let step = 0; step < 4000; step++) {
          await sleep(320);
          await check();
          const top = scroll.scrollTop;
          const visible = () =>
            Array.from(document.querySelectorAll(config.message)).filter(
              (el) => !el.parentElement?.closest(config.message),
            );
          const nodes = visible();
          for (let i = 0; i < nodes.length; i++) {
            const id =
              parser.anchorId?.(nodes[i], i) ||
              nodes[i].getAttribute("data-message-id") ||
              nodes[i].closest("[data-message-id]")?.getAttribute("data-message-id") ||
              nodes[i].id;
            const offset = path.findIndex((m) => m.externalId === id);
            if (offset < from || visited.has(id)) continue;
            const get = () => controls(visible()[i] || nodes[i]);
            const original = get();
            if (!original) continue;
            visited.add(id);
            async function select(target, restore = false) {
              for (let k = 0; k < original.total; k++) {
                if (!restore) await check();
                const c = get();
                if (!c || c.total !== original.total) throw Error("分支控件发生变化");
                if (c.current === target) return;
                const button = c.current < target ? c.next : c.previous;
                if (button.disabled) throw Error("分支无法切换");
                button.click();
                await sleep(700);
                scroll.scrollTop = top;
                await sleep(300);
              }
              throw Error("分支切换超时");
            }
            try {
              for (let target = 1; target <= original.total; target++) {
                if (target === original.current) continue;
                await select(target);
                scope.alternate = true;
                const { rows } = await scan();
                if (
                  !rows[offset] ||
                  rows[offset].externalId === id ||
                  (offset && rows[offset - 1]?.externalId !== path[offset - 1].externalId)
                )
                  throw Error("分支上下文无法对齐");
                rows.forEach((m, j) => {
                  if (!graph.has(m.externalId))
                    graph.set(m.externalId, { ...m, parent: rows[j - 1]?.externalId, active: false });
                });
                // Persist each branch before navigation can invalidate temporary media.
                const branch = rows.slice(offset).map((m) => graph.get(m.externalId));
                await save(page, branch, false);
                await walk(rows, offset + 1);
              }
            } finally {
              await select(original.current, true);
            }
          }
          if (top + scroll.clientHeight >= scroll.scrollHeight - 2) break;
          scroll.scrollTop = top + Math.max(100, scroll.clientHeight * 0.7);
        }
      } finally {
        scroll.scrollTop = start;
      }
    }
    await walk(main, 0);
    return [...graph.values()];
  }
  async function collect(full) {
    try {
      const scanned = full ? await scan() : { page: await snapshot() };
      const { page, rows, continuous, interrupted, switched } = scanned;
      const primary = rows || ordered(page.messages);
      if (!primary.length) {
        return { itemCount: 0, fullCompleted: false, switched: Boolean(switched) };
      }
      const main = primary.map((m, i) => ({ ...m, parent: primary[i - 1]?.externalId, active: true }));
      const prevExternalId = scope?.externalId;
      if (switched && scope) scope.externalId = null;
      let result;
      try {
        result = await save(page, main, continuous, !switched);
      } finally {
        if (switched && scope) scope.externalId = prevExternalId;
      }
      if (full && !interrupted && !switched) {
        const all = await branches(main, page);
        if (all.length > main.length) {
          const updated = await save(page, all, continuous, false);
          result = {
            ...updated,
            assetsTotal: result.assetsTotal,
            assetsSaved: result.assetsSaved,
            assetsFailed: result.assetsFailed,
          };
        }
      }
      result = { ...result, fullCompleted: Boolean(full && !interrupted && !switched), switched: Boolean(switched) };
      const assetText =
        result.assetsTotal > 0 ? `，附件 ${result.assetsSaved}/${result.assetsTotal} 已加密落盘` : "";
      reportActivity(
        "done",
        "深度滚屏补全当前长对话（可选）",
        `✓ 桌面端已接收：「${result.title || page.title}」共 ${result.itemCount ?? main.length} 条消息${assetText}`,
      );
      return result;
    } catch (err) {
      if (err instanceof SessionSwitchedError) {
        return { itemCount: 0, fullCompleted: false, switched: true };
      }
      reportActivity("error", "深度滚屏补全当前长对话（可选）", `✗ ${err.message || "收录失败"}`);
      throw err;
    }
  }
  async function discover() {
    const rows = new Map(),
      sections = new Set();
    // Some providers expose archived conversations only through an explicit list dialog.
    const archiveButton = document.querySelector(
      'button[data-testid="archived-chats"],button[aria-label="Archived chats" i],button[aria-label="已归档的聊天"]',
    );
    const nav = document.querySelector('nav,aside,[role=navigation],[data-testid*="sidebar"]');
    const inSection = location.pathname.startsWith("/g/");
    const list =
      document.querySelector('[role="dialog"]') || (inSection && document.querySelector("main")) || nav;
    const anchor =
      Array.from(list?.querySelectorAll("a[href]") || []).find((a) => dom.entry(a.href, location.origin)) ||
      list?.querySelector("a[href]") ||
      document.querySelector("main a[href]");
    if (!anchor) throw Error("未找到历史会话目录，请展开边栏并确认登录");
    async function scanList(anchor, root) {
      const box = dom.scrollBox(anchor);
      const initial = box.scrollTop;
      try {
        box.scrollTop = 0;
        let stable = 0;
        for (let i = 0; i < 3000; i++) {
          await sleep(450);
          await check();
          const count = rows.size;
          for (const item of dom.directory(document, location.origin)) rows.set(item.id, item);
          if (provider === "chatgpt")
            for (const a of document.querySelectorAll("nav a[href],aside a[href]")) {
              const u = new URL(a.href);
              if (u.origin === location.origin && /^\/g\/[\w-]+(\/project)?\/?$/.test(u.pathname))
                sections.add(u.origin + u.pathname);
            }
          const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 2;
          stable = atEnd && count === rows.size ? stable + 1 : 0;
          if (stable >= 4) {
            const next = root?.querySelector(
              'button[data-testid="next-page"],button[aria-label="Next page" i],button[aria-label="下一页"]',
            );
            if (!next || next.disabled || next.getAttribute("aria-disabled") === "true") break;
            next.click();
            await sleep(850);
            box.scrollTop = 0;
            if (dom.directory(document, location.origin).every((e) => rows.has(e.id))) break;
            stable = 0;
          }
          box.scrollTop += Math.max(120, box.clientHeight * 0.7);
        }
      } finally {
        box.scrollTop = initial;
      }
    }
    await scanList(anchor, list);
    if (archiveButton?.isConnected && !inSection) {
      archiveButton.click();
      await sleep(950);
      await check();
      const dialog = document.querySelector("[role=dialog]");
      const first = dialog?.querySelector("a[href]");
      if (first) await scanList(first, dialog);
    }
    return { entries: [...rows.values()], sections: [...sections] };
  }
  function live(enabled, account, expectedIdentity) {
    observer?.disconnect();
    clearTimeout(timer);
    observer = null;
    if (!enabled) return;
    signature = undefined;
    liveId = read().externalId;
    if (!liveId) throw Error("请先打开会话");
    const update = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        if (read().externalId !== liveId) {
          live(false);
          return;
        }
        if (busy) return;
        const current = read();
        if (!current.ok || current.isStreaming) return;
        const key = JSON.stringify(
          current.messages.map((m) => [m.externalId, m.content, m.assets.map((a) => a.key)]),
        );
        if (signature === key) return;
        try {
          await run({ account, externalId: liveId, identity: expectedIdentity }, () => collect(false));
          signature = key;
        } catch (e) {
          console.warn("AURA", e.message);
        }
      }, 2000);
    };
    observer = new MutationObserver(update);
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
    update();
  }
  async function run(options, fn) {
    if (busy) throw Error("当前页面正在采集");
    busy = true;
    stopped = false;
    scope = options;
    try {
      return await fn();
    } finally {
      busy = false;
    }
  }
  let owned = false;
  // Auto-archive runs silently by default on user-facing tabs without hijacking page scroll.
  if (chrome.storage?.local && !chrome.extension?.inIncognitoContext) {
    const AUTO_KEY = "auraAutoArchiveEnabled";
    let autoEnabled = true;
    let autoTimer = null;
    let lastHref = location.href;
    const syncedSignatures = new Map();
    const failedCooldown = new Map();

    const scheduleAutoSync = (delayMs = 2200) => {
      if (!autoEnabled || owned || document.hidden || busy || observer) return;
      clearTimeout(autoTimer);
      autoTimer = setTimeout(async () => {
        if (!autoEnabled || owned || document.hidden || busy || observer) return;
        const { archiveJob } = await chrome.storage.local.get("archiveJob");
        if (archiveJob?.state === "running") return;
        const page = read();
        if (!page.ok || page.isStreaming || !page.messages.length) return;
        const lastFailAt = failedCooldown.get(page.externalId) || 0;
        if (Date.now() - lastFailAt < 30000) return;
        const sig = JSON.stringify([
          page.externalId,
          page.title,
          page.messages.map((m) => [m.externalId, m.content.length, m.content.slice(-64), m.assets.map((a) => a.key)]),
        ]);
        if (syncedSignatures.get(page.externalId) === sig) return;
        const ident = await identity();
        const account = await resolveAutoAccount(ident);
        const fullKey = provider + ":" + account + ":" + page.externalId;
        const storedFull = (await chrome.storage.local.get("autoFullSynced")).autoFullSynced || {};
        const box = dom.scrollBox(document.querySelector(config.message));
        const hasHiddenHistory = Boolean(box && box.scrollHeight > box.clientHeight + 200);
        const needFullScan = !storedFull[fullKey] && hasHiddenHistory;
        try {
          await sendBadge("syncing", "…");
          const result = await run(
            { account, externalId: page.externalId, title: page.title, identity: ident, auto: true },
            () => collect(needFullScan),
          );
          failedCooldown.delete(page.externalId);
          if (needFullScan && result?.fullCompleted) {
            storedFull[fullKey] = Date.now();
            const entries = Object.entries(storedFull).slice(-300);
            await chrome.storage.local.set({ autoFullSynced: Object.fromEntries(entries) });
          }
          const latestPage = read();
          const finalSig =
            latestPage.ok && latestPage.externalId === page.externalId
              ? JSON.stringify([
                  latestPage.externalId,
                  latestPage.title,
                  latestPage.messages.map((m) => [
                    m.externalId,
                    m.content.length,
                    m.content.slice(-64),
                    m.assets.map((a) => a.key),
                  ]),
                ])
              : sig;
          syncedSignatures.set(page.externalId, finalSig);
          if (syncedSignatures.size > 60) {
            const firstKey = syncedSignatures.keys().next().value;
            syncedSignatures.delete(firstKey);
          }
          await sendBadge("ok", "✓");
          if (chrome.storage?.local && result && result.id) {
            const entry = {
              title: result.title || page.title,
              provider,
              externalId: page.externalId,
              account,
              capturedAt: result.capturedAt || new Date().toISOString(),
              messageCount: result.itemCount ?? page.messages.length,
              assetsTotal: result.assetsTotal || 0,
              assetsSaved: result.assetsSaved || 0,
              recordId: result.id,
              auto: true,
            };
            const prev = (await chrome.storage.local.get("recentCaptures")).recentCaptures || [];
            const recentCaptures = [
              entry,
              ...prev.filter((r) => !(r.provider === entry.provider && r.externalId === entry.externalId)),
            ].slice(0, 8);
            await chrome.storage.local.set({ lastCapture: entry, recentCaptures });
          }
          if (result?.switched || dom.entry(location.href, location.origin)?.id !== page.externalId) {
            scheduleAutoSync(800);
          }
        } catch (e) {
          if (e instanceof SessionSwitchedError) {
            scheduleAutoSync(800);
            return;
          }
          console.warn("AURA auto-sync:", e.message);
          failedCooldown.set(page.externalId, Date.now());
          await sendBadge("error", "!");
        }
      }, delayMs);
    };

    chrome.storage.local.get(AUTO_KEY).then((data) => {
      autoEnabled = data[AUTO_KEY] !== false;
      if (autoEnabled) scheduleAutoSync(2400);
    });
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area !== "local" || !changes[AUTO_KEY]) return;
      autoEnabled = changes[AUTO_KEY].newValue !== false;
      if (!autoEnabled && scope?.auto) stopped = true;
      if (autoEnabled) scheduleAutoSync(800);
    });
    new MutationObserver(() => {
      if (location.href !== lastHref) {
        lastHref = location.href;
        scheduleAutoSync(1800);
      } else {
        scheduleAutoSync(2200);
      }
    }).observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) scheduleAutoSync(1000);
    });
    window.addEventListener("popstate", () => scheduleAutoSync(1000));
    setInterval(() => {
      if (location.href !== lastHref) {
        lastHref = location.href;
        scheduleAutoSync(1200);
      }
    }, 900);
  }
  chrome.runtime.onMessage.addListener((m, _sender, reply) => {
    if (m.type === "get_status") {
      const page = read();
      if (!page.ok && busy) {
        const entry = dom.entry(location.href, location.origin);
        reply({
          ok: true,
          busy: true,
          provider,
          externalId: scope?.externalId || entry?.id || "",
          title: scope?.title || (document.title || "").replace(/\s*[|–-]\s*(ChatGPT|Claude|DeepSeek|Google Gemini)\s*$/i, "").trim() || "当前对话",
          isStreaming: false,
          messages: [],
          liveCaptureEnabled: !!observer,
        });
        return false;
      }
      reply({ ...page, busy, messages: page.messages?.map(() => null), liveCaptureEnabled: !!observer, provider });
      return false;
    }
    if (m.type === "stop_collect") {
      stopped = true;
      reply({ ok: true });
      return false;
    }
    if (!["discover", "collect", "identify", "set_live_capture"].includes(m.type)) return false;
    (async () => {
      if (m.type === "identify" && m.owned) owned = true;
      if (m.type === "identify") return { identity: await identity(), provider };
      if (m.type === "set_live_capture") {
        live(m.enabled, m.account, m.identity);
        return;
      }
      return run(m, () => (m.type === "discover" ? discover() : collect(true)));
    })()
      .then((data) => reply({ ok: true, data }))
      .catch((e) => reply({ ok: false, error: e.message }));
    return true;
  });
})();
