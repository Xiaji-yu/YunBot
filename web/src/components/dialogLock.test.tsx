import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";
import { Drawer } from "./Drawer";
import { Modal } from "./Modal";

function createRoot(): HTMLElement {
  const root = document.createElement("div");
  root.id = "root";
  document.body.append(root);
  return root;
}

afterEach(() => {
  document.getElementById("root")?.remove();
  document.body.style.overflow = "";
});

describe("dialog portal stack", () => {
  it("keeps a nested confirm dialog topmost without unlocking its parent", () => {
    const root = createRoot();
    const outside = document.createElement("button");
    outside.textContent = "外部按钮";
    document.body.append(outside);
    outside.focus();
    const parentClose = vi.fn();
    const childClose = vi.fn();

    const view = render(
      <Modal open title="父对话框" closeLabel="关闭父对话框" onClose={parentClose}>
        <button type="button">父操作</button>
        <ConfirmDialog
          open
          title="子确认"
          summary="确认执行"
          onCancel={childClose}
          onConfirm={vi.fn()}
        />
      </Modal>,
    );

    const parentPanel = screen
      .getByText("父对话框")
      .closest('[role="dialog"]') as HTMLElement;
    const parentLayer = parentPanel.parentElement as HTMLElement;
    const childPanel = screen.getByRole("dialog", { name: "子确认" });
    const childLayer = childPanel.parentElement as HTMLElement;

    expect(parentLayer).toHaveAttribute("inert");
    expect(parentLayer).toHaveAttribute("aria-hidden", "true");
    expect(childLayer).not.toHaveAttribute("inert");
    expect(childLayer).not.toHaveAttribute("aria-hidden");
    expect(Number(childLayer.style.zIndex)).toBeGreaterThan(Number(parentLayer.style.zIndex));
    expect(root).toHaveAttribute("inert");
    expect(within(childPanel).getByLabelText("取消并关闭")).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(childClose).toHaveBeenCalledTimes(1);
    expect(parentClose).not.toHaveBeenCalled();

    view.rerender(
      <Modal open title="父对话框" closeLabel="关闭父对话框" onClose={parentClose}>
        <button type="button">父操作</button>
      </Modal>,
    );

    expect(parentLayer).not.toHaveAttribute("inert");
    expect(parentLayer).not.toHaveAttribute("aria-hidden");
    expect(root).toHaveAttribute("inert");
    expect(document.body.style.overflow).toBe("hidden");
    expect(parentPanel.querySelector('[aria-label="关闭父对话框"]')).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(parentClose).toHaveBeenCalledTimes(1);

    view.rerender(
      <Modal open={false} title="父对话框" onClose={parentClose}>
        <button type="button">父操作</button>
      </Modal>,
    );
    expect(root).not.toHaveAttribute("inert");
    expect(document.body.style.overflow).toBe("");
    expect(outside).toHaveFocus();
    outside.remove();
  });

  it("disables busy close controls and ignores Escape", () => {
    createRoot();
    const onCancel = vi.fn();
    render(
      <ConfirmDialog
        open
        busy
        title="忙碌确认"
        summary="正在执行"
        onCancel={onCancel}
        onConfirm={vi.fn()}
      />,
    );

    const dialog = screen.getByRole("dialog", { name: "忙碌确认" });
    const close = within(dialog).getByLabelText("取消并关闭");
    expect(close).toBeDisabled();
    expect(dialog).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(close);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("closes a drawer from the backdrop but not from inside the panel", () => {
    createRoot();
    const onClose = vi.fn();
    render(
      <Drawer open title="右侧抽屉" onClose={onClose}>
        <button type="button">抽屉内部操作</button>
      </Drawer>,
    );

    const panel = screen.getByRole("dialog", { name: "右侧抽屉" });
    const inside = within(panel).getByRole("button", { name: "抽屉内部操作" });
    fireEvent.click(inside);
    fireEvent.click(panel);
    expect(onClose).not.toHaveBeenCalled();

    const backdrop = panel.parentElement?.querySelector(
      '[data-drawer-backdrop="true"]',
    ) as HTMLElement | null;
    expect(backdrop).not.toBeNull();
    fireEvent.click(backdrop as HTMLElement);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("makes a lower drawer inert and traps focus in the top drawer", () => {
    vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue({
      length: 1,
    } as DOMRectList);
    createRoot();
    const lowerClose = vi.fn();
    const upperClose = vi.fn();
    render(
      <>
        <Drawer open title="下层导航" onClose={lowerClose}>
          <button type="button">下层操作</button>
        </Drawer>
        <Drawer open title="上层导航" onClose={upperClose}>
          <button type="button">第一个</button>
          <button type="button">最后一个</button>
        </Drawer>
      </>,
    );

    const lowerPanel = screen
      .getByText("下层导航")
      .closest('[role="dialog"]') as HTMLElement;
    const upperPanel = screen.getByRole("dialog", { name: "上层导航" });
    expect(lowerPanel.parentElement).toHaveAttribute("inert");
    expect(lowerPanel.parentElement).toHaveAttribute("aria-hidden", "true");

    const last = within(upperPanel).getByRole("button", { name: "最后一个" });
    last.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(within(upperPanel).getByLabelText("关闭导航")).toHaveFocus();

    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(last).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(upperClose).toHaveBeenCalledTimes(1);
    expect(lowerClose).not.toHaveBeenCalled();
  });
});
