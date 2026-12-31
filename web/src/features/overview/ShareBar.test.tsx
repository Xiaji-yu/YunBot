import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ShareBar, type ShareBarItem } from "./ShareBar";

const THREE: ShareBarItem[] = [
  { label: "primary-engine", value: 6_000 },
  { label: "fallback-engine", value: 2_000 },
  { label: "kb:digest", value: 1_000 },
];

function segmentsOf(bar: Element) {
  return Array.from(bar.querySelectorAll("span")) as HTMLElement[];
}

function widthOf(segment: HTMLElement) {
  return Number.parseFloat(segment.style.width);
}

describe("ShareBar", () => {
  it("renders one segment per item whose widths add up to 100%", () => {
    const { container } = render(<ShareBar items={THREE} ariaLabel="今日按模型 Token 占比" />);

    const bar = container.firstElementChild as HTMLElement;
    expect(bar).not.toBeNull();
    expect(bar.getAttribute("aria-label")).toBe("今日按模型 Token 占比");
    expect(screen.getByRole("img", { name: "今日按模型 Token 占比" })).toBe(bar);

    const segments = segmentsOf(bar);
    expect(segments).toHaveLength(3);
    const widths = segments.map(widthOf);
    expect(widths.reduce((sum, width) => sum + width, 0)).toBeCloseTo(100, 3);
    // 输入顺序即渲染顺序；最大项最宽。
    expect(widths[0]).toBeGreaterThan(widths[1]);
    expect(widths[1]).toBeGreaterThan(widths[2]);
  });

  it("puts the accent colour on the widest segment and steps the rest down the grey scale", () => {
    const { container } = render(<ShareBar items={THREE} ariaLabel="今日按模型 Token 占比" />);
    const [widest, second, third] = segmentsOf(container.firstElementChild as HTMLElement);

    expect(widest.getAttribute("style")).toContain("var(--accent)");
    expect(second.getAttribute("style")).toContain("var(--ink-soft)");
    expect(third.getAttribute("style")).toContain("var(--line)");
  });

  it("keeps the last grey tier for every segment past the fourth", () => {
    const many: ShareBarItem[] = [
      { label: "a", value: 600 },
      { label: "b", value: 500 },
      { label: "c", value: 400 },
      { label: "d", value: 300 },
      { label: "e", value: 200 },
      { label: "f", value: 100 },
    ];
    const { container } = render(<ShareBar items={many} ariaLabel="今日按路由 Token 占比" />);
    const segments = segmentsOf(container.firstElementChild as HTMLElement);

    expect(segments).toHaveLength(6);
    expect(segments[3].getAttribute("style")).toContain("var(--line-soft)");
    expect(segments[4].getAttribute("style")).toContain("var(--line-soft)");
    expect(segments[5].getAttribute("style")).toContain("var(--line-soft)");
    expect(segments.map(widthOf).reduce((sum, width) => sum + width, 0)).toBeCloseTo(100, 3);
  });

  it("titles every segment with its label and a one-decimal percentage", () => {
    const { container } = render(<ShareBar items={THREE} ariaLabel="今日按模型 Token 占比" />);
    const segments = segmentsOf(container.firstElementChild as HTMLElement);

    expect(segments[0]).toHaveAttribute("title", "primary-engine 66.7%");
    expect(segments[1]).toHaveAttribute("title", "fallback-engine 22.2%");
    expect(segments[2]).toHaveAttribute("title", "kb:digest 11.1%");
  });

  it("gives the widest segment the accent colour even when the input is unsorted", () => {
    const unsorted: ShareBarItem[] = [
      { label: "small", value: 1 },
      { label: "big", value: 9 },
      { label: "middle", value: 5 },
    ];
    const { container } = render(<ShareBar items={unsorted} ariaLabel="今日按路由 Token 占比" />);
    const segments = segmentsOf(container.firstElementChild as HTMLElement);

    expect(segments[0]).toHaveAttribute("title", "small 6.7%");
    expect(segments[1]).toHaveAttribute("title", "big 60.0%");
    expect(segments[2]).toHaveAttribute("title", "middle 33.3%");
    // 配色按值排名（并列保持输入顺序），不按输入顺序。
    expect(segments[1].getAttribute("style")).toContain("var(--accent)");
    expect(segments[2].getAttribute("style")).toContain("var(--ink-soft)");
    expect(segments[0].getAttribute("style")).toContain("var(--line)");
  });

  it("fills the whole bar with the accent colour for a single item", () => {
    const { container } = render(
      <ShareBar items={[{ label: "chat", value: 18_000 }]} ariaLabel="今日按路由 Token 占比" />,
    );
    const segments = segmentsOf(container.firstElementChild as HTMLElement);

    expect(segments).toHaveLength(1);
    expect(widthOf(segments[0])).toBeCloseTo(100, 3);
    expect(segments[0]).toHaveAttribute("title", "chat 100.0%");
    expect(segments[0].getAttribute("style")).toContain("var(--accent)");
  });

  it("renders nothing for an empty list or an all-zero list", () => {
    const empty = render(<ShareBar items={[]} ariaLabel="今日按模型 Token 占比" />);
    expect(empty.container.firstChild).toBeNull();

    const zeros = render(
      <ShareBar
        items={[{ label: "primary-engine", value: 0 }, { label: "fallback-engine", value: 0 }]}
        ariaLabel="今日按模型 Token 占比"
      />,
    );
    expect(zeros.container.firstChild).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
  });
});
