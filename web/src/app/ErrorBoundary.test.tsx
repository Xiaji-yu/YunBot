import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ErrorBoundary } from "./ErrorBoundary";

function Broken(): never {
  throw new Error("boom");
}

afterEach(() => vi.restoreAllMocks());

describe("ErrorBoundary", () => {
  it("does not claim writes were untouched and renders styled actions", () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(
      <ErrorBoundary>
        <Broken />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("heading", { name: "页面暂时无法显示" })).toBeInTheDocument();
    expect(screen.getByText(/核对刚才的写操作是否已在服务端生效/)).toBeInTheDocument();
    expect(screen.queryByText("你的配置与数据没有被修改")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新加载" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "返回旧版" })).toHaveAttribute(
      "href",
      "/agent-web/",
    );
    expect(consoleError).toHaveBeenCalled();
  });
});
