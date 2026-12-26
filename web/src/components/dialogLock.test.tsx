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

describe("dialog lock focusability and restore", () => {
  it("includes summary and excludes disabled, inert, and visibility-hidden controls", () => {
    vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue({
      length: 1,
    } as DOMRectList);
    createRoot();
    const onClose = vi.fn();
    const view = render(
      <Drawer open title="焦点候选" onClose={onClose}>
        <button type="button">可用操作</button>
        <fieldset disabled>
          <button type="button">禁用字段</button>
        </fieldset>
        <div inert>
          <button type="button">惰性操作</button>
        </div>
        <button type="button" style={{ visibility: "hidden" }}>
          隐藏操作
        </button>
      </Drawer>,
    );
    const panel = screen.getByRole("dialog", { name: "焦点候选" });
    const close = within(panel).getByLabelText("关闭导航");
    close.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(within(panel).getByRole("button", { name: "可用操作" })).toHaveFocus();
    view.unmount();
  });

  it("lets Tab reach a summary element", () => {
    vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue({
      length: 1,
    } as DOMRectList);
    createRoot();
    const view = render(
      <Drawer open title="折叠详情" onClose={vi.fn()}>
        <details>
          <summary>折叠项</summary>
          <p>内容</p>
        </details>
      </Drawer>,
    );
    const panel = screen.getByRole("dialog", { name: "折叠详情" });
    const close = within(panel).getByLabelText("关闭导航");
    close.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(within(panel).getByText("折叠项")).toHaveFocus();
    view.unmount();
  });

  it("pulls focus back when focusin lands outside the top dialog", () => {
    createRoot();
    const outside = document.createElement("button");
    outside.textContent = "外部按钮";
    document.body.append(outside);
    const view = render(
      <Modal open title="焦点守卫" closeLabel="关闭焦点守卫" onClose={vi.fn()}>
        <p>内容</p>
      </Modal>,
    );
    const panel = screen.getByRole("dialog", { name: "焦点守卫" });
    outside.focus();
    expect(panel.contains(document.activeElement)).toBe(true);
    view.unmount();
    outside.remove();
  });

  it("restores the root opener when parent and child dialogs unmount together", () => {
    const root = createRoot();
    const outside = document.createElement("button");
    outside.textContent = "页面触发按钮";
    document.body.append(outside);
    outside.focus();

    function Nested({ open }: { open: boolean }) {
      if (!open) return null;
      return (
        <Modal open title="父对话框" closeLabel="关闭父对话框" onClose={vi.fn()}>
          <button type="button">父操作</button>
          <ConfirmDialog
            open
            title="子确认"
            summary="确认执行"
            onCancel={vi.fn()}
            onConfirm={vi.fn()}
          />
        </Modal>
      );
    }

    const view = render(<Nested open />, { container: root });
    expect(screen.getByRole("dialog", { name: "子确认" })).toBeInTheDocument();
    view.rerender(<Nested open={false} />);
    expect(root).not.toHaveAttribute("inert");
    expect(outside).toHaveFocus();
    outside.remove();
  });

  it("keeps a busy drawer open from Escape and backdrop clicks", () => {
    createRoot();
    const onClose = vi.fn();
    render(
      <Drawer open busy title="保存中" closeLabel="关闭保存中" onClose={onClose}>
        <button type="button">保存中内容</button>
      </Drawer>,
    );
    const panel = screen.getByRole("dialog", { name: "保存中" });
    const close = within(panel).getByLabelText("关闭保存中");
    expect(close).toBeDisabled();
    const backdrop = panel.parentElement?.querySelector(
      '[data-drawer-backdrop="true"]',
    ) as HTMLElement;
    expect(backdrop).toHaveAttribute("data-busy", "true");
    fireEvent.click(backdrop);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });
});
