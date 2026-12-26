import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider, useToast } from "./Toast";

function Harness() {
  const { toast } = useToast();
  return (
    <>
      <button type="button" onClick={() => toast("保存成功", "success")}>
        成功
      </button>
      <button type="button" onClick={() => toast("保存失败", "error")}>
        失败
      </button>
      <button type="button" onClick={() => toast("普通提示", "info")}>
        提示
      </button>
    </>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("ToastProvider", () => {
  it("portals the live region outside #root so dialogs keep it perceivable", () => {
    const root = document.createElement("div");
    root.id = "root";
    document.body.append(root);
    render(
      <ToastProvider>
        <Harness />
      </ToastProvider>,
      { container: root },
    );

    fireEvent.click(screen.getByRole("button", { name: "失败" }));
    const live = document.querySelector("[data-toast-viewport='true']");
    expect(live).not.toBeNull();
    expect(live?.parentElement).toBe(document.body);
    expect(root.contains(live)).toBe(false);
    expect(live).toHaveAttribute("aria-live", "polite");
    expect(screen.getByRole("alert")).toHaveTextContent("保存失败");
    expect(live?.closest("#root")).toBeNull();

    root.setAttribute("inert", "");
    fireEvent.click(screen.getByLabelText("关闭提示"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    root.remove();
  });

  it("evicts the oldest toast, clears its timer, and uses a ~2s default duration", () => {
    vi.useFakeTimers();
    const clearSpy = vi.spyOn(window, "clearTimeout");
    render(
      <ToastProvider>
        <Harness />
      </ToastProvider>,
    );
    const errorButton = screen.getByRole("button", { name: "失败" });
    const infoButton = screen.getByRole("button", { name: "提示" });
    const successButton = screen.getByRole("button", { name: "成功" });

    fireEvent.click(errorButton);
    fireEvent.click(infoButton);
    fireEvent.click(successButton);
    expect(screen.getByRole("alert")).toHaveTextContent("保存失败");

    fireEvent.click(infoButton);
    expect(screen.queryByText("保存失败")).not.toBeInTheDocument();
    expect(clearSpy).toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1_999);
    });
    expect(screen.getByText("保存成功")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(screen.queryByText("保存成功")).not.toBeInTheDocument();
    expect(screen.queryByText("普通提示")).not.toBeInTheDocument();
    expect(screen.queryByText("保存失败")).not.toBeInTheDocument();
  });
});
