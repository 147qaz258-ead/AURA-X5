import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { JSDOM } from "jsdom";
import { describe, expect, it } from "vitest";
const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, "multi-provider-parser.js"), "utf8");
function parse(html, url) {
  const dom = new JSDOM(html, { url, runScripts: "outside-only" });
  dom.window.eval(source);
  return dom.window.AuraMultiProviderParser.parseConversation(dom.window.document, dom.window.location);
}
describe("multi-provider conversation adapters", () => {
  it("captures Claude rows but labels the virtualized DOM as partial", () => {
    const result = parse('<title>Protocol review | Claude</title><div data-testid="transcript-row" data-index="0" data-rs-index="0"><div data-testid="user-message">Review the adapter.</div><div data-testid="assistant-message"><div class="prose">The adapter is modular.</div></div></div>', "https://claude.ai/chat/claude-session-123?session_token=secret#fragment");
    expect(result.ok).toBe(true);
    expect(result.provider).toBe("claude");
    expect(result.externalId).toBe("claude-session-123");
    expect(result.url).toBe("https://claude.ai/chat/claude-session-123");
    expect(result.coverage).toBe("visible_window");
    expect(result.messages.map((item) => item.role)).toEqual(["user", "assistant"]);
    expect(result.messages[1].content).toContain("modular");
  });
  it("captures DeepSeek role attributes and keeps the session id from its route", () => {
    const result = parse('<title>Hardware notes - DeepSeek</title><div data-message-author-role="user" data-message-id="q-1">Find the motor specs.</div><div data-message-author-role="assistant" data-message-id="a-1"><div class="ds-markdown">I found two sources.</div></div>', "https://chat.deepseek.com/a/chat/s/deepseek-session-456");
    expect(result.ok).toBe(true);
    expect(result.provider).toBe("deepseek");
    expect(result.externalId).toBe("deepseek-session-456");
    expect(result.coverage).toBe("visible_window");
    expect(result.messages.map((item) => item.externalId)).toEqual(["q-1", "a-1"]);
  });
  it("captures Gemini custom elements and strips screen-reader labels", () => {
    const result = parse('<title>Math review - Google Gemini</title><div class="conversation-container" id="turn-1"><user-query><div class="query-text"><span class="cdk-visually-hidden">You said</span><p class="query-text-line">Explain limits.</p></div></user-query><model-response><div class="response-content"><h2 class="cdk-visually-hidden">Gemini said</h2><structured-content-container class="model-response-text">A limit describes nearby values.</structured-content-container></div></model-response></div>', "https://gemini.google.com/app/gemini-session-789");
    expect(result.ok).toBe(true);
    expect(result.provider).toBe("gemini");
    expect(result.externalId).toBe("gemini-session-789");
    expect(result.messages.map((item) => item.role)).toEqual(["user", "assistant"]);
    expect(result.messages[0].content).toBe("Explain limits.");
    expect(result.messages[1].content).toContain("nearby values");
    expect(result.messages.join(" ")).not.toContain("Gemini said");
    expect(result.coverage).toBe("visible_window");
  });
  it("refuses unsupported routes and unknown websites instead of guessing", () => {
    expect(parse("<p>Hello</p>", "https://chat.deepseek.com/").code).toBe("not_a_conversation");
    expect(parse("<p>Hello</p>", "https://example.com/chat/1").code).toBe("unsupported_site");
  });
  it("reports streaming pages and does not pretend an empty DOM is a conversation", () => {
    const streaming = parse('<div data-message-author-role="user">Question</div><div data-message-author-role="assistant">Answer</div><div data-is-streaming="true"></div>', "https://chat.deepseek.com/a/chat/s/session-1");
    expect(streaming.isStreaming).toBe(true);
    expect(parse("<main>Welcome</main>", "https://claude.ai/chat/session-1").code).toBe("no_messages_found");
  });
  it("preserves DeepSeek reasoning blocks, fenced code, tables and strips UI svg icons", () => {
    const domSource = readFileSync(join(here, "archive-dom.js"), "utf8");
    const dom = new JSDOM(
      '<title>DeepSeek 推导 - DeepSeek</title>' +
        '<div data-message-author-role="user" data-message-id="u1">求解</div>' +
        '<div data-message-author-role="assistant" data-message-id="a1">' +
        '<div class="ds-think-content">先检查边界条件</div>' +
        '<div class="ds-markdown"><p>结论如下</p><pre><code class="language-python">print(1)</code></pre>' +
        '<table><tr><td>A</td><td>B</td></tr><tr><td>1</td><td>2</td></tr></table>' +
        '<img src="data:image/svg+xml,%3Csvg%3E" alt="ui-icon"><img src="https://chat.deepseek.com/files/plot.png" alt="chart">' +
        "</div></div>",
      { url: "https://chat.deepseek.com/a/chat/s/ds-rich-1", runScripts: "outside-only" },
    );
    dom.window.eval(domSource);
    dom.window.eval(source);
    const result = dom.window.AuraMultiProviderParser.parseConversation(dom.window.document, dom.window.location);
    expect(result.ok).toBe(true);
    expect(result.messages[1].content).toContain("[思考过程]\n先检查边界条件\n[/思考过程]");
    expect(result.messages[1].content).toContain("```python\nprint(1)\n```");
    expect(result.messages[1].content).toContain("| A | B |");
    expect(result.messages[1].content).toContain("[chart]");
    expect(result.messages[1].content).not.toContain("ui-icon");
    expect(result.messages[1].assets).toHaveLength(1);
    expect(result.messages[1].assets[0].name).toBe("chart");
    dom.window.close();
  });
});
