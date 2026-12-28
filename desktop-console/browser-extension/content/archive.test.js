import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { it, expect, vi } from "vitest";
const source = (name) => readFileSync(fileURLToPath(new URL(name, import.meta.url)), "utf8");
function create(html, url = "https://chatgpt.com/c/test") {
  const { window } = new JSDOM(html, { url, runScripts: "outside-only" });
  for (const file of ["archive-dom.js", "chatgpt-parser.js", "multi-provider-parser.js"])
    window.eval(source(file));
  return window;
}
it.each([200, 1000, 5000])(
  "joins %i messages from overlapping moving windows without duplicate turns",
  (size) => {
    const w = create("");
    let rows = [];
    const all = Array.from({ length: size }, (_, i) => ({ externalId: "m" + i, content: "same" }));
    for (let end = size; end > 0; end -= 20) {
      const result = w.AuraArchiveDOM.merge(rows, all.slice(Math.max(0, end - 30), end));
      expect(result.gap).toBe(false);
      rows = result.messages;
    }
    expect(rows.map((m) => m.externalId)).toEqual(all.map((m) => m.externalId));
    expect(w.AuraArchiveDOM.merge(rows, [{ externalId: "unrelated", content: "unknown" }]).gap).toBe(true);
    w.close();
  },
);
it("collects unique same-origin history links and omits message links and URL secrets", () => {
  const w = create(
    '<nav><a href="/c/A?token=redacted">A</a><a href="/c/A">A2</a><a href="/g/g-demo/c/B#old">B</a><a href="https://x.com/c/other">x</a></nav><main><article data-message-author-role="assistant"><a href="/c/legal">not history</a></article></main>',
  );
  expect(w.AuraArchiveDOM.directory(w.document, w.location.origin).map((e) => e.url)).toEqual([
    "https://chatgpt.com/c/A",
    "https://chatgpt.com/g/g-demo/c/B",
  ]);
  w.close();
});
it.each([
  ["https://claude.ai/chat/aaa", "/chat/aaa"],
  ["https://gemini.google.com/u/1/app/aaa", "/u/1/app/aaa"],
  ["https://chat.deepseek.com/a/chat/s/aaa", "/a/chat/s/aaa"],
])("discovers supported routes on %s", (url, path) => {
  const w = create('<aside><a href="' + path + '">A</a></aside>', url);
  expect(w.AuraArchiveDOM.directory(w.document, w.location.origin)[0].id).toBe("aaa");
  w.close();
});
it("retains media-only turns without persisting signed URLs in the transcript", () => {
  const w = create(
    '<article data-message-author-role="user" data-message-id="u"><img src="/thumb.png?token=private"></article><article data-message-author-role="assistant" data-message-id="a"><a download="report.pdf" href="/files/report?token=private"></a></article>',
  );
  const page = w.AuraChatgptParser.parseConversation(w.document, w.location);
  expect(page.messages).toHaveLength(2);
  expect(page.messages[0].assets[0].reason).toMatch(/缩略图/);
  expect(page.messages[1].assets[0].name).toBe("report.pdf");
  expect(page.messages.map((m) => m.content).join()).not.toContain("private");
  w.close();
});
it.each(["legacy", "modern"])("archives existing %s versions and restores selection", async (layout) => {
  const modern = layout === "modern";
  const w = create(
    modern
      ? '<main><div data-turn-key="turn"><div data-turn-transcript="live"><div data-user-message-bubble>question</div><div data-chatgpt-assistant-response data-content-search-unit-key="turn:2:assistant">second</div></div><span><button aria-label="上一条回复"></button><span id="counter">2 / 2</span><button aria-label="下一条回复"></button></span></div></main>'
      : '<main><article data-message-author-role="user" data-message-id="q">question</article><article><div data-message-author-role="assistant" data-message-id="a2">second</div><span><button aria-label="Previous response"></button><span id="counter">2 / 2</span><button aria-label="Next response"></button></span></article></main>',
  );
  const node = w.document.querySelector(modern ? "[data-chatgpt-assistant-response]" : "div");
  const question = modern ? "turn:user" : "q";
  const answer = (n) => (modern ? "turn:" + n + ":assistant" : "a" + n);
  const prop = modern ? "contentSearchUnitKey" : "messageId";
  const [prev, next] = w.document.querySelectorAll("button");
  for (const [button, num] of [
    [prev, 1],
    [next, 2],
  ])
    button.onclick = () => {
      node.dataset[prop] = answer(num);
      node.textContent = "answer" + num;
      w.document.querySelector("#counter").textContent = num + " / 2";
    };
  let handle;
  const saves = [];
  w.chrome = {
    runtime: {
      onMessage: {
        addListener: (fn) => {
          handle = fn;
        },
      },
      sendMessage: vi.fn(async (msg) => {
        saves.push(msg.payload);
        return { ok: true, data: { id: "db-record" } };
      }),
    },
  };
  w.setTimeout = (fn) => queueMicrotask(fn);
  w.eval(source("collect.js"));
  const r = await new Promise((resolve) =>
    handle({ type: "collect", account: "demo", externalId: "test" }, {}, resolve),
  );
  expect(r.ok, r.error).toBe(true);
  expect(saves.at(-1).messages.map((m) => [m.externalId, m.active, m.parent])).toEqual([
    [question, true, undefined],
    [answer(2), true, question],
    [answer(1), false, question],
  ]);
  expect(node.dataset[prop]).toBe(answer(2));
  w.close();
});

it("pairs delayed answers by turn without inventing missing answers or moving branches", () => {
  const w = create("");
  const rows = ["x:user", "y:user", "z:user", "z:2:assistant", "x:1:assistant"].map((externalId) => ({
    externalId,
    role: externalId.split(":").at(-1),
  }));
  expect(w.AuraChatgptParser.orderTurns(rows)).toEqual([rows[0], rows[4], rows[1], rows[2], rows[3]]);
  rows.push({ externalId: "x:2:assistant", role: "assistant" });
  expect(w.AuraChatgptParser.orderTurns(rows)).toEqual(rows);
  w.close();
});

it("still aligns paired turns when a virtualized window has an orphan leading answer or legacy id", () => {
  const w = create("");
  const rows = [
    { externalId: "old:1:assistant", role: "assistant" },
    { externalId: "legacy-msg-0", role: "user" },
    { externalId: "t1:user", role: "user" },
    { externalId: "t2:user", role: "user" },
    { externalId: "t2:1:assistant", role: "assistant" },
    { externalId: "t1:1:assistant", role: "assistant" },
  ];
  expect(w.AuraChatgptParser.orderTurns(rows).map((r) => r.externalId)).toEqual([
    "old:1:assistant",
    "legacy-msg-0",
    "t1:user",
    "t1:1:assistant",
    "t2:user",
    "t2:1:assistant",
  ]);
  w.close();
});

it("picks highest-resolution responsive picture/srcset images and file_ ids without false thumbnail blocks", () => {
  const w = create(
    '<div data-turn-key="imgturn"><div data-chatgpt-assistant-response="true">' +
      '<picture><source srcset="https://files.oaiusercontent.com/small.webp 400w, https://files.oaiusercontent.com/full.webp 1600w"><img src="https://files.oaiusercontent.com/fallback.png" alt="generated"></picture>' +
      '<img src="/backend-api/estuary/content?id=file_0000abc123" alt="uploaded">' +
      "</div></div>",
  );
  const [msg] = w.AuraChatgptParser.parseConversation(w.document, w.location).messages;
  expect(msg.assets).toHaveLength(2);
  expect(msg.assets[0].src).toBe("https://files.oaiusercontent.com/full.webp");
  expect(msg.assets[0].reason).toBeUndefined();
  expect(msg.assets[1].key).toBe("file_0000abc123");
  expect(msg.assets[1].reason).toBeUndefined();
  expect(
    w.AuraArchiveDOM.isAllowedAssetUrl(
      new URL("https://files.oaiusercontent.com/signed.png?sig=1"),
      "https://chatgpt.com",
    ),
  ).toBe(true);
  expect(
    w.AuraArchiveDOM.isAllowedAssetUrl(
      new URL("https://evil.example.com/signed.png"),
      "https://chatgpt.com",
    ),
  ).toBe(false);
  w.close();
});

it("resolves ChatGPT account identity via /api/auth/session JSON and falls back to SW proxy on CORS fetch failure", async () => {
  const w = create(
    '<button aria-label="打开个人资料菜单"></button>' +
      '<div data-turn-key="t1"><div data-user-message-bubble="true">hello</div>' +
      '<div data-chatgpt-assistant-response="true" data-content-search-unit-key="t1:1:assistant">see<img src="https://files.oaiusercontent.com/pic.png" alt="chart"></div></div>',
  );
  let handle;
  const sent = [];
  w.chrome = {
    runtime: {
      onMessage: {
        addListener: (fn) => {
          handle = fn;
        },
      },
      sendMessage: vi.fn(async (msg) => {
        sent.push(msg);
        if (msg.type === "archive_page") return { ok: true, data: { id: "rec-1", itemCount: 2 } };
        if (msg.type === "archive_chunk") return { ok: true, data: { saved: false } };
        if (msg.type === "archive_fetch_asset") return { ok: true, data: { saved: true } };
        return { ok: true, data: {} };
      }),
    },
  };
  Object.defineProperty(w.document, "hidden", { value: false, configurable: true });
  Object.defineProperty(w, "crypto", { value: globalThis.crypto, configurable: true });
  w.TextEncoder = globalThis.TextEncoder;
  w.fetch = vi.fn(async (url) => {
    const href = String(url);
    if (href === "/api/auth/session") {
      return {
        ok: true,
        headers: { get: () => "application/json; charset=utf-8" },
        json: async () => ({ user: { id: "user-abc-999", email: "user@example.com" } }),
      };
    }
    throw new TypeError("Failed to fetch (CORS)");
  });
  w.setTimeout = (fn) => queueMicrotask(fn);
  w.eval(source("collect.js"));

  const ident = await new Promise((resolve) => handle({ type: "identify" }, {}, resolve));
  expect(ident.ok).toBe(true);
  expect(ident.data.identity).toMatch(/^[0-9a-f]{64}$/);
  expect(ident.data.identity).not.toContain("user-abc-999");

  const collected = await new Promise((resolve) =>
    handle({ type: "collect", account: "personal", externalId: "test", identity: ident.data.identity }, {}, resolve),
  );
  expect(collected.ok, collected.error).toBe(true);
  expect(sent.some((m) => m.type === "archive_fetch_asset" && m.request.url === "https://files.oaiusercontent.com/pic.png")).toBe(true);
  w.close();
});

it("auto-archives a conversation silently with zero configuration and emits badge status", async () => {
  const w = create(
    '<button aria-label="打开个人资料菜单"></button>' +
      '<div data-turn-key="a1"><div data-user-message-bubble="true">auto question</div>' +
      '<div data-chatgpt-assistant-response="true" data-content-search-unit-key="a1:1:assistant">auto answer</div></div>',
  );
  const sent = [];
  const store = {};
  Object.defineProperty(w.document, "hidden", { value: false, configurable: true });
  Object.defineProperty(w, "crypto", { value: globalThis.crypto, configurable: true });
  w.TextEncoder = globalThis.TextEncoder;
  w.fetch = vi.fn(async () => ({
    ok: true,
    headers: { get: () => "application/json" },
    json: async () => ({ user: { id: "user-auto-42" } }),
  }));
  w.chrome = {
    storage: {
      local: {
        get: vi.fn(async (keys) => {
          if (typeof keys === "string") return { [keys]: store[keys] };
          return { ...store };
        }),
        set: vi.fn(async (obj) => {
          Object.assign(store, obj);
        }),
      },
      onChanged: { addListener: vi.fn() },
    },
    runtime: {
      onMessage: { addListener: vi.fn() },
      sendMessage: vi.fn(async (msg) => {
        sent.push(msg);
        if (msg.type === "archive_page") return { ok: true, data: { id: "auto-rec-1", title: "test", itemCount: 2 } };
        return { ok: true, data: {} };
      }),
    },
  };
  w.setTimeout = (fn) => {
    queueMicrotask(fn);
    return 1;
  };
  w.clearTimeout = () => {};
  w.eval(source("collect.js"));
  await vi.waitFor(
    () => {
      expect(sent.some((m) => m.type === "archive_page")).toBe(true);
      expect(store.recentCaptures?.[0]?.recordId).toBe("auto-rec-1");
    },
    { timeout: 1500 },
  );

  const archived = sent.find((m) => m.type === "archive_page");
  expect(archived).toBeTruthy();
  expect(archived.account).toMatch(/^chatgpt-[0-9a-f]{8}$/);
  expect(sent.some((m) => m.type === "archive_badge" && m.state === "ok" && m.text === "✓")).toBe(true);
  expect(store.recentCaptures?.[0]?.recordId).toBe("auto-rec-1");
  w.close();
});

it("distinguishes lazy originals, thumbnails, unresolved images and inline UI icons", () => {
  const w = create(
    '<div data-turn-key="abc"><div data-user-message-bubble="true" data-created-at="1700000000">Q' +
      '<img src="data:image/svg+xml;charset=utf-8,%3Csvg%3E" alt="icon"><img width="16" height="16" src="/icon.png">' +
      '<a href="/files/pic.png?token=private"><img src="/thumb.jpg"></a>' +
      '<img data-src="/show?id=file-42&token=private"><img alt="missing">' +
      '<a download="note.pdf" href="/files/t"><img src="data:image/svg+xml,%3Csvg%3E"></a></div>' +
      '<div data-chatgpt-assistant-response>Answer<time datetime="2026-08-20T12:00:00+08:00"></time></div></div>',
  );
  const [q, a] = w.AuraChatgptParser.parseConversation(w.document, w.location).messages;
  expect(q.sourceTimestamp).toBe("2023-11-14T22:13:20.000Z");
  expect(a.sourceTimestamp).toBe("2026-08-20T04:00:00.000Z");
  expect(q.assets).toHaveLength(4);
  expect(q.assets[0].src).toContain("/files/pic.png");
  expect(q.assets[1].key).toBe("file-42");
  expect(q.assets[2].reason).toMatch(/缺少/);
  expect(q.assets[3]).toMatchObject({ kind: "file", name: "note.pdf" });
  expect(q.content).not.toMatch(/private|icon|data:/);
  w.close();
});

it("retains original media and timestamps across partial rerenders", () => {
  const w = create('<div data-user-message-bubble data-created-at="not-a-date">hello</div>');
  const m = w.AuraChatgptParser.parseConversation(w.document, w.location).messages[0];
  expect(m.sourceTimestamp).toBeNull();
  const original = { key: "one", src: "/original" };
  const old = { ...m, sourceTimestamp: "2026-12-01T01:00:00Z", assets: [original] };
  const { messages } = w.AuraArchiveDOM.merge(
    [old],
    [{ ...m, content: "hello again", assets: [{ key: "one", reason: "preview" }] }],
  );
  expect(messages[0]).toMatchObject({
    content: "hello again",
    sourceTimestamp: old.sourceTimestamp,
    assets: [original],
  });
  w.close();
});
