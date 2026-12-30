import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  Outlet,
  RouterProvider,
  useLocation,
  type RouteObject,
} from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { appRoutes } from "../../app/App";
import { api, ApiError } from "../../lib/api/client";
import { AuthProvider } from "./AuthProvider";
import { SESSION_KEY } from "../../lib/session";
import { setTheme } from "../../lib/theme";
import { ToastProvider } from "../../components/Toast";
import loginCss from "./LoginPage.module.css?raw";

vi.mock("../../features/overview/OverviewPage", () => ({
  OverviewPage: () => <h1>工作台</h1>,
}));

vi.mock("../../features/memory/MemoryPage", () => ({
  MemoryPage: () => <h1>记忆</h1>,
}));

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}

const testRoutes: RouteObject[] = [
  {
    element: (
      <>
        <Outlet />
        <LocationProbe />
      </>
    ),
    children: appRoutes,
  },
];

function renderLogin(
  initialEntry:
    | string
    | { pathname: string; search?: string; state?: unknown } = "/login",
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(testRoutes, {
    initialEntries: [initialEntry],
  });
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

describe("beta login", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("switches between blueprint and the archived classic login theme", async () => {
    const user = userEvent.setup();
    renderLogin();
    expect(document.documentElement.dataset.theme).toBe("blueprint");

    const group = screen.getByRole("group", { name: "界面主题" });
    await user.click(within(group).getByRole("button", { name: "经典墨绿" }));

    expect(document.documentElement.dataset.theme).toBe("classic");
    const intro = screen.getByRole("region", { name: "把机器人管理，收进一块墨绿面板。" });
    expect(
      within(intro).getByText(
        "新版控制台用侧边索引、清晰分区与稳定的数据交互，把运行状态、模型配置和自动化任务集中到同一面板。旧版继续并行，不改变现有入口。",
      ),
    ).toBeInTheDocument();
    expect(within(intro).getByText("P1 / 经典墨绿")).toBeInTheDocument();
    expect(screen.queryByText("把机器人管理，画进一张工程图纸。")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "登录控制台" })).toBeInTheDocument();
    expect(within(group).getByRole("button", { name: "经典墨绿" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("keeps the blueprint intro and form as visible accessible landmarks", () => {
    renderLogin();
    expect(document.documentElement.dataset.theme).toBe("blueprint");

    const intro = screen.getByRole("region", { name: "把机器人管理，画进一张工程图纸。" });
    expect(
      within(intro).getByRole("heading", {
        level: 1,
        name: "把机器人管理，画进一张工程图纸。",
      }),
    ).toBeInTheDocument();
    expect(within(intro).getByText("新版 beta")).toBeInTheDocument();
    expect(
      within(intro).getByText(
        "新版控制台用侧边索引、工程网格与稳定的数据交互，把运行状态、模型配置和自动化任务收进同一张图纸。旧版继续并行，不改变现有入口。",
      ),
    ).toBeInTheDocument();
    expect(within(intro).getByText("/agent-beta")).toBeInTheDocument();
    expect(intro.querySelector('svg[aria-hidden="true"]')).not.toBeNull();

    const formPanel = screen.getByRole("region", { name: "登录 YunBot 控制台" });
    expect(within(formPanel).getByLabelText(/访问密码/)).toBeInTheDocument();
    expect(within(formPanel).getByLabelText(/2FA 验证码/)).toBeInTheDocument();
    expect(
      within(formPanel).getByRole("button", { name: "登录控制台" }),
    ).toBeInTheDocument();
  });

  it("keeps the shared two-column initial-beta geometry with staggered reduced-motion-safe entrance", () => {
    expect(loginCss).toMatch(
      /grid-template-columns:\s*minmax\(0,\s*1\.05fr\)\s+minmax\(420px,\s*0\.95fr\)/,
    );
    expect(loginCss).toMatch(
      /@keyframes rise-in\s*\{[\s\S]*?translateY\(14px\)[\s\S]*?opacity:\s*0/,
    );
    const timings = Array.from(
      loginCss.matchAll(/animation:\s*rise-in\s+([\d.]+)s\s+([\d.]+)s/g),
      (match) => Number(match[1]) + Number(match[2]),
    );
    expect(timings.length).toBeGreaterThan(4);
    expect(Math.max(...timings)).toBeLessThanOrEqual(0.8);
    expect(loginCss).toMatch(
      /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?animation:\s*none\s*!important/,
    );
    const classicSkin = loginCss.match(/\/\* ===== 经典墨绿皮肤[\s\S]*/)?.[0];
    expect(classicSkin).toBeDefined();
    expect(classicSkin).toContain("#103e36");
    expect(classicSkin).toMatch(/border-radius:\s*var\(--radius/);
    expect(classicSkin).not.toMatch(
      /(?<!max-)(?:grid-template-columns|padding:|margin:|min-height:|min-width:|width:|height:|font-size:|line-height:|gap:)/,
    );
  });

  it("describes the root entry and keeps the legacy link relative", () => {
    renderLogin();

    expect(screen.getByText("/agent-beta")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /返回旧版/ })).toHaveAttribute(
      "href",
      "/agent-web/",
    );
    expect(document.title).toBe("登录 · YunBot 控制台");
  });

  it("exchanges the token for a session and opens the workbench", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ session: "session-value", expires_in: 7200 }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/访问密码/), "raw-token");
    await user.type(screen.getByLabelText(/2FA 验证码/), "123456");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    await waitFor(
      () => expect(screen.getByTestId("location")).toHaveTextContent("/overview"),
      { timeout: 3500 },
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "/agent-web/api/login",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ totp_code: "123456" }),
      }),
    );
    expect(sessionStorage.getItem(SESSION_KEY)).toBe("session-value");
    const storedValues = Array.from({ length: sessionStorage.length }, (_, index) =>
      sessionStorage.getItem(sessionStorage.key(index) ?? ""),
    );
    expect(storedValues).not.toContain("raw-token");
  });

  it("restores a protected deep link including its query after login", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ session: "session-value", expires_in: 7200 }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    const { router } = renderLogin("/data/memory?kind=fact");

    expect(screen.getByRole("heading", { name: "登录 YunBot 控制台" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");

    await user.type(screen.getByLabelText(/访问密码/), "raw-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    await waitFor(
      () =>
        expect(screen.getByTestId("location")).toHaveTextContent(
          "/data/memory?kind=fact",
        ),
      { timeout: 3500 },
    );
    expect(router.state.location.pathname).toBe("/data/memory");
    expect(router.state.location.search).toBe("?kind=fact");
    expect(screen.getByRole("heading", { name: "记忆" })).toBeInTheDocument();
  });

  it.each([
    ["//evil.example/path"],
    ["https://evil.example/path"],
    ["/login?next=again"],
    ["/\\evil.example/path"],
  ])("rejects an external or login return path: %s", (from) => {
    sessionStorage.setItem(SESSION_KEY, "session-value");
    const { router } = renderLogin({ pathname: "/login", state: { from } });
    expect(router.state.location.pathname).toBe("/overview");
  });

  it("keeps raw credentials out of storage and explains invalid tokens", async () => {
    vi.spyOn(api, "login").mockRejectedValue(new ApiError(401, "invalid token"));
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/访问密码/), "wrong-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("访问密码不正确");
    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
    expect(screen.getByLabelText(/访问密码/)).toHaveValue("wrong-token");
  });

  it("routes first login with must_change_password to forced password change", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          session: "initial-session",
          expires_in: 7200,
          must_change_password: true,
        }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/访问密码/), "initial-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    await waitFor(
      () =>
        expect(screen.getByTestId("location")).toHaveTextContent("/change-password"),
      { timeout: 3500 },
    );
    expect(
      await screen.findByRole("heading", { name: "首次登录需修改密码" }),
    ).toBeInTheDocument();
    expect(sessionStorage.getItem(SESSION_KEY)).toBe("initial-session");
  });

  it("shows the classic stage label in the verification overlay", async () => {
    setTheme("classic");
    let resolveLogin!: (value: unknown) => void;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockReturnValue(
        new Promise((resolve) => {
          resolveLogin = resolve;
        }),
      ),
    );
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/访问密码/), "raw-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    const overlay = await screen.findByRole("status", { name: "登录验证" });
    expect(within(overlay).getByText("P1 / 经典墨绿")).toBeInTheDocument();
    expect(overlay.closest("section")).toHaveAttribute("aria-labelledby", "login-title");
    const form = overlay.closest("section")!.querySelector("form")!;
    expect(
      form.compareDocumentPosition(overlay) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    resolveLogin({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ session: "session-value", expires_in: 7200 }),
    });
    await waitFor(
      () => expect(screen.getByTestId("location")).toHaveTextContent("/overview"),
      { timeout: 3500 },
    );
  });

  it("shows the DOS-style verification overlay with progress while login is in flight", async () => {
    let resolveLogin!: (value: unknown) => void;
    const fetchMock = vi.fn().mockReturnValue(
      new Promise((resolve) => {
        resolveLogin = resolve;
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/访问密码/), "raw-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    const progressbar = await screen.findByRole("progressbar", { name: "登录验证进度" });
    expect(screen.getAllByText("正在验证秘钥").length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/访问密码/)).toBeDisabled();
    await waitFor(() => {
      expect(Number(progressbar.getAttribute("aria-valuenow"))).toBeGreaterThan(0);
    });

    resolveLogin({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ session: "session-value", expires_in: 7200 }),
    });
    await waitFor(
      () => expect(screen.getByTestId("location")).toHaveTextContent("/overview"),
      { timeout: 3500 },
    );
  });
});
