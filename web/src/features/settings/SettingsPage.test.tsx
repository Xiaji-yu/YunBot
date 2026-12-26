import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { createSettingsFixture, settingsFixture } from "../../test/fixtures";
import { SettingsPage } from "./SettingsPage";

const mocks = vi.hoisted(() => ({
  settings: vi.fn(),
  preview: vi.fn(),
  write: vi.fn(),
}));

vi.mock("./queries", () => ({
  useSettingsQuery: mocks.settings,
  usePreviewSetting: mocks.preview,
  useWriteSetting: mocks.write,
}));

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function page(initial = "/settings") {
  return (
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={[initial]}>
        <SettingsPage />
        <LocationProbe />
      </MemoryRouter>
    </ToastProvider>
  );
}

function renderPage(initial = "/settings") {
  return render(page(initial));
}

describe("settings page", () => {
  let writeMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    writeMock = vi.fn();
    mocks.settings.mockReturnValue({
      data: settingsFixture,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    mocks.preview.mockReturnValue({ mutateAsync: vi.fn(), isPending: false });
    mocks.write.mockReturnValue({ mutateAsync: writeMock, isPending: false });
  });

  afterEach(() => vi.useRealTimers());

  it("renders the write summary and cross-cluster search", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(screen.getByRole("heading", { name: "设置详情" })).toBeInTheDocument();
    expect(screen.getByLabelText("设置摘要")).toHaveTextContent("配置项5");
    const search = screen.getByRole("searchbox", { name: "搜索配置" });
    await user.type(search, "history");

    expect(search).toHaveValue("history");
    expect(screen.getByTestId("location")).toHaveTextContent("q=history");
    expect(screen.getByText(/1 项匹配/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /历史 Token 预算/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /最大迭代次数/ })).not.toBeInTheDocument();

    await user.clear(search);
    await user.type(search, "8");
    expect(screen.getByRole("button", { name: /最大迭代次数/ })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("q=8");
  });

  it("keeps search focus and value after ten seconds", async () => {
    vi.useFakeTimers();
    renderPage();
    const search = screen.getByRole("searchbox", { name: "搜索配置" });

    search.focus();
    fireEvent.change(search, { target: { value: "history" } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });

    expect(search).toHaveFocus();
    expect(search).toHaveValue("history");
  });

  it("writes a setting through the two-step confirmation contract", async () => {
    writeMock
      .mockResolvedValueOnce({
        need_confirm: true,
        confirm_token: "confirm-token",
        confirm_nonce: "confirm-nonce",
        expires_in: 300,
        key: "AGENT_MAX_ITERATIONS",
        scope: "env",
        effective: "live",
        secret: false,
        clear: false,
        warning: "",
        old: "8",
        new: "12",
      })
      .mockResolvedValueOnce({
        ok: true,
        key: "AGENT_MAX_ITERATIONS",
        scope: "env",
        old: "8",
        new: "12",
        effective: "live",
        backup: "before.env",
        rev: "rev-agent-2",
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    const editor = screen.getByRole("dialog", { name: "最大迭代次数" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "12");
    await user.click(within(editor).getByRole("button", { name: "保存修改" }));

    expect(writeMock).toHaveBeenNthCalledWith(1, {
      key: "AGENT_MAX_ITERATIONS",
      value: "12",
      clear: false,
      base_rev: "rev-agent-1",
    });
    const confirmation = await screen.findByRole("dialog", { name: "确认写入配置" });
    await user.click(within(confirmation).getByRole("button", { name: "确认写入" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "最大迭代次数" })).not.toBeInTheDocument();
    });
    expect(writeMock).toHaveBeenNthCalledWith(2, {
      key: "AGENT_MAX_ITERATIONS",
      value: "12",
      clear: false,
      base_rev: "rev-agent-1",
      confirm_token: "confirm-token",
      confirm_nonce: "confirm-nonce",
    });
  });

  it("degrades gracefully when the clusters section is unavailable", () => {
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({ clusters: null, errors: ["clusters: unavailable"] }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    expect(screen.getByText("clusters: unavailable")).toBeInTheDocument();
    expect(screen.getByLabelText("设置摘要")).toHaveTextContent("配置项0");
    expect(screen.getByText("没有匹配的配置")).toBeInTheDocument();
  });

  it("disables the editor when the global write surface is closed", async () => {
    const user = userEvent.setup();
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({ write_enabled: false }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    await user.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    const editor = screen.getByRole("dialog", { name: "最大迭代次数" });
    expect(within(editor).getByText("当前部署未开启配置写面，只能查看。")).toBeInTheDocument();
    expect(within(editor).getByLabelText("新值")).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "预览变更" })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "保存修改" })).toBeDisabled();
  });

  it("blocks confirming an old draft after polling exposes a new revision", async () => {
    writeMock.mockResolvedValueOnce({
      need_confirm: true,
      confirm_token: "settings-stale-token",
      confirm_nonce: "settings-stale-nonce",
      expires_in: 300,
      key: "AGENT_MAX_ITERATIONS",
      scope: "env",
      effective: "live",
      secret: false,
      clear: false,
      warning: "",
      old: "8",
      new: "12",
    });
    const user = userEvent.setup();
    const view = renderPage();

    await user.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    const editor = screen.getByRole("dialog", { name: "最大迭代次数" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "12");
    await user.click(within(editor).getByRole("button", { name: "保存修改" }));
    const confirmation = await screen.findByRole("dialog", { name: "确认写入配置" });

    const updated = createSettingsFixture({
      clusters: settingsFixture.clusters?.map((entry) => ({
        ...entry,
        items: entry.items.map((item) => item.key === "AGENT_MAX_ITERATIONS"
          ? { ...item, value: "12", rev: "rev-agent-2" }
          : item),
      })) ?? null,
    });
    mocks.settings.mockReturnValue({
      data: updated,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    view.rerender(page());

    expect(within(editor).getByLabelText("新值")).toHaveValue("12");
    const beforeUnload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnload);
    expect(beforeUnload.defaultPrevented).toBe(true);
    expect(within(confirmation).getByText(/配置数据已变化/)).toBeInTheDocument();
    expect(within(confirmation).getByText(/请取消并刷新后重新编辑/)).toBeInTheDocument();
    await user.click(within(confirmation).getByRole("button", { name: "确认写入" }));

    expect(writeMock).toHaveBeenCalledTimes(1);
    expect(within(confirmation).getByText("配置数据已变化，请取消并刷新后重新编辑。")).toBeInTheDocument();
  });

  it("keeps secret blanks inert, previews edits, and clears explicitly", async () => {
    const previewMock = vi.fn().mockResolvedValue({
      key: "LLM_API_KEY",
      scope: "env",
      description: "旧版凭据",
      kind: "str",
      current_file: null,
      current_runtime: null,
      new_value: "new-secret-value",
      effective: "live",
    });
    mocks.preview.mockReturnValue({ mutateAsync: previewMock, isPending: false });
    writeMock.mockResolvedValueOnce({
      ok: true,
      key: "LLM_API_KEY",
      scope: "env",
      old: null,
      new: "",
      effective: "live",
      backup: "before.env",
      rev: "rev-key-2",
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /旧版 LLM API Key/ }));
    const editor = screen.getByRole("dialog", { name: "旧版 LLM API Key" });
    const input = within(editor).getByLabelText("新的 secret 值");
    expect(within(editor).getByRole("button", { name: "保存修改" })).toBeDisabled();

    await user.type(input, "new-secret-value");
    const beforeUnload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnload);
    expect(beforeUnload.defaultPrevented).toBe(true);

    await user.click(within(editor).getByRole("button", { name: "预览变更" }));
    expect(previewMock).toHaveBeenCalledWith({ key: "LLM_API_KEY", value: "new-secret-value" });
    expect(within(editor).getByRole("region", { name: "写入预览" })).toBeInTheDocument();

    await user.click(within(editor).getByLabelText("保存时清除此值"));
    await user.click(within(editor).getByRole("button", { name: "保存修改" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "旧版 LLM API Key" })).not.toBeInTheDocument();
    });
    expect(writeMock).toHaveBeenCalledWith({
      key: "LLM_API_KEY",
      value: "",
      clear: true,
      base_rev: "rev-key-1",
    });
  });
});
