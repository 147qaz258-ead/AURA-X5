import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { JSDOM } from "jsdom";
import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));
const parserSource = readFileSync(join(here, "chatgpt-parser.js"), "utf8");

function parse(html, url = "https://chatgpt.com/c/conversation-123") {
  const dom = new JSDOM(html, { url, runScripts: "outside-only" });
  dom.window.eval(parserSource);
  return dom.window.AuraChatgptParser.parseConversation(dom.window.document, dom.window.location);
}

describe("ChatGPT DOM adapter contract", () => {
  it("preserves message roles, order, code blocks and stable message ids", () => {
    const html = [
      "<title>PhysicalLink 接口设计 | ChatGPT</title>",
      '<main>',
      '<article data-message-author-role="user" data-message-id="m-user-1"><div>请解释这个协议的发现流程。</div></article>',
      '<article data-message-author-role="assistant" data-message-id="m-assistant-1"><div>先发现设备，再读取能力清单。</div><pre><code class="language-ts">const device = await discover();</code></pre></article>',
      "</main>"
    ].join("");
    const result = parse(html);

    expect(result.ok).toBe(true);
    expect(result.provider).toBe("chatgpt");
    expect(result.externalId).toBe("conversation-123");
    expect(result.title).toBe("PhysicalLink 接口设计");
    expect(result.messages.map((message) => message.role)).toEqual(["user", "assistant"]);
    expect(result.messages.map((message) => message.externalId)).toEqual(["m-user-1", "m-assistant-1"]);
    expect(result.messages[1].content).toContain(String.fromCharCode(96).repeat(3) + "ts");
    expect(result.messages[1].ordinal).toBe(1);
  });

  it("refuses a new chat page without a conversation id", () => {
    const result = parse(
      '<article data-message-author-role="user">hello</article>',
      "https://chatgpt.com/"
    );
    expect(result.ok).toBe(false);
    expect(result.code).toBe("not_a_conversation");
  });

  it("parses the 2026 virtualized turn DOM: roles, ids and speaker headers", () => {
    const html = [
      "<title>分析老师态度和合作策略 - ChatGPT</title>",
      "<main>",
      '<div data-virtualized-turn=""><div data-turn-key="turn-1"><div data-turn-transcript="live">',
      '<h4 data-conversation-role="user">你说：</h4>',
      '<div data-user-message-bubble="true" data-user-message-has-prompt="true">你还记得我们之前的 hot 吗</div>',
      '<div data-transcript-key="assistant-message-0" data-turn-response="answer" data-local-conversation-final-assistant="true">',
      '<div data-final-response="" data-content-search-unit-key="turn-1:2:assistant" data-chatgpt-assistant-response="">',
      '<h4 data-conversation-role="assistant">ChatGPT 说：ChatGPT</h4>',
      "<p>我刚刚尝试检索了一下我们之前的聊天记录。</p>",
      "</div></div>",
      "</div></div></div>",
      "</main>",
    ].join("");
    const result = parse(html, "https://chatgpt.com/c/6b2adbaa-1710-83e9-b546-c594c93ebe02");

    expect(result.ok).toBe(true);
    expect(result.title).toBe("分析老师态度和合作策略");
    expect(result.messages.map((message) => message.role)).toEqual(["user", "assistant"]);
    expect(result.messages.map((message) => message.externalId)).toEqual([
      "turn-1:user",
      "turn-1:2:assistant",
    ]);
    expect(result.messages[0].content).toBe("你还记得我们之前的 hot 吗");
    expect(result.messages[1].content).toContain("我刚刚尝试检索了一下");
    expect(result.messages[1].content).not.toContain("ChatGPT 说");
    expect(result.messages[1].content).not.toContain("你说");
  });

  it("disambiguates multiple assistant response blocks within the same turn key", () => {
    const html = [
      '<div data-turn-key="turn-multi">',
      '<div data-user-message-bubble="true">问题</div>',
      '<div data-transcript-key="thought-0"><div data-chatgpt-assistant-response="">思考摘要</div></div>',
      '<div data-transcript-key="answer-1"><div data-chatgpt-assistant-response="">最终回答</div></div>',
      '<div data-chatgpt-assistant-response="">补充段落A</div>',
      '<div data-chatgpt-assistant-response="">补充段落B</div>',
      "</div>",
    ].join("");
    const result = parse(html);
    expect(result.ok).toBe(true);
    const ids = result.messages.map((m) => m.externalId);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("reports an empty or changed page structure instead of inventing messages", () => {
    const result = parse("<main><div>Welcome to ChatGPT</div></main>");
    expect(result.ok).toBe(false);
    expect(result.code).toBe("no_messages_found");
  });
});
