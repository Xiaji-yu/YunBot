import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { ApiError } from "../../lib/api/client";
import { createSettingsFixture, settingFixture, settingsFixture } from "../../test/fixtures";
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

  it("supports fuzzy matching and shows result paths in settings search", async () => {
    const user = userEvent.setup();
    renderPage();
    const search = screen.getByRole("searchbox", { name: "搜索配置" });

    await user.type(search, "历史预算");
    expect(screen.getByText(/1 项匹配/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /历史 Token 预算/ })).toBeInTheDocument();
    expect(screen.getByText("路径：配置 / 记忆与知识 / 记忆")).toBeInTheDocument();
  });

  it("waits for IME composition before committing Chinese search text", () => {
    renderPage();
    const search = screen.getByRole("searchbox", { name: "搜索配置" });

    fireEvent.compositionStart(search);
    fireEvent.change(search, { target: { value: "lishi" } });
    fireEvent.change(search, { target: { value: "历史" } });
    expect(search).toHaveValue("历史");
    expect(screen.getByTestId("location")).not.toHaveTextContent("q=");
    expect(screen.queryByText(/1 项匹配/)).not.toBeInTheDocument();

    fireEvent.compositionEnd(search);
    expect(search).toHaveValue("历史");
    expect(screen.getByTestId("location")).toHaveTextContent("q=%E5%8E%86%E5%8F%B2");
    expect(screen.getByText(/1 项匹配/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /历史 Token 预算/ })).toBeInTheDocument();
  });

  it("marks setting clusters and rows for sequential reveal", () => {
    const { container } = renderPage("/settings?cluster=agent");
    const content = container.querySelector("[data-page-reveal-expand]");
    expect(content).not.toBeNull();
    const cluster = container.querySelector("section[aria-labelledby]");
    expect(cluster).toHaveAttribute("data-page-reveal-expand", "");
    const rows = cluster?.querySelectorAll("button[data-page-reveal-leaf]") ?? [];
    expect(rows.length).toBeGreaterThan(1);
  });

  it("opens the setting addressed by the key query parameter", () => {
    renderPage("/settings?cluster=memory&key=yaml%3Aagent.history_token_budget");

    expect(screen.getByRole("dialog", { name: "历史 Token 预算" })).toBeInTheDocument();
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

  it("maps env_file_missing readonly banner to actionable instructions without raw code", () => {
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({
        env_write: { writable: false, reason: "env_file_missing", scope: "env", path: ".env" },
      }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    const banner = screen.getByText("写入能力受限").closest('[role="status"]');
    expect(banner).toHaveTextContent("挂载 .env");
    expect(banner).toHaveTextContent("AGENT_ENV_FILE");
    expect(banner).toHaveTextContent("config.yaml");
    expect(banner).toHaveTextContent("Provider");
    expect(banner).not.toHaveTextContent("env_file_missing");
  });

  it("maps settings read errors without exposing internal error codes", () => {
    mocks.settings.mockReturnValue({
      data: undefined,
      isPending: false,
      isError: true,
      isFetching: false,
      error: new ApiError(409, "env_file_missing"),
      refetch: vi.fn(),
    });
    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("配置读取失败");
    expect(alert).toHaveTextContent("挂载 .env");
    expect(alert).toHaveTextContent("AGENT_ENV_FILE");
    expect(alert).not.toHaveTextContent("env_file_missing");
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
    expect(previewMock).toHaveBeenCalledWith({ key: "LLM_API_KEY", value: "new-secret-value", clear: false });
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
  it("normalizes env boolean 1/0 values in list, editor and search", async () => {
    const user = userEvent.setup();
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({
        clusters: settingsFixture.clusters?.map((entry) => ({
          ...entry,
          items: entry.items.map((item) => item.key === "AGENT_GROUP_CONTEXT"
            ? { ...item, value: "1", default: "0" }
            : item),
        })) ?? null,
      }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    const row = screen.getByRole("button", { name: /群聊上下文/ });
    expect(row).toHaveTextContent("开启");
    const search = screen.getByRole("searchbox", { name: "搜索配置" });
    await user.type(search, "关闭");
    expect(screen.queryByRole("button", { name: /群聊上下文/ })).not.toBeInTheDocument();
    await user.clear(search);
    await user.type(search, "开启");
    expect(screen.getByRole("button", { name: /群聊上下文/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /群聊上下文/ }));
    const editor = screen.getByRole("dialog", { name: "群聊上下文" });
    const checkbox = within(editor).getByRole("checkbox");
    const switchRow = checkbox.closest("label");
    expect(checkbox).toBeChecked();
    expect(switchRow).toHaveTextContent("开启");
    await user.click(checkbox);
    expect(checkbox).not.toBeChecked();
    expect(switchRow).toHaveTextContent("关闭");
  });

  it("renders only one control for long text and never a plaintext textarea for secrets", async () => {
    const user = userEvent.setup();
    const longItem = settingFixture({
      key: "AGENT_LONG_TEXT",
      kind: "str",
      label: "长文本设置",
      value: "x".repeat(150),
      max_len: 256,
      can_clear: false,
      cluster: "agent",
      rev: "rev-long-1",
    });
    const longSecret = settingFixture({
      key: "SEARCH_API_KEY",
      kind: "str",
      label: "长 secret",
      value: null,
      is_set: true,
      secret: true,
      max_len: 256,
      cluster: "agent",
      rev: "rev-secret-long-1",
    });
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({
        clusters: [{
          id: "agent",
          title: "Agent 运行",
          description: "test",
          gate_key: null,
          gate_value: null,
          enabled: true,
          total: 2,
          writable: 2,
          danger: 0,
          items: [longItem, longSecret],
        }],
      }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    await user.click(screen.getByRole("button", { name: /长文本设置/ }));
    const longEditor = screen.getByRole("dialog", { name: "长文本设置" });
    const controls = within(longEditor).getAllByRole("textbox");
    expect(controls).toHaveLength(1);
    expect(controls[0].tagName).toBe("TEXTAREA");
    expect(longEditor.querySelector("input[type='text']")).toBeNull();
    await user.click(within(longEditor).getByRole("button", { name: "关闭设置编辑器" }));

    await user.click(screen.getByRole("button", { name: /长 secret/ }));
    const secretEditor = screen.getByRole("dialog", { name: "长 secret" });
    const secretInput = within(secretEditor).getByLabelText("新的 secret 值");
    expect(secretInput).toHaveAttribute("type", "password");
    expect(secretEditor.querySelector("textarea")).toBeNull();
    await user.type(secretInput, "long-secret-value");
    expect(secretEditor.querySelector("textarea")).toBeNull();
    expect(secretInput).toHaveAttribute("type", "password");
    await user.click(within(secretEditor).getByLabelText("显示输入内容"));
    expect(secretInput).toHaveAttribute("type", "text");
  });

  it("uses is_set for secret status and supports clear previews and confirmation", async () => {
    const previewMock = vi.fn().mockResolvedValue({
      key: "LLM_API_KEY",
      scope: "env",
      description: "旧版凭据",
      kind: "str",
      current_file: true,
      current_runtime: true,
      new_value: "",
      clear: true,
      effective: "live",
    });
    mocks.preview.mockReturnValue({ mutateAsync: previewMock, isPending: false });
    writeMock.mockResolvedValueOnce({
      need_confirm: true,
      confirm_token: "secret-token",
      confirm_nonce: "secret-nonce",
      expires_in: 300,
      key: "LLM_API_KEY",
      scope: "env",
      effective: "live",
      secret: true,
      clear: true,
      warning: "",
      old: "***",
      new: "",
    });
    const user = userEvent.setup();
    const unset = createSettingsFixture({
      clusters: settingsFixture.clusters?.map((entry) => ({
        ...entry,
        items: entry.items.map((item) => item.key === "LLM_API_KEY"
          ? { ...item, is_set: false, value: null }
          : item),
      })) ?? null,
    });
    mocks.settings.mockReturnValue({
      data: unset,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    const view = renderPage();

    await user.click(screen.getByRole("button", { name: /旧版 LLM API Key/ }));
    let editor = screen.getByRole("dialog", { name: "旧版 LLM API Key" });
    const currentRow = within(editor).getByText("当前值").closest("div");
    expect(currentRow).toHaveTextContent("未设置");
    expect(currentRow).not.toHaveTextContent("已设置");

    // 切换为已设置后重新打开，编辑器应读 is_set 而不是恒为 null 的 value
    mocks.settings.mockReturnValue({
      data: settingsFixture,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    view.rerender(page());
    view.unmount();

    renderPage();
    await user.click(screen.getByRole("button", { name: /旧版 LLM API Key/ }));
    editor = screen.getByRole("dialog", { name: "旧版 LLM API Key" });
    expect(within(editor).getByText("当前值").closest("div")).toHaveTextContent("已设置（值不回显）");

    await user.click(within(editor).getByLabelText("保存时清除此值"));
    await user.click(within(editor).getByRole("button", { name: "预览变更" }));
    expect(previewMock).toHaveBeenCalledWith({ key: "LLM_API_KEY", value: "", clear: true });
    const previewRegion = await within(editor).findByRole("region", { name: "写入预览" });
    expect(previewRegion).toHaveTextContent("将清除（恢复未设置）");

    await user.click(within(editor).getByRole("button", { name: "保存修改" }));
    const confirmation = await screen.findByRole("dialog", { name: "确认写入配置" });
    expect(confirmation).toHaveTextContent("即将清除 LLM_API_KEY（恢复未设置）");
    expect(confirmation).toHaveTextContent("将清除（恢复未设置）");
    expect(within(confirmation).getByRole("button", { name: "确认清除" })).toBeInTheDocument();
  });

  it("maps preview boolean false for secrets to 未设置", async () => {
    const previewMock = vi.fn().mockResolvedValue({
      key: "LLM_API_KEY",
      scope: "env",
      description: "旧版凭据",
      kind: "str",
      current_file: false,
      current_runtime: false,
      new_value: "***",
      clear: false,
      effective: "live",
    });
    mocks.preview.mockReturnValue({ mutateAsync: previewMock, isPending: false });
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: /旧版 LLM API Key/ }));
    const editor = screen.getByRole("dialog", { name: "旧版 LLM API Key" });
    await user.type(within(editor).getByLabelText("新的 secret 值"), "next-secret");
    await user.click(within(editor).getByRole("button", { name: "预览变更" }));
    const region = await within(editor).findByRole("region", { name: "写入预览" });
    const rows = within(region).getAllByText("未设置");
    expect(rows.length).toBeGreaterThanOrEqual(2);
  });

  it("degrades when settings block is null without crashing", () => {
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({ settings: null, errors: ["settings: unavailable"] }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();
    expect(screen.getByRole("heading", { name: "设置详情" })).toBeInTheDocument();
    expect(screen.getByLabelText("设置摘要")).toHaveTextContent("敏感项0");
    expect(screen.getByText("设置项数据不可用")).toBeInTheDocument();
    expect(screen.getByText("settings: unavailable")).toBeInTheDocument();
  });

  it("shows the active cluster and searches across clusters with q", async () => {
    const user = userEvent.setup();
    renderPage("/settings?cluster=llm");
    expect(screen.getByLabelText("当前功能簇")).toHaveTextContent("模型与检索");
    expect(screen.queryByRole("button", { name: /历史 Token 预算/ })).not.toBeInTheDocument();

    const search = screen.getByRole("searchbox", { name: "搜索配置" });
    await user.type(search, "history");
    expect(screen.getByLabelText("当前功能簇")).toHaveTextContent("搜索已覆盖全部功能簇");
    expect(screen.getByRole("button", { name: /历史 Token 预算/ })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("cluster=llm");
    expect(screen.getByTestId("location")).toHaveTextContent("q=history");

    await user.click(screen.getByRole("button", { name: "查看全部设置" }));
    expect(screen.getByTestId("location")).not.toHaveTextContent("cluster=llm");
    expect(screen.getByTestId("location")).toHaveTextContent("q=history");
  });

  it("keeps the draft open when polling fails with cached data", async () => {
    const user = userEvent.setup();
    const view = renderPage();
    await user.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    const editor = screen.getByRole("dialog", { name: "最大迭代次数" });
    await user.clear(within(editor).getByLabelText("新值"));
    await user.type(within(editor).getByLabelText("新值"), "42");

    mocks.settings.mockReturnValue({
      data: settingsFixture,
      isPending: false,
      isError: true,
      isFetching: false,
      error: new Error("offline"),
      refetch: vi.fn(),
    });
    view.rerender(page());
    expect(screen.getByText("自动刷新失败，当前显示上次成功读取的数据。")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "最大迭代次数" })).toBeInTheDocument();
    expect(within(editor).getByLabelText("新值")).toHaveValue("42");
  });

  it("locks editing and prevents duplicate preview/save while pending and marks drawer busy", async () => {
    const user = userEvent.setup();
    let resolvePreview: ((value: unknown) => void) | undefined;
    const previewMock = vi.fn(() => new Promise((resolve) => { resolvePreview = resolve; }));
    mocks.preview.mockReturnValue({ mutateAsync: previewMock, isPending: false });
    renderPage();

    await user.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    const editor = screen.getByRole("dialog", { name: "最大迭代次数" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "12");
    await user.click(within(editor).getByRole("button", { name: "预览变更" }));
    expect(previewMock).toHaveBeenCalledTimes(1);
    expect(input).toBeDisabled();
    expect(within(editor).getByRole("button", { name: /预览变更/ })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: /保存修改/ })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "关闭设置编辑器" })).toBeDisabled();
    await user.click(within(editor).getByRole("button", { name: /预览变更/ })).catch(() => undefined);
    expect(previewMock).toHaveBeenCalledTimes(1);

    if (resolvePreview) {
      resolvePreview({
        key: "AGENT_MAX_ITERATIONS",
        scope: "env",
        description: "",
        kind: "int",
        current_file: 8,
        current_runtime: 8,
        new_value: "12",
        clear: false,
        effective: "live",
      });
    }
    await waitFor(() => expect(input).toBeEnabled());
  });

  it("marks the drawer busy while saving and prevents duplicate submission", async () => {
    const user = userEvent.setup();
    let resolveWrite: ((value: unknown) => void) | undefined;
    writeMock.mockReturnValueOnce(new Promise((resolve) => { resolveWrite = resolve; }));
    renderPage();

    await user.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    const editor = screen.getByRole("dialog", { name: "最大迭代次数" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "12");
    await user.click(within(editor).getByRole("button", { name: "保存修改" }));
    expect(writeMock).toHaveBeenCalledTimes(1);
    expect(within(editor).getByRole("button", { name: "关闭设置编辑器" })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: /保存修改/ })).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog", { name: "最大迭代次数" })).toBeInTheDocument();
    if (resolveWrite) {
      resolveWrite({
        ok: true,
        key: "AGENT_MAX_ITERATIONS",
        scope: "env",
        old: "8",
        new: "12",
        effective: "live",
        backup: "before.env",
        rev: "rev-agent-2",
      });
    }
  });

});
