import { describe, expect, it } from "vitest";
import { humanizeError } from "./errorTranslator";
import { DesktopOnlyError } from "./runtime";

describe("humanizeError", () => {
  it("translates Failed to fetch into clear actionable Chinese guidance", () => {
    const msg = humanizeError(new TypeError("Failed to fetch"), {
      endpoint: "http://192.168.18.219:18080",
      action: "连接设备",
    });
    expect(msg).toContain("无法连接到 AURA-X5 设备");
    expect(msg).toContain("192.168.18.219:18080");
    expect(msg).not.toContain("Failed to fetch");
  });

  it("translates Tauri invoke undefined errors without leaking raw JS TypeError", () => {
    const msg = humanizeError(new TypeError("Cannot read properties of undefined (reading 'invoke')"), {
      action: "受控鼠标演示",
    });
    expect(msg).toContain("请在 AURA 桌面客户端中执行");
    expect(msg).not.toContain("invoke");
  });

  it("preserves DesktopOnlyError message directly", () => {
    const msg = humanizeError(new DesktopOnlyError("原生鼠标控制"));
    expect(msg).toContain("原生鼠标控制");
    expect(msg).toContain("AURA 桌面客户端");
  });
});
