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
import { ToastProvider } from "../../components/Toast";
import { MUST_CHANGE_KEY, SESSION_KEY } from "../../lib/session";
import { AuthProvider } from "./AuthProvider";

vi.mock("../overview/OverviewPage", () => ({
  OverviewPage: () => <h1>工作台</h1>,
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

function renderChangePassword(initialEntry: {
  pathname: string;
  search?: string;
  state?: unknown;
}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(testRoutes, { initialEntries: [initialEntry] });
  const result = render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
  return { router, container: result.container };
}

function successResponse() {
  return {
    ok: true,
    status: 200,
    text: async () =>
      JSON.stringify({
        ok: true,
        session: "new-session",
        expires_in: 7200,
        must_change_password: false,
      }),
  };
}

describe("change password page", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("staggers card content with the shared reveal utility and keeps the form operable", async () => {
    sessionStorage.setItem(SESSION_KEY, "active-session");
    const user = userEvent.setup();
    const { container } = renderChangePassword({ pathname: "/change-password" });
    expect(screen.getByRole("heading", { name: "修改访问密码" })).toBeVisible();

    const card = container.querySelector("section");
    expect(card).not.toBeNull();
    const items = Array.from(
      card!.querySelectorAll<HTMLElement>(".page-reveal-item"),
    );
    expect(items.length).toBeGreaterThanOrEqual(3);
    const indices = items.map((item) =>
      Number(item.style.getPropertyValue("--page-reveal-index")),
    );
    expect(indices).toEqual(indices.map((_, index) => index));

    // 交互控件不单独加动画，由表单区块整体进入，避免高密度延迟与点击抖动。
    const currentInput = screen.getByLabelText("当前密码");
    expect(currentInput).not.toHaveClass("page-reveal-item");
    expect(currentInput.closest("form")).toHaveClass("page-reveal-item");
    await user.type(currentInput, "old-password-123");
    expect(currentInput).toHaveValue("old-password-123");
  });

  it("shows card content normally without reveal marks under reduced motion", () => {
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches: true }));
    sessionStorage.setItem(SESSION_KEY, "active-session");
    const { container } = renderChangePassword({ pathname: "/change-password" });
    expect(screen.getByRole("heading", { name: "修改访问密码" })).toBeVisible();
    expect(container.querySelector(".page-reveal-item")).toBeNull();
    expect(screen.getByLabelText("当前密码")).toBeEnabled();
  });

  it("forces first-login password setup before opening the console", async () => {
    sessionStorage.setItem(SESSION_KEY, "initial-session");
    sessionStorage.setItem(MUST_CHANGE_KEY, "1");
    const fetchMock = vi.fn().mockResolvedValue(successResponse());
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    const { router } = renderChangePassword({ pathname: "/overview" });

    expect(
      await screen.findByRole("heading", { name: "首次登录需修改密码" }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/change-password");

    await user.type(screen.getByLabelText("当前密码"), "initial-password");
    await user.type(screen.getByLabelText("新密码"), "NewPassword-12345");
    await user.type(screen.getByLabelText("确认新密码"), "NewPassword-12345");
    await user.click(
      screen.getByRole("button", { name: "保存新密码并进入控制台" }),
    );

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/overview"),
    );
    expect(await screen.findByRole("heading", { name: "工作台" })).toBeInTheDocument();
    expect(sessionStorage.getItem(SESSION_KEY)).toBe("new-session");
    expect(sessionStorage.getItem(MUST_CHANGE_KEY)).toBeNull();
    expect(fetchMock).toHaveBeenCalledWith(
      "/agent-web/api/account/password",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          current_password: "initial-password",
          new_password: "NewPassword-12345",
        }),
      }),
    );
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Headers).get("Authorization")).toBe(
      "Bearer initial-session",
    );
    expect(router.state.location.pathname).toBe("/overview");
  });

  it("offers voluntary password change from the console", async () => {
    sessionStorage.setItem(SESSION_KEY, "active-session");
    const fetchMock = vi.fn().mockResolvedValue(successResponse());
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderChangePassword({
      pathname: "/change-password",
      state: { from: "/data/backup" },
    });

    expect(
      screen.getByRole("heading", { name: "修改访问密码" }),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText("当前密码"), "old-password-123");
    await user.type(screen.getByLabelText("新密码"), "NewPassword-12345");
    await user.type(screen.getByLabelText("确认新密码"), "NewPassword-12345");
    await user.click(screen.getByRole("button", { name: "保存新密码" }));

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/data/backup"),
    );
  });

  it("validates confirmation and surfaces server errors without losing the session", async () => {
    sessionStorage.setItem(SESSION_KEY, "active-session");
    sessionStorage.setItem(MUST_CHANGE_KEY, "1");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 400,
      text: async () =>
        JSON.stringify({ detail: "current_password_invalid" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderChangePassword({ pathname: "/change-password" });

    await user.type(screen.getByLabelText("当前密码"), "wrong-password");
    await user.type(screen.getByLabelText("新密码"), "NewPassword-12345");
    await user.type(screen.getByLabelText("确认新密码"), "DifferentPass-123");
    await user.click(
      screen.getByRole("button", { name: "保存新密码并进入控制台" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "两次输入的新密码不一致",
    );
    expect(fetchMock).not.toHaveBeenCalled();

    await user.clear(screen.getByLabelText("确认新密码"));
    await user.type(screen.getByLabelText("确认新密码"), "NewPassword-12345");
    await user.click(
      screen.getByRole("button", { name: "保存新密码并进入控制台" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("当前密码不正确");
    expect(sessionStorage.getItem(SESSION_KEY)).toBe("active-session");
    expect(sessionStorage.getItem(MUST_CHANGE_KEY)).toBe("1");
  });

  it("rejects non-ASCII or whitespace new passwords before calling the API", async () => {
    sessionStorage.setItem(SESSION_KEY, "active-session");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderChangePassword({ pathname: "/change-password" });

    await user.type(screen.getByLabelText("当前密码"), "old-password-123");
    await user.type(screen.getByLabelText("新密码"), "Valid Password 123");
    await user.type(screen.getByLabelText("确认新密码"), "Valid Password 123");
    await user.click(screen.getByRole("button", { name: "保存新密码" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "只能包含 ASCII 可见字符",
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
