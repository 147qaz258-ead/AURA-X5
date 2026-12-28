import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MarkdownContent } from "./MarkdownContent";

describe("MarkdownContent", () => {
  it("renders long-form document blocks, tables, tasks, images and safe links", () => {
    const onOpenLink = vi.fn();
    render(
      <MarkdownContent
        onOpenLink={onOpenLink}
        source={[
          "# 项目记录",
          "",
          "## 技术背景",
          "",
          "这里有 **重点**、*补充说明* 和 `inline code`。",
          "",
          "- [x] 已完成调研",
          "- [ ] 准备下一步实验",
          "",
          "| 项目 | 状态 |",
          "| --- | --- |",
          "| 原型 | 进行中 |",
          "",
          "> 记录重要结论",
          "",
          "[官方资料](https://example.com/docs)",
          "",
          "![结构示意图](https://example.com/diagram.png)",
          "",
          "```text",
          "prototype: ready",
          "```",
        ].join("\n")}
      />,
    );

    expect(screen.getByRole("heading", { level: 1, name: "项目记录" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "技术背景" })).toBeInTheDocument();
    expect(screen.getByText("重点")).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    expect(screen.getByRole("table")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "官方资料" });
    expect(link).toHaveAttribute("href", "https://example.com/docs");
    expect(link).not.toHaveAttribute("target");
    fireEvent.click(link);
    expect(onOpenLink).toHaveBeenCalledWith("https://example.com/docs");
    expect(screen.getByRole("img", { name: "结构示意图" })).toHaveAttribute("src", "https://example.com/diagram.png");
    expect(screen.getByText("prototype: ready")).toBeInTheDocument();
  });

  it("renders raw HTML as text and does not turn unsafe URL schemes into links", () => {
    render(
      <MarkdownContent source={"<script>alert(1)</script>\n\n[危险链接](javascript:alert(1))"} onOpenLink={() => {}} />,
    );

    expect(screen.getByText("<script>alert(1)</script>")).toBeInTheDocument();
    expect(screen.getByText("[危险链接](javascript:alert(1))")).toBeInTheDocument();
    expect(document.querySelector("script")).toBeNull();
    expect(screen.queryByRole("link", { name: "危险链接" })).not.toBeInTheDocument();
  });
});
