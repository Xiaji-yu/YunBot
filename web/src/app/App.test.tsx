import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { appRoutes } from "./App";
import { AuthProvider } from "../features/auth/AuthProvider";
import { ToastProvider } from "../components/Toast";
import { SESSION_KEY } from "../lib/session";

vi.mock("../features/overview/OverviewPage", () => ({
  OverviewPage: () => <h1>运行总览</h1>,
}));

vi.mock("../features/logs/LogsPage", () => ({
  LogsPage: () => <h1>日志</h1>,
}));

vi.mock("../features/memory/MemoryPage", () => ({
  MemoryPage: () => <h1>记忆</h1>,
}));

vi.mock("../features/settings/SettingsPage", () => ({
  SettingsPage: () => <h1>全部设置</h1>,
}));

const settingsQuery = vi.hoisted(() => vi.fn());

vi.mock("../features/settings/queries", () => ({
  useSettingsQuery: settingsQuery,
}));

beforeEach(() => {
  document.title = "YunBot 控制台 · Beta";
  settingsQuery.mockReset();
  settingsQuery.mockReturnValue({
    data: {
      clusters: [
        { id: "messaging", title: "消息与交互", total: 19, items: [] },
        { id: "vision", title: "图片与视觉", total: 11, items: [] },
        { id: "tts", title: "语音合成", total: 16, items: [] },
        { id: "persona", title: "人格", total: 3, items: [] },
      ],
    },
    isPending: false,
    isError: false,
  });
});

function renderApp(path = "/") {
  sessionStorage.setItem(SESSION_KEY, "session-value");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
  return { router };
}

describe("beta navigation", () => {
  it("redirects unauthenticated visitors to login", () => {
    renderAppWithoutSession();
    expect(screen.getByRole("heading", { name: "登录 YunBot 控制台" })).toBeInTheDocument();
  });

  it("restores a deep link and exposes the approved information architecture", () => {
    renderApp("/data/memory");
    expect(screen.getByRole("heading", { name: "记忆" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "工作台" })).toHaveAttribute(
      "href",
      "/overview",
    );
    expect(screen.getByRole("link", { name: "模型与检索" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "全部设置" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("renders the placeholder for unknown paths inside the shell", () => {
    renderApp("/unknown/path");
    expect(screen.getByText("当前路径没有对应的 beta 页面")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "主导航" })).toBeInTheDocument();
  });

  it("updates the document title and moves focus on route changes", () => {
    renderApp("/overview");
    expect(document.title).toBe("工作台 · YunBot 控制台");
    expect(document.getElementById("main-content")).not.toHaveFocus();

    fireEvent.click(screen.getByRole("link", { name: "日志" }));
    expect(document.title).toBe("日志 · YunBot 控制台");
    expect(screen.getByRole("heading", { name: "日志" })).toBeInTheDocument();
    expect(document.getElementById("main-content")).toHaveFocus();
  });

  it("promotes setting groups to top-level collapsible menus", () => {
    renderApp("/overview");
    const category = screen.getByRole("button", { name: "对话与内容" });
    expect(category).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("link", { name: "模型与检索" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "语音" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "消息与交互" })).not.toBeInTheDocument();

    fireEvent.click(category);
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByRole("link", { name: "消息与交互" })).toHaveAttribute(
      "href",
      "/settings?cluster=messaging",
    );
    expect(screen.getByRole("link", { name: "图片与视觉" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "语音合成" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "语音" })).toHaveLength(1);
    expect(screen.getAllByRole("link", { name: "人格" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "对话与内容" }));
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.queryByRole("link", { name: "消息与交互" })).not.toBeInTheDocument();
  });

  it("keeps an expanded settings group open when the search query changes", async () => {
    const { router } = renderApp("/settings?q=first");
    fireEvent.click(screen.getByRole("button", { name: "对话与内容" }));
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );

    await act(async () => {
      await router.navigate("/settings?q=second");
    });
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("auto-expands the active setting group for direct cluster links", () => {
    renderApp("/settings?cluster=messaging");
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByRole("link", { name: "消息与交互" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("keeps setting groups collapsed on standalone setting pages", () => {
    renderApp("/settings/models");
    expect(screen.queryByRole("link", { name: "全部设置" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "对话与内容" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.queryByRole("link", { name: "消息与交互" })).not.toBeInTheDocument();
  });

  it("loads setting clusters only after a group is expanded", () => {
    renderApp("/overview");
    expect(settingsQuery).toHaveBeenCalledWith(undefined, false);

    fireEvent.click(screen.getByRole("button", { name: "对话与内容" }));
    expect(settingsQuery).toHaveBeenLastCalledWith(undefined, true);
  });

  it("opens the mobile navigation drawer without navigating", () => {
    renderApp();
    fireEvent.click(screen.getByLabelText("打开导航"));
    const dialog = screen.getByRole("dialog", { name: "导航" });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "返回旧版" })).toHaveAttribute(
      "href",
      "/agent-web/",
    );
  });

  it("exposes the beta badge as a focusable tooltip trigger", () => {
    renderApp("/overview");
    const badge = screen.getByRole("button", { name: "新版 beta" });
    fireEvent.focus(badge);
    expect(badge).toHaveAttribute("aria-describedby");
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "新版 beta 与旧版并行，不自动替换旧入口。",
    );
  });
});

function renderAppWithoutSession() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: ["/"] });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}
