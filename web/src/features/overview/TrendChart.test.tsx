import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { UsagePoint } from "../../lib/api/types";
import { TrendChart } from "./TrendChart";

function point(date: string, prompt: number, completion: number): UsagePoint {
  return {
    date,
    prompt,
    completion,
    total: prompt + completion,
    chat_requests: 1,
    embedding_tokens: 0,
    embedding_requests: 1,
  };
}

const sevenDays = [
  point("2026-12-20", 700, 300),
  point("2026-12-21", 1_400, 600),
  point("2026-12-22", 2_100, 900),
  point("2026-12-23", 2_800, 1_200),
  point("2026-12-24", 3_500, 1_500),
  point("2026-12-25", 4_200, 1_800),
  point("2026-12-26", 4_900, 2_100),
];

const SECOND_DAY_TOOLTIP = "2026-12-21 · Prompt 1,400 · Completion 600 · 合计 2,000";

describe("TrendChart", () => {
  it("draws prompt and completion polylines plus four dashed grid lines", () => {
    const { container } = render(<TrendChart points={sevenDays} />);
    const wrap = container.firstElementChild as HTMLElement;
    expect(wrap).toHaveAttribute("aria-hidden", "true");
    // 装饰图形：不给图表加 role / aria-label，明细在下方每日表里。
    expect(wrap.querySelector("[role]")).toBeNull();
    expect(wrap.getAttribute("aria-label")).toBeNull();

    const svg = wrap.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg).toHaveAttribute("width", "100%");

    expect(svg?.querySelectorAll("polyline")).toHaveLength(2);
    const prompt = svg?.querySelector('polyline[data-series="prompt"]');
    const completion = svg?.querySelector('polyline[data-series="completion"]');
    expect(prompt).toHaveAttribute("stroke", "var(--ink)");
    expect(completion).toHaveAttribute("stroke", "var(--accent)");
    for (const line of [prompt, completion]) {
      expect(line).toHaveAttribute("fill", "none");
      expect(line).toHaveAttribute("vector-effect", "non-scaling-stroke");
      const coordinates = (line?.getAttribute("points") ?? "").trim().split(/\s+/);
      expect(coordinates).toHaveLength(7);
    }

    const grid = Array.from(svg?.querySelectorAll("line") ?? []);
    expect(grid).toHaveLength(4);
    for (const item of grid) {
      expect(item).toHaveAttribute("stroke", "var(--line-soft)");
      expect(item).toHaveAttribute("stroke-dasharray");
      // 水平线：y1 === y2 且横跨整个绘图区。
      expect(item.getAttribute("y1")).toBe(item.getAttribute("y2"));
      expect(item.getAttribute("x1")).not.toBe(item.getAttribute("x2"));
    }
  });

  it("shows the tooltip for the hovered day and hides it on leave", () => {
    const { container } = render(<TrendChart points={sevenDays} />);

    expect(screen.queryByTestId("trend-tooltip")).toBeNull();
    expect(screen.queryByText(SECOND_DAY_TOOLTIP)).toBeNull();

    const hits = container.querySelectorAll("[data-hit]");
    expect(hits).toHaveLength(7);

    fireEvent.mouseEnter(hits[1]);
    expect(screen.getByTestId("trend-tooltip")).toHaveTextContent(SECOND_DAY_TOOLTIP);
    expect(screen.getByText(SECOND_DAY_TOOLTIP)).toBeInTheDocument();

    fireEvent.mouseLeave(hits[1]);
    expect(screen.queryByTestId("trend-tooltip")).toBeNull();
  });

  it("shows the tooltip on touch and pointer press for coarse pointers", () => {
    const { container } = render(<TrendChart points={sevenDays} />);
    const hits = container.querySelectorAll("[data-hit]");

    fireEvent.pointerDown(hits[2]);
    expect(screen.getByTestId("trend-tooltip"))
      .toHaveTextContent("2026-12-22 · Prompt 2,100 · Completion 900 · 合计 3,000");

    // 手指抬起后触点消失，不是「移开」，提示框必须留着给触屏用户看。
    fireEvent.pointerLeave(hits[2], { pointerType: "touch" });
    expect(screen.getByTestId("trend-tooltip")).toBeInTheDocument();

    // 鼠标移开照常清空。
    fireEvent.pointerLeave(hits[2], { pointerType: "mouse" });
    expect(screen.queryByTestId("trend-tooltip")).toBeNull();

    fireEvent.touchStart(hits[4]);
    expect(screen.getByTestId("trend-tooltip"))
      .toHaveTextContent("2026-12-24 · Prompt 3,500 · Completion 1,500 · 合计 5,000");
  });

  it("renders an empty series without throwing", () => {
    expect(() => render(<TrendChart points={[]} />)).not.toThrow();

    const { container } = render(<TrendChart points={[]} />);
    expect(container.querySelectorAll("polyline")).toHaveLength(0);
    expect(container.querySelectorAll("[data-hit]")).toHaveLength(0);
    expect(screen.queryByTestId("trend-tooltip")).toBeNull();
    expect(document.documentElement.scrollWidth)
      .toBeLessThanOrEqual(document.documentElement.clientWidth);
  });
});
