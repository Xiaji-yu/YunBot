import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { computeTooltipPosition, Tooltip } from "./Tooltip";

function rect(left: number, top: number, width: number, height: number) {
  return {
    left,
    top,
    right: left + width,
    bottom: top + height,
    width,
    height,
  };
}

describe("Tooltip", () => {
  it("binds aria-describedby and focus handlers to the real trigger element", () => {
    render(
      <Tooltip label="帮助说明">
        <button type="button">?</button>
      </Tooltip>,
    );
    const trigger = screen.getByRole("button", { name: "?" });
    const wrapper = trigger.parentElement as HTMLElement;
    expect(wrapper).not.toHaveAttribute("aria-describedby");

    fireEvent.focus(trigger);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("帮助说明");
    expect(trigger).toHaveAttribute("aria-describedby", tooltip.id);
    expect(wrapper).not.toHaveAttribute("aria-describedby");
    expect(tooltip.parentElement).toBe(document.body);

    fireEvent.keyDown(trigger, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(trigger).not.toHaveAttribute("aria-describedby");

    fireEvent.blur(trigger);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("flips placement and clamps the tooltip inside the viewport", () => {
    const viewport = { width: 320, height: 240 };
    const flipped = computeTooltipPosition(
      rect(140, 4, 40, 24),
      { width: 200, height: 40 },
      "top",
      viewport,
    );
    expect(flipped.resolved).toBe("bottom");
    expect(flipped.top).toBeGreaterThanOrEqual(8);

    const clampedLeft = computeTooltipPosition(
      rect(4, 100, 20, 24),
      { width: 200, height: 40 },
      "top",
      viewport,
    );
    expect(clampedLeft.left).toBe(8);

    const clampedRight = computeTooltipPosition(
      rect(300, 100, 16, 24),
      { width: 200, height: 40 },
      "bottom",
      viewport,
    );
    expect(clampedRight.left).toBe(viewport.width - 8 - 200);
    expect(clampedRight.top).toBeLessThanOrEqual(viewport.height - 8 - 40);
  });
});
