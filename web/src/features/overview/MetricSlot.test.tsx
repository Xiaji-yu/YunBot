import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MetricBars, MetricSparkline } from "./MetricSlot";

const seven = [1, 2, 3, 4, 5, 6, 7];

function svgOf(container: HTMLElement) {
  const svg = container.querySelector("svg");
  expect(svg).not.toBeNull();
  return svg as SVGSVGElement;
}

describe("MetricSparkline", () => {
  it("draws an aria-hidden accent polyline inside a viewBox that cannot overflow", () => {
    const { container } = render(<MetricSparkline values={seven} />);
    const svg = svgOf(container);

    expect(svg).toHaveAttribute("aria-hidden", "true");
    expect(svg).toHaveAttribute("viewBox");
    expect(svg).toHaveAttribute("width", "100%");
    // 不用 preserveAspectRatio="none" 拉伸，等比自适应才撑不出横向滚动条。
    expect(svg.getAttribute("preserveAspectRatio")).not.toBe("none");
    expect(svg.querySelectorAll("polyline, path")).toHaveLength(1);

    const line = svg.querySelector("polyline, path") as SVGElement;
    expect(line).toHaveAttribute("stroke", "var(--accent)");
    expect(line).toHaveAttribute("stroke-width", "1.5");
    expect(line).toHaveAttribute("fill", "none");

    const points = (line.getAttribute("points") ?? "").trim().split(/\s+/);
    expect(points).toHaveLength(7);
    // 递增值 → 折线从左下走到右上（SVG 的 y 轴向下）。
    const firstY = Number(points[0].split(",")[1]);
    const lastY = Number(points[6].split(",")[1]);
    expect(lastY).toBeLessThan(firstY);

    expect(document.documentElement.scrollWidth)
      .toBeLessThanOrEqual(document.documentElement.clientWidth);
  });

  it("renders an empty svg placeholder for empty and single-value series", () => {
    const empty = render(<MetricSparkline values={[]} />);
    const single = render(<MetricSparkline values={[7]} />);

    for (const { container } of [empty, single]) {
      const svg = svgOf(container);
      expect(svg).toHaveAttribute("aria-hidden", "true");
      expect(svg).toHaveAttribute("viewBox");
      expect(svg).toHaveAttribute("width", "100%");
      expect(svg.querySelectorAll("polyline, path, rect")).toHaveLength(0);
    }
  });
});

describe("MetricBars", () => {
  it("draws one thin bar per value with only the latest bar in the accent colour", () => {
    const { container } = render(<MetricBars values={seven} />);
    const svg = svgOf(container);

    expect(svg).toHaveAttribute("aria-hidden", "true");
    expect(svg).toHaveAttribute("viewBox");
    expect(svg).toHaveAttribute("width", "100%");
    expect(svg.getAttribute("preserveAspectRatio")).not.toBe("none");

    const bars = Array.from(svg.querySelectorAll("rect"));
    expect(bars).toHaveLength(7);
    expect(bars[6]).toHaveAttribute("fill", "var(--accent)");
    for (const bar of bars.slice(0, 6)) {
      const fill = bar.getAttribute("fill") ?? "";
      expect(fill).not.toBe("var(--accent)");
      expect(fill).toMatch(/^var\(--(?:line|line-soft|ink-soft|muted)\)$/);
    }

    // 细柱：单根宽度小于栅格步长，柱间留空。
    const widths = bars.map((bar) => Number(bar.getAttribute("width")));
    const steps = bars.slice(1).map((bar, index) => Number(bar.getAttribute("x")) - Number(bars[index].getAttribute("x")));
    expect(Math.max(...widths)).toBeLessThan(Math.min(...steps));

    // 递增值 → 柱高递增（SVG 的 y 轴向下，所以后一根的 y 更小）。
    const ys = bars.map((bar) => Number(bar.getAttribute("y")));
    expect(ys[6]).toBeLessThan(ys[0]);
  });

  it("renders an empty svg placeholder for empty and single-value series", () => {
    const empty = render(<MetricBars values={[]} />);
    const single = render(<MetricBars values={[7]} />);

    for (const { container } of [empty, single]) {
      const svg = svgOf(container);
      expect(svg).toHaveAttribute("aria-hidden", "true");
      expect(svg).toHaveAttribute("viewBox");
      expect(svg).toHaveAttribute("width", "100%");
      expect(svg.querySelectorAll("rect")).toHaveLength(0);
    }
  });
});
