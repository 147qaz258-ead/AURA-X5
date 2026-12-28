import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CaptureOverlay } from "./CaptureOverlay";

describe("CaptureOverlay", () => {
  it("saves a manual note through the shared API and returns the created event", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    render(<CaptureOverlay date="2026-11-18" onClose={vi.fn()} onSaved={onSaved} />);

    await user.type(screen.getByPlaceholderText(/记一下/), "完成面板拆分");
    await user.click(screen.getByRole("button", { name: "记录" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(onSaved.mock.calls[0][0].summary).toBe("完成面板拆分");
    expect(onSaved.mock.calls[0][0].date).toBe("2026-11-18");
  });
});
