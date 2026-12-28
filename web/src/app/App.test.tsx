import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { StrictMode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { appRoutes } from "./App";
import { AuthProvider } from "../features/auth/AuthProvider";
import { ToastProvider } from "../components/Toast";
import { SESSION_KEY } from "../lib/session";

vi.mock("../features/overview/OverviewPage", () => ({
  OverviewPage: () => (
    <div>
      <header>
        <h1>运行总览</h1>
      </header>
      <section>
        <p>总览面板</p>
      </section>
    </div>
  ),
}));

vi.mock("../features/logs/LogsPage", () => ({
  LogsPage: () => (
    <div>
      <header>
        <h1>日志</h1>
      </header>
      <section>
        <p>日志面板</p>
      </section>
    </div>
  ),
}));

vi.mock("../features/memory/MemoryPage", () => ({
  MemoryPage: () => <h1>记忆</h1>,
}));

vi.mock("../features/settings/SettingsPage", () => ({
  SettingsPage: () => (
    <div>
      <header>
        <h1>全部设置</h1>
      </header>
      <section>
        <p>设置面板</p>
      </section>
    </div>
  ),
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

function renderApp(path = "/", options: { strict?: boolean } = {}) {
  sessionStorage.setItem(SESSION_KEY, "session-value");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: [path] });
  const tree = (
    <QueryClientProvider client={client}>
      <ToastProvider>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  );
  const result = render(
    options.strict ? <StrictMode>{tree}</StrictMode> : tree,
  );
  return { router, container: result.container };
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

  it("staggers route content blocks and only re-triggers on pathname changes", async () => {
    const { router, container } = renderApp("/overview");
    const main = container.querySelector("#main-content");
    expect(main).not.toBeNull();
    const initialItems = Array.from(
      main!.querySelectorAll<HTMLElement>(".page-reveal-item"),
    );
    expect(initialItems.map((item) => item.tagName)).toEqual(["HEADER", "SECTION"]);
    expect(
      initialItems.map((item) =>
        item.style.getPropertyValue("--page-reveal-index"),
      ),
    ).toEqual(["0", "1"]);
    expect(screen.getByRole("heading", { name: "运行总览" })).toBeVisible();

    // 仅查询参数变化不改变 pathname，不应重新触发进入动画。
    const overviewSection = initialItems[1];
    overviewSection.classList.remove("page-reveal-item");
    await act(async () => {
      await router.navigate("/overview?refresh=1");
    });
    expect(overviewSection).not.toHaveClass("page-reveal-item");

    // 切换 pathname 后旧内容卸载，新页面重新按 DOM 顺序分配延迟。
    await act(async () => {
      await router.navigate("/system/logs");
    });
    expect(screen.getByRole("heading", { name: "日志" })).toBeVisible();
    const nextItems = Array.from(
      container.querySelectorAll<HTMLElement>("#main-content .page-reveal-item"),
    );
    expect(nextItems.map((item) => item.tagName)).toEqual(["HEADER", "SECTION"]);
    expect(
      nextItems.map((item) =>
        item.style.getPropertyValue("--page-reveal-index"),
      ),
    ).toEqual(["0", "1"]);
    expect(overviewSection).not.toBeInTheDocument();
  });

  it("replays page reveal when switching settings clusters but not for search-only changes", async () => {
    const { router, container } = renderApp("/settings?cluster=messaging");
    const initialItems = Array.from(
      container.querySelectorAll<HTMLElement>("#main-content .page-reveal-item"),
    );
    expect(initialItems.map((item) => item.tagName)).toEqual(["HEADER", "SECTION"]);
    initialItems.forEach((item) => item.classList.remove("page-reveal-item"));

    await act(async () => {
      await router.navigate("/settings?cluster=vision");
    });
    const clusterItems = Array.from(
      container.querySelectorAll<HTMLElement>("#main-content .page-reveal-item"),
    );
    expect(clusterItems.map((item) => item.tagName)).toEqual(["HEADER", "SECTION"]);
    expect(
      clusterItems.map((item) => item.style.getPropertyValue("--page-reveal-delay")),
    ).toEqual(["0ms", "35ms"]);
    clusterItems.forEach((item) => item.classList.remove("page-reveal-item"));

    await act(async () => {
      await router.navigate("/settings?cluster=vision&q=token");
    });
    expect(
      container.querySelectorAll<HTMLElement>("#main-content .page-reveal-item"),
    ).toHaveLength(0);
  });

  it("keeps staggered reveal state after StrictMode effect double-invoke", () => {
    const { container } = renderApp("/system/logs", { strict: true });
    const items = Array.from(
      container.querySelectorAll<HTMLElement>("#main-content .page-reveal-item"),
    );
    expect(items.map((item) => item.tagName)).toEqual(["HEADER", "SECTION"]);
    expect(
      items.map((item) => item.style.getPropertyValue("--page-reveal-delay")),
    ).toEqual(["0ms", "50ms"]);
    expect(screen.getByRole("heading", { name: "日志" })).toBeVisible();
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

  it("shows advanced as a top-level config menu after persona without system group", () => {
    renderApp("/overview");
    const persona = screen.getByRole("link", { name: "人格" });
    const advanced = screen.getByRole("link", { name: "高级" });
    expect(advanced).toHaveAttribute("href", "/settings/advanced");
    expect(advanced).toHaveTextContent("06");
    expect(
      persona.compareDocumentPosition(advanced) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "系统与高级" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "定时任务" })).toHaveTextContent("07");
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

  it("lets the mobile drawer switch to the archived classic theme", () => {
    renderApp("/overview");
    fireEvent.click(screen.getByLabelText("打开导航"));
    const dialog = screen.getByRole("dialog", { name: "导航" });
    const group = within(dialog).getByRole("group", { name: "界面主题" });

    fireEvent.click(within(group).getByRole("button", { name: "经典墨绿" }));

    expect(document.documentElement.dataset.theme).toBe("classic");
    expect(within(group).getByRole("button", { name: "经典墨绿" })).toHaveAttribute(
      "aria-pressed",
      "true",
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
