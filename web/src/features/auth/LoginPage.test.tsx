import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../../app/App";
import { api, ApiError } from "../../lib/api/client";
import { AuthProvider } from "./AuthProvider";
import { SESSION_KEY } from "../../lib/session";
import { ToastProvider } from "../../components/Toast";

vi.mock("../../features/overview/OverviewPage", () => ({
  OverviewPage: () => <h1>工作台</h1>,
}));

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}</output>;
}

function renderLogin() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <MemoryRouter basename="/" initialEntries={["/login"]}>
          <AuthProvider>
            <AppRoutes />
            <LocationProbe />
          </AuthProvider>
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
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

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/overview"));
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
});
