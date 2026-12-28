import parserSource from "../../browser-extension/content/chatgpt-parser.js?raw";
import { beforeEach, describe, expect, it } from "vitest";

function parse(
  html: string,
  url = "https://chatgpt.com/c/conversation-123",
) {
  const parsedUrl = new URL(url);
  document.body.innerHTML = html;
  const title = html.match(/<title[^>]*>([\s\S]*?)<\/title>/i)?.[1] ?? "";
  document.title = title;
  window.eval(parserSource);
  return (window as any).AuraChatgptParser.parseConversation(document, {
    href: url,
    hostname: parsedUrl.hostname,
  });
}

describe("ChatGPT live DOM adapter", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    document.title = "";
  });

  it("preserves message roles, order, code blocks, links, images and stable ids", () => {
    const html = [
      "<title>PhysicalLink 接口设计 | ChatGPT</title>",
      "<main>",
      '<article data-message-author-role="user" data-message-id="m-user-1"><div>请解释这个协议的发现流程。</div></article>',
      '<article data-message-author-role="assistant" data-message-id="m-assistant-1"><div>先发现设备，再读取能力清单。</div><pre><code class="language-ts">const device = await discover();</code></pre><a href="https://docs.example.com/reference">接口文档</a><img alt="示意图" src="https://images.example.com/diagram.png"></article>',
      "</main>",
    ].join("");
    const result = parse(html, "https://chatgpt.com/c/conversation-123?token=private#fragment");

    expect(result.ok).toBe(true);
    expect(result.url).toBe("https://chatgpt.com/c/conversation-123");
    expect(result.coverage).toBe("visible_window");
    expect(result.coverageNote).toContain("虚拟化");
    expect(result.provider).toBe("chatgpt");
    expect(result.externalId).toBe("conversation-123");
    expect(result.title).toBe("PhysicalLink 接口设计");
    expect(result.messages.map((message: { role: string }) => message.role)).toEqual(["user", "assistant"]);
    expect(result.messages.map((message: { externalId: string }) => message.externalId)).toEqual(["m-user-1", "m-assistant-1"]);
    expect(result.messages[1].content).toContain(String.fromCharCode(96).repeat(3) + "ts");
    expect(result.messages[1].content).toContain("[接口文档](https://docs.example.com/reference)");
    expect(result.messages[1].content).toContain("[示意图](https://images.example.com/diagram.png)");
    expect(result.messages[1].ordinal).toBe(1);
  });

  it("uses the first user message when the page title is still generic", () => {
    const result = parse(
      '<title>ChatGPT</title><article data-message-author-role="user">本地项目构建记录</article>',
    );
    expect(result.ok).toBe(true);
    expect(result.title).toBe("本地项目构建记录");
  });

  it("refuses a new chat page without a conversation id", () => {
    const result = parse(
      '<article data-message-author-role="user">hello</article>',
      "https://chatgpt.com/",
    );
    expect(result.ok).toBe(false);
    expect(result.code).toBe("not_a_conversation");
  });

  it("reports a changed page structure instead of inventing messages", () => {
    const result = parse("<main><div>Welcome to ChatGPT</div></main>");
    expect(result.ok).toBe(false);
    expect(result.code).toBe("no_messages_found");
  });
});
