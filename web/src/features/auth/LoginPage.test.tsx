import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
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
import { ToastProvider } from "../../components/Toast";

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

    await user.type(screen.getByLabelText(/访问 token/), "raw-token");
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

    await user.type(screen.getByLabelText(/访问 token/), "raw-token");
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

    await user.type(screen.getByLabelText(/访问 token/), "wrong-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("token 不正确");
    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
    expect(screen.getByLabelText(/访问 token/)).toHaveValue("wrong-token");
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

    await user.type(screen.getByLabelText(/访问 token/), "raw-token");
    await user.click(screen.getByRole("button", { name: "登录控制台" }));

    const progressbar = await screen.findByRole("progressbar", { name: "登录验证进度" });
    expect(screen.getAllByText("正在验证秘钥").length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/访问 token/)).toBeDisabled();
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
