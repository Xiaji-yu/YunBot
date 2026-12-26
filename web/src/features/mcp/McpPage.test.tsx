import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { ApiError } from "../../lib/api/client";
import type { SettingsPayload } from "../../lib/api/types";
import { McpPage } from "./McpPage";
import { mcpServerFixture, mcpSettingsFixture } from "./fixtures";

const serverRevision = "c".repeat(64);
const localRevision = "d".repeat(64);

const mocks = vi.hoisted(() => ({
  settings: vi.fn(),
  mutation: vi.fn(),
}));

vi.mock("../settings/queries", () => ({ useSettingsQuery: mocks.settings }));
vi.mock("./queries", () => ({ useMcpServerMutation: mocks.mutation }));

function renderPage() {
  return render(
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={["/settings/mcp"]}>
        <McpPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

function settingsResult(data: SettingsPayload | undefined = mcpSettingsFixture(), overrides: Record<string, unknown> = {}) {
  return {
    data,
    isPending: false,
    isError: false,
    isFetching: false,
    error: null,
    refetch: vi.fn(),
    ...overrides,
  };
}

function serverCard(name: string): HTMLElement {
  const card = screen.getByRole("heading", { name }).closest("article");
  if (!card) throw new Error(`missing server card: ${name}`);
  return card;
}

function challenge(action: "save" | "delete" | "test", preview: Record<string, unknown> = {}) {
  return {
    need_confirm: true as const,
    confirm_token: ["mcp", "token"].join("-"),
    confirm_nonce: "mcp-confirm-nonce",
    expires_in: 300,
    action,
    preview,
  };
}

describe("MCP page", () => {
  let mutateAsync: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    mutateAsync = vi.fn();
    mocks.settings.mockReturnValue(settingsResult());
    mocks.mutation.mockReturnValue({ mutateAsync, isPending: false });
  });

  it("renders runtime status and keeps credential values out of the editor", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(mocks.settings).toHaveBeenCalledWith(5_000);
    expect(screen.getByRole("region", { name: "MCP 状态摘要" })).toHaveTextContent("已连接");
    expect(serverCard("Blog")).toHaveTextContent("tools 3 / resources 1 / prompts 0");
    expect(serverCard("Blog")).toHaveTextContent("headers1 个");
    expect(screen.queryByDisplayValue("top-secret")).not.toBeInTheDocument();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    expect(within(editor).getByLabelText("新 Bearer token")).toHaveValue("");
    expect(within(editor).getByLabelText("自定义 headers（JSON）")).toHaveValue("");
    expect(within(editor).getByText("现有 header 名：X-API-Key")).toBeInTheDocument();
    expect(editor).toHaveTextContent("打开时状态");
    expect(editor).toHaveTextContent("运行 已连接");
  });

  it("invalidates a polluted editor snapshot and reloads the latest server without keeping secrets", async () => {
    const user = userEvent.setup();
    const { rerender } = renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    await user.type(within(editor).getByLabelText("展示名"), " 草稿");
    await user.type(within(editor).getByLabelText("新 Bearer token"), "draft-secret");

    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [mcpServerFixture({ name: "Blog updated", revision: "e".repeat(64) })],
        runtime: { blog: { connected: false, tools: 0, resources: 0, prompts: 0 } },
        degraded: false,
      },
    })));
    rerender(
      <ToastProvider>
        <MemoryRouter basename="/" initialEntries={["/settings/mcp"]}>
          <McpPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    expect(screen.getByText("配置已更新")).toBeInTheDocument();
    expect(within(editor).getByRole("button", { name: "检查并保存" })).toBeDisabled();
    await user.click(within(editor).getByRole("button", { name: "重新加载最新配置" }));

    const reloaded = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog updated" });
    expect(within(reloaded).getByLabelText("展示名")).toHaveValue("Blog updated");
    expect(within(reloaded).getByLabelText("新 Bearer token")).toHaveValue("");
    expect(reloaded).toHaveTextContent("运行 未连接");
  });

  it("invalidates the editor when only the server revision changes", async () => {
    const user = userEvent.setup();
    const { rerender } = renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [mcpServerFixture({ revision: "e".repeat(64) })],
        runtime: { blog: { connected: true, tools: 3, resources: 1, prompts: 0 } },
        degraded: false,
      },
    })));
    rerender(
      <ToastProvider>
        <MemoryRouter basename="/" initialEntries={["/settings/mcp"]}>
          <McpPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    expect(screen.getByText("配置已更新")).toBeInTheDocument();
  });

  it("confirms a new server save and sends the same semantic payload twice", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("save", {
        id: "docs",
        name: "Docs",
        transport: "http",
        enabled: true,
        endpoint: "https://docs.example.test/mcp",
        token_set: false,
        header_names: [],
      }))
      .mockResolvedValueOnce({
        ok: true,
        action: "save",
        backup: "mcp-servers-test.json",
        restart_required: true,
        servers: [],
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增 MCP Server" }));
    const editor = screen.getByRole("dialog", { name: "新增 MCP Server" });
    await user.type(within(editor).getByLabelText("ID"), "docs");
    await user.type(within(editor).getByLabelText("展示名"), "Docs");
    await user.type(within(editor).getByLabelText("HTTP / SSE 端点"), "https://docs.example.test/mcp");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    const server = {
      id: "docs",
      name: "Docs",
      transport: "http",
      enabled: true,
      url: "https://docs.example.test/mcp",
      allowed_roots: [],
      connect_timeout: 10,
      read_timeout: 120,
      reconnect_initial: 1,
      reconnect_max: 60,
      sampling_enabled: true,
      elicitation_enabled: true,
    };
    expect(mutateAsync).toHaveBeenNthCalledWith(1, {
      action: "save",
      expected_exists: false,
      expected_rev: null,
      server,
    });
    const confirmation = await screen.findByRole("dialog", { name: "确认新增 MCP Server" });
    expect(confirmation).toHaveTextContent("必须重启");
    await user.click(within(confirmation).getByRole("button", { name: "确认保存" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "新增 MCP Server" })).not.toBeInTheDocument();
    });
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      action: "save",
      expected_exists: false,
      expected_rev: null,
      server,
      confirm_token: ["mcp", "token"].join("-"),
      confirm_nonce: "mcp-confirm-nonce",
    });
  });

  it("requires every stored credential channel to be replaced before changing an endpoint", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    const endpoint = within(editor).getByLabelText("HTTP / SSE 端点");
    await user.clear(endpoint);
    await user.type(endpoint, "https://other.example.test/mcp");
    await user.type(within(editor).getByLabelText("新 Bearer token"), "new-token");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    expect(within(editor).getByRole("alert")).toHaveTextContent("敏感 header");
    expect(mutateAsync).not.toHaveBeenCalled();

    fireEvent.change(within(editor).getByLabelText("自定义 headers（JSON）"), { target: { value: JSON.stringify({ "X-API-Key": ["replacement", "value"].join("-") }) } });
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(mutateAsync).toHaveBeenCalledTimes(1);
  });

  it("allows explicit per-channel clears instead of pretending an empty token is a new credential", async () => {
    mutateAsync.mockResolvedValueOnce(challenge("save", { id: "blog", token_set: false }));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    const endpoint = within(editor).getByLabelText("HTTP / SSE 端点");
    await user.clear(endpoint);
    await user.type(endpoint, "https://other.example.test/mcp");
    await user.click(within(editor).getByLabelText("清除已设置 token"));
    await user.click(within(editor).getByLabelText("清除全部 headers"));
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    const input = mutateAsync.mock.calls[0][0];
    expect(input).toMatchObject({ expected_exists: true, expected_rev: serverRevision });
    expect(input.clear_token).toBe(true);
    expect(input.clear_headers).toBe(true);
    expect(input.server).not.toHaveProperty("token");
    expect(input.server).not.toHaveProperty("headers");
  });

  it("keeps the editor closed off while a save request is busy", async () => {
    let resolveChallenge: ((value: ReturnType<typeof challenge>) => void) | undefined;
    mutateAsync.mockReturnValueOnce(new Promise((resolve) => { resolveChallenge = resolve; }));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    await user.type(within(editor).getByLabelText("展示名"), " 修改");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(within(editor).getByLabelText("展示名")).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "关闭 MCP Server 编辑器" })).toBeDisabled();
    await user.click(within(editor).getByRole("button", { name: "关闭 MCP Server 编辑器" }));

    expect(editor).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "确认保存 MCP Server 修改" })).not.toBeInTheDocument();
    resolveChallenge?.(challenge("save", { id: "blog" }));
    expect(await screen.findByRole("dialog", { name: "确认保存 MCP Server 修改" })).toBeInTheDocument();
  });

  it("does not retry a write when the network result is uncertain", async () => {
    mutateAsync.mockRejectedValueOnce(new ApiError(0, "网络请求失败，请检查连接后重试。"));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "删除 Blog" }));

    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.getAllByText(/请求结果不确定/).length).toBeGreaterThan(0);
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog", { name: "删除 MCP Server" })).not.toBeInTheDocument();
  });

  it("confirms enable/disable as a restart-required save without resending secrets", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("save", { id: "blog", enabled: false }))
      .mockResolvedValueOnce({
        ok: true,
        action: "save",
        backup: "mcp-servers-test.json",
        restart_required: true,
        servers: [],
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "停用 Blog" }));
    const firstInput = mutateAsync.mock.calls[0][0];
    expect(firstInput).toMatchObject({ expected_exists: true, expected_rev: serverRevision });
    expect(firstInput.action).toBe("save");
    expect(firstInput.server.enabled).toBe(false);
    expect(firstInput.server.url).toBe("https://mcp.example.test/server");
    expect(firstInput.server).not.toHaveProperty("token");
    expect(firstInput.server).not.toHaveProperty("headers");

    const confirmation = await screen.findByRole("dialog", { name: "停用 MCP Server" });
    await user.click(within(confirmation).getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
    expect(mutateAsync.mock.calls[1][0]).toMatchObject({
      action: "save",
      expected_exists: true,
      expected_rev: serverRevision,
      confirm_token: ["mcp", "token"].join("-"),
      confirm_nonce: "mcp-confirm-nonce",
    });
  });

  it("warns that deletion has no web restore path before the second request", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("delete", { id: "blog" }))
      .mockResolvedValueOnce({
        ok: true,
        action: "delete",
        backup: "mcp-servers-test.json",
        restart_required: true,
        servers: [],
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "删除 Blog" }));
    expect(mutateAsync).toHaveBeenNthCalledWith(1, {
      action: "delete",
      id: "blog",
      expected_exists: true,
      expected_rev: serverRevision,
    });
    const confirmation = await screen.findByRole("dialog", { name: "删除 MCP Server" });
    expect(confirmation).toHaveTextContent("没有 Web 恢复入口");
    expect(confirmation).toHaveTextContent("删除不可撤销");
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    await user.click(within(confirmation).getByRole("button", { name: "确认删除" }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      action: "delete",
      id: "blog",
      expected_exists: true,
      expected_rev: serverRevision,
      confirm_token: ["mcp", "token"].join("-"),
      confirm_nonce: "mcp-confirm-nonce",
    });
  });

  it("pins HTTP tests to the clicked server revision in both confirmation stages", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("test", { id: "blog", transport: "http" }))
      .mockResolvedValueOnce({
        ok: true,
        detail: "连接正常",
        status: { connected: true, tools: 1, resources: 0, prompts: 0 },
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "测试 Blog" }));
    expect(mutateAsync).toHaveBeenNthCalledWith(1, {
      action: "test",
      id: "blog",
      expected_exists: true,
      expected_rev: serverRevision,
    });
    const confirmation = await screen.findByRole("dialog", { name: "测试 MCP 连接" });
    await user.click(within(confirmation).getByRole("button", { name: "确认测试" }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      action: "test",
      id: "blog",
      expected_exists: true,
      expected_rev: serverRevision,
      confirm_token: ["mcp", "token"].join("-"),
      confirm_nonce: "mcp-confirm-nonce",
    });
  });

  it("requires explicit stdio opt-in before the challenge and real test", async () => {
    const local = mcpServerFixture({
      id: "local",
      name: "Local",
      transport: "stdio",
      endpoint: "",
      command: "python",
      args: ["server.py"],
      token_set: false,
      header_names: [],
      revision: localRevision,
    });
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [local],
        runtime: { local: { connected: false, tools: 0, resources: 0, prompts: 0 } },
        degraded: false,
      },
    })));
    mutateAsync
      .mockResolvedValueOnce(challenge("test", { id: "local", transport: "stdio" }))
      .mockResolvedValueOnce({
        ok: true,
        detail: "连接正常（tools=1 resources=0 prompts=0）",
        status: { connected: true, tools: 1, resources: 0, prompts: 0 },
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Local")).getByRole("button", { name: "测试 Local" }));
    expect(mutateAsync).not.toHaveBeenCalled();
    const consent = screen.getByRole("dialog", { name: "允许测试 stdio Server？" });
    expect(consent).toHaveTextContent("这会启动本地进程");
    await user.click(within(consent).getByRole("button", { name: "允许并继续" }));

    expect(mutateAsync).toHaveBeenNthCalledWith(1, {
      action: "test",
      id: "local",
      allow_stdio_test: true,
      expected_exists: true,
      expected_rev: localRevision,
    });
    const confirmation = await screen.findByRole("dialog", { name: "测试 stdio MCP 连接" });
    await user.click(within(confirmation).getByRole("button", { name: "确认测试" }));

    expect((await screen.findAllByText("连接正常（tools=1 resources=0 prompts=0）")).length).toBeGreaterThan(0);
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      action: "test",
      id: "local",
      allow_stdio_test: true,
      expected_exists: true,
      expected_rev: localRevision,
      confirm_token: ["mcp", "token"].join("-"),
      confirm_nonce: "mcp-confirm-nonce",
    });
  });

  it("shows partial degradation and empty state without hiding the page", () => {
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      errors: ["mcp: degraded"],
      mcp: {
        effective: "boot",
        servers: [],
        runtime: {},
        degraded: true,
        error: "config invalid",
      },
    })));
    renderPage();

    expect(screen.getByText("部分设置读取不完整")).toBeInTheDocument();
    expect(screen.getByText("mcp: degraded")).toBeInTheDocument();
    expect(screen.getAllByText("MCP 配置不可用").length).toBeGreaterThan(0);
    expect(screen.queryByText("尚未配置 MCP Server")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "MCP" })).toBeInTheDocument();
  });

  it("shows loading and retryable error states", () => {
    mocks.settings.mockReturnValue(settingsResult(undefined, {
      data: undefined,
      isPending: true,
    }));
    const { unmount } = renderPage();
    expect(screen.getByLabelText("正在读取 MCP 配置…")).toBeInTheDocument();

    unmount();
    mocks.settings.mockReturnValue(settingsResult(undefined, {
      data: undefined,
      isPending: false,
      isError: true,
      error: new Error("offline"),
    }));
    renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent("MCP 配置读取失败");
    expect(screen.getByRole("button", { name: "重新读取" })).toBeEnabled();
  });

  it("round-trips stdio args as a JSON string array without trimming empty or spaced values", async () => {
    const specialArgs = ["--flag", "", " two words ", "line1\nline2"];
    const local = mcpServerFixture({
      id: "local",
      name: "Local",
      transport: "stdio",
      endpoint: "",
      command: "python",
      args: specialArgs,
      token_set: false,
      header_names: [],
      env_names: [],
    });
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [local],
        runtime: { local: { connected: false, tools: 0, resources: 0, prompts: 0 } },
        degraded: false,
      },
    })));
    mutateAsync.mockResolvedValueOnce(challenge("save", { id: "local", transport: "stdio" }));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Local")).getByRole("button", { name: "编辑 Local" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Local" });
    expect(within(editor).getByLabelText("stdio args（JSON 字符串数组）")).toHaveValue(JSON.stringify(specialArgs));
    const nameInput = within(editor).getByLabelText("展示名");
    await user.clear(nameInput);
    await user.type(nameInput, "Local 2");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    expect(mutateAsync.mock.calls[0][0].server.args).toEqual(specialArgs);
  });

  it("warns in the confirmation preview that transport switch deletes old credentials", async () => {
    mutateAsync.mockResolvedValueOnce(challenge("save", {
      id: "blog",
      transport: "stdio",
      token_set: false,
      header_names: [],
    }));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    await user.selectOptions(within(editor).getByLabelText("传输"), "stdio");
    await user.type(within(editor).getByLabelText("stdio command"), "python");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    const confirmation = await screen.findByRole("dialog", { name: "确认保存 MCP Server 修改" });
    expect(confirmation).toHaveTextContent("旧凭据将被删除");
  });

  it("supports env display and explicit clear_env on HTTP/SSE endpoint changes", async () => {
    const legacy = mcpServerFixture({
      token_set: false,
      header_names: [],
      env_names: ["LEGACY_SECRET"],
    });
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [legacy],
        runtime: { blog: { connected: false, tools: 0, resources: 0, prompts: 0 } },
        degraded: false,
      },
    })));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    const endpoint = within(editor).getByLabelText("HTTP / SSE 端点");
    await user.clear(endpoint);
    await user.type(endpoint, "https://other.example.test/mcp");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(within(editor).getByRole("alert")).toHaveTextContent("env（LEGACY_SECRET）");
    expect(mutateAsync).not.toHaveBeenCalled();

    mutateAsync.mockResolvedValueOnce(challenge("save", { id: "blog", env_names: [] }));
    await user.click(within(editor).getByLabelText("清除全部 env"));
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    expect(mutateAsync.mock.calls[0][0].clear_env).toBe(true);
  });

  it("requires replacing every old header (even non-sensitive names) on endpoint change", async () => {
    const legacy = mcpServerFixture({
      token_set: false,
      header_names: ["X-Custom"],
      env_names: [],
    });
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [legacy],
        runtime: { blog: { connected: false, tools: 0, resources: 0, prompts: 0 } },
        degraded: false,
      },
    })));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    const endpoint = within(editor).getByLabelText("HTTP / SSE 端点");
    await user.clear(endpoint);
    await user.type(endpoint, "https://other.example.test/mcp");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(within(editor).getByRole("alert")).toHaveTextContent("X-Custom");
    expect(mutateAsync).not.toHaveBeenCalled();

    mutateAsync.mockResolvedValueOnce(challenge("save", { id: "blog" }));
    fireEvent.change(within(editor).getByLabelText("自定义 headers（JSON）"), {
      target: { value: JSON.stringify({ "X-Custom": "new-value" }) },
    });
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(mutateAsync).toHaveBeenCalledTimes(1);
  });

  it("disables testing for disabled servers and explains why", () => {
    const disabled = mcpServerFixture({ id: "off", name: "Off", enabled: false });
    mocks.settings.mockReturnValue(settingsResult(mcpSettingsFixture({
      mcp: {
        effective: "boot",
        servers: [disabled],
        runtime: { off: { connected: false, tools: 0, resources: 0, prompts: 0 } },
        degraded: false,
      },
    })));
    renderPage();

    expect(within(serverCard("Off")).getByRole("button", { name: "测试 Off" })).toBeDisabled();
    expect(serverCard("Off")).toHaveTextContent("请先启用并重启后再测试连接");
  });

  it("keeps the editor mounted with draft text when background polling fails", async () => {
    const data = mcpSettingsFixture();
    const user = userEvent.setup();
    const { rerender } = renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    await user.type(within(editor).getByLabelText("展示名"), " 草稿");

    mocks.settings.mockReturnValue(settingsResult(data, {
      isError: true,
      error: new Error("poll failed"),
    }));
    rerender(
      <ToastProvider>
        <MemoryRouter basename="/" initialEntries={["/settings/mcp"]}>
          <McpPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    expect(screen.getByText("自动刷新失败")).toBeInTheDocument();
    expect(screen.getByText(/当前显示上次成功读取的数据/)).toBeInTheDocument();
    const stillOpen = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    expect(within(stillOpen).getByLabelText("展示名")).toHaveValue("Blog 草稿");
  });

  it("keeps the underlying editor disabled while a confirmation preview is open", async () => {
    mutateAsync.mockResolvedValueOnce(challenge("save", { id: "blog", name: "Blog" }));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(serverCard("Blog")).getByRole("button", { name: "编辑 Blog" }));
    const editor = screen.getByRole("dialog", { name: "编辑 MCP Server · Blog" });
    await user.type(within(editor).getByLabelText("展示名"), " 草稿");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    await screen.findByRole("dialog", { name: "确认保存 MCP Server 修改" });
    expect(within(editor).getByLabelText("展示名")).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "正在保存…", hidden: true })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "关闭 MCP Server 编辑器", hidden: true })).toBeDisabled();
    expect(editor.parentElement).toHaveAttribute("inert");
  });
});
