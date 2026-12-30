import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { createSettingsFixture, settingsFixture } from "../../test/fixtures";
import { ModelsPage } from "./ModelsPage";

const mocks = vi.hoisted(() => ({
  settings: vi.fn(),
  llm: vi.fn(),
  search: vi.fn(),
}));

vi.mock("./queries", () => ({
  useLlmProviderMutation: mocks.llm,
  useSearchProviderMutation: mocks.search,
}));
vi.mock("../settings/queries", () => ({
  useSettingsQuery: mocks.settings,
}));

function page() {
  return (
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={["/settings/models"]}>
        <ModelsPage />
      </MemoryRouter>
    </ToastProvider>
  );
}

function renderPage() {
  return render(page());
}

function withPrimaryRevision(revision: string) {
  const llm = settingsFixture.llm;
  if (!llm) throw new Error("settings fixture missing llm");
  return createSettingsFixture({
    llm: {
      ...llm,
      providers: llm.providers.map((provider) =>
        provider.id === "primary" ? { ...provider, revision } : provider,
      ),
    },
  });
}

function providerCard(name: string): HTMLElement {
  const card = screen.getByRole("heading", { name }).closest("article");
  if (!card) throw new Error(`missing provider card: ${name}`);
  return card;
}

describe("models page", () => {
  let llmMock: ReturnType<typeof vi.fn>;
  let searchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    llmMock = vi.fn();
    searchMock = vi.fn();
    mocks.settings.mockReturnValue({
      data: settingsFixture,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    mocks.llm.mockReturnValue({ mutateAsync: llmMock, isPending: false });
    mocks.search.mockReturnValue({ mutateAsync: searchMock, isPending: false });
  });

  it("renders LLM, embedding and search status without exposing keys", () => {
    renderPage();

    expect(screen.getByRole("region", { name: "当前模型状态" })).toHaveTextContent("primary-model");
    expect(screen.getByRole("region", { name: "当前模型状态" })).toHaveTextContent("embedding-model");
    expect(screen.getByRole("heading", { name: "主力供应商" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "备用供应商" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "主搜索源" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "模型与 LLM" })).toHaveAttribute(
      "href",
      "/settings?cluster=llm",
    );
    expect(screen.getByRole("link", { name: "Embedding 与向量" })).toHaveAttribute(
      "href",
      "/settings?cluster=embedding",
    );
    expect(screen.getByRole("link", { name: "搜索" })).toHaveAttribute(
      "href",
      "/settings?cluster=search",
    );
    expect(screen.queryByText("sk-live")).not.toBeInTheDocument();
  });

  it("confirms a provider reorder before sending the second request", async () => {
    searchMock
      .mockResolvedValueOnce({
        need_confirm: true,
        confirm_token: "provider-token",
        confirm_nonce: "provider-nonce",
        expires_in: 300,
        action: "reorder",
        preview: { action: "reorder", value: ["search-backup", "search-primary"] },
      })
      .mockResolvedValueOnce({ ok: true, action: "reorder", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主搜索源")).getByRole("button", { name: "下移 主搜索源" }));
    expect(searchMock).toHaveBeenNthCalledWith(1, {
      action: "reorder",
      ids: ["search-backup", "search-primary"],
    });
    const confirmation = await screen.findByRole("dialog", { name: "线路顺序已更新" });
    await user.click(within(confirmation).getByRole("button", { name: "确认执行" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "线路顺序已更新" })).not.toBeInTheDocument();
    });
    expect(searchMock).toHaveBeenNthCalledWith(2, {
      action: "reorder",
      ids: ["search-backup", "search-primary"],
      confirm_token: "provider-token",
      confirm_nonce: "provider-nonce",
    });
  });

  it("forces the active LLM provider first and blocks moves across it", () => {
    const llm = settingsFixture.llm;
    if (!llm) throw new Error("settings fixture missing llm");
    const third = {
      ...llm.providers[1],
      id: "third",
      name: "第三供应商",
      revision: "e".repeat(64),
    };
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({
        llm: {
          ...llm,
          active_id: "fallback",
          providers: [...llm.providers, third],
        },
      }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    const section = screen.getByRole("region", { name: "LLM Providers" });
    const headings = within(section)
      .getAllByRole("heading", { level: 3 })
      .map((heading) => heading.textContent);
    expect(headings).toEqual(["备用供应商", "主力供应商", "第三供应商"]);

    expect(within(providerCard("备用供应商")).getByRole("button", { name: "上移 备用供应商" })).toBeDisabled();
    expect(within(providerCard("备用供应商")).getByRole("button", { name: "下移 备用供应商" })).toBeDisabled();
    expect(within(providerCard("主力供应商")).getByRole("button", { name: "上移 主力供应商" })).toBeDisabled();
    expect(within(providerCard("主力供应商")).getByRole("button", { name: "下移 主力供应商" })).toBeEnabled();
    expect(within(providerCard("第三供应商")).getByRole("button", { name: "上移 第三供应商" })).toBeEnabled();
    expect(within(providerCard("第三供应商")).getByRole("button", { name: "下移 第三供应商" })).toBeDisabled();
  });

  it("shows a direct connection test result without confirmation", async () => {
    llmMock.mockResolvedValueOnce({ ok: true, detail: "连接成功" });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "测试" }));

    expect(await screen.findByText("连接成功")).toBeInTheDocument();
    expect(llmMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sends the opened provider revision when editing", async () => {
    llmMock.mockResolvedValueOnce({ ok: true, action: "save", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const name = screen.getByRole("textbox", { name: "名称" });
    await user.clear(name);
    await user.type(name, "新名称");
    await user.click(screen.getByRole("button", { name: "检查并保存" }));

    expect(llmMock).toHaveBeenCalledWith(
      expect.objectContaining({
        action: "save",
        expected_rev: "a".repeat(64),
        provider: expect.objectContaining({ id: "primary", name: "新名称" }),
      }),
    );
  });

  it("disables an old editor after the provider revision changes", async () => {
    const user = userEvent.setup();
    const view = renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const name = screen.getByRole("textbox", { name: "名称" });
    await user.clear(name);
    await user.type(name, "基于旧版本");

    mocks.settings.mockReturnValue({
      data: withPrimaryRevision("e".repeat(64)),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    view.rerender(page());

    expect(await screen.findByText("配置已更新")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "检查并保存" })).toBeDisabled();
    expect(llmMock).not.toHaveBeenCalled();
  });

  it("disables an old confirmation after the provider revision changes", async () => {
    llmMock.mockResolvedValueOnce({
      need_confirm: true,
      confirm_token: "delete-token",
      confirm_nonce: "delete-nonce",
      expires_in: 300,
      action: "delete",
      preview: { id: "primary" },
    });
    const user = userEvent.setup();
    const view = renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "删除" }));
    expect(llmMock).toHaveBeenCalledWith({
      action: "delete",
      id: "primary",
      expected_rev: "a".repeat(64),
    });
    const confirmation = await screen.findByRole("dialog", { name: "LLM Provider 已删除" });

    mocks.settings.mockReturnValue({
      data: withPrimaryRevision("e".repeat(64)),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    view.rerender(page());

    expect(await within(confirmation).findByText(/此确认已失效/)).toBeInTheDocument();
    expect(within(confirmation).getByRole("button", { name: "确认执行" })).toBeDisabled();
    expect(llmMock).toHaveBeenCalledTimes(1);
  });

  it("leaves nullable temperature/max_tokens empty and omits untouched fields", async () => {
    const llm = settingsFixture.llm;
    if (!llm) throw new Error("settings fixture missing llm");
    mocks.settings.mockReturnValue({
      data: createSettingsFixture({
        llm: {
          ...llm,
          providers: llm.providers.map((provider) =>
            provider.id === "primary"
              ? { ...provider, temperature: null, max_tokens: null }
              : provider,
          ),
        },
      }),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    llmMock.mockResolvedValueOnce({ ok: true, action: "save", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const temperature = screen.getByRole("spinbutton", { name: /^温度/ });
    const maxTokens = screen.getByRole("spinbutton", { name: /^最大 token/ });
    expect(temperature).toHaveValue(null);
    expect(maxTokens).toHaveValue(null);
    const name = screen.getByRole("textbox", { name: "名称" });
    await user.clear(name);
    await user.type(name, "仅改名称");
    await user.click(screen.getByRole("button", { name: "检查并保存" }));

    const input = llmMock.mock.calls[0][0];
    expect(input.provider.name).toBe("仅改名称");
    expect(input.provider).not.toHaveProperty("temperature");
    expect(input.provider).not.toHaveProperty("max_tokens");
    expect(JSON.stringify(input)).not.toContain("0.7");
    expect(JSON.stringify(input)).not.toContain("4096");
  });

  it("submits explicit null only when a nullable field is cleared", async () => {
    llmMock.mockResolvedValueOnce({ ok: true, action: "save", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    await user.clear(screen.getByRole("spinbutton", { name: /^温度/ }));
    await user.clear(screen.getByRole("spinbutton", { name: /^最大 token/ }));
    await user.click(screen.getByRole("button", { name: "检查并保存" }));

    expect(llmMock).toHaveBeenCalledWith(
      expect.objectContaining({
        provider: expect.objectContaining({
          id: "primary",
          temperature: null,
          max_tokens: null,
        }),
      }),
    );
  });

  it("validates search key requirements while allowing an empty endpoint", async () => {
    searchMock.mockResolvedValueOnce({ ok: true, action: "save", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增搜索源" }));
    const dialog = screen.getByRole("dialog", { name: "新增搜索源" });
    await user.type(within(dialog).getByRole("textbox", { name: "名称" }), "新搜索源");
    await user.click(within(dialog).getByRole("button", { name: "检查并保存" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("请填写新 API key");
    expect(searchMock).not.toHaveBeenCalled();

    const endpoint = within(dialog).getByLabelText(/端点（可选）/);
    expect(endpoint).not.toBeRequired();
    expect(
      within(dialog).getByText(
        "留空使用所选格式的默认端点：https://api.bocha.ai/v1/web-search。",
      ),
    ).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText("搜索格式"), "tavily");
    expect(
      within(dialog).getByText(
        "留空使用所选格式的默认端点：https://api.tavily.com/search。",
      ),
    ).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText(/新 API key/), "sk-search");
    await user.click(within(dialog).getByRole("button", { name: "检查并保存" }));
    expect(searchMock).toHaveBeenCalledWith(
      expect.objectContaining({
        action: "save",
        clear_key: false,
        provider: expect.objectContaining({
          name: "新搜索源",
          endpoint: "",
          api_key: "sk-search",
        }),
      }),
    );
  });

  it("requires a new key when editing a search provider with key_set=false", async () => {
    searchMock.mockResolvedValueOnce({ ok: true, action: "save", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("备用搜索源")).getByRole("button", { name: "编辑" }));
    const dialog = screen.getByRole("dialog", { name: "编辑搜索源" });
    const name = within(dialog).getByRole("textbox", { name: "名称" });
    await user.type(name, "2");
    await user.click(within(dialog).getByRole("button", { name: "检查并保存" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("请填写新 API key");
    expect(searchMock).not.toHaveBeenCalled();

    await user.type(within(dialog).getByLabelText(/新 API key/), "sk-needed");
    await user.click(within(dialog).getByRole("button", { name: "检查并保存" }));
    expect(searchMock).toHaveBeenCalledWith(
      expect.objectContaining({
        provider: expect.objectContaining({ id: "search-backup", api_key: "sk-needed" }),
      }),
    );
  });

  it("fetches model IDs in the drawer and selects one via radio", async () => {
    llmMock.mockResolvedValueOnce({
      ok: true,
      models: ["primary-model", "gpt-4o-mini"],
      detail: "",
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const dialog = screen.getByRole("dialog", { name: "编辑 LLM Provider" });
    const keyInput = within(dialog).getByLabelText(/新 API key/);
    const modelInput = within(dialog).getByRole("textbox", { name: "模型" });
    expect(
      keyInput.compareDocumentPosition(modelInput) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "获取模型ID" }));

    expect(llmMock).toHaveBeenCalledWith({
      action: "models",
      id: "primary",
      provider: {
        id: "primary",
        protocol: "openai",
        endpoint: "https://llm.example.test/v1",
      },
    });
    expect(await within(dialog).findByText(/已获取 2 个模型 ID/)).toBeInTheDocument();
    const radio = within(dialog).getByRole("radio", { name: "gpt-4o-mini" });
    expect(within(dialog).getByRole("radio", { name: "primary-model" })).toBeChecked();

    await user.click(radio);
    expect(radio).toBeChecked();
    expect(within(dialog).getByRole("textbox", { name: "模型" })).toHaveValue("gpt-4o-mini");
  });

  it("uses the form endpoint and key when fetching models for a new provider", async () => {
    llmMock.mockResolvedValueOnce({
      ok: false,
      models: [],
      detail: "获取模型列表失败：HTTP 401",
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增 Provider" }));
    const dialog = screen.getByRole("dialog", { name: "新增 LLM Provider" });
    await user.type(within(dialog).getByLabelText(/^端点/), "https://new.example/v1");
    await user.type(within(dialog).getByLabelText(/新 API key/), "sk-new");
    await user.click(within(dialog).getByRole("button", { name: "获取模型ID" }));

    expect(llmMock).toHaveBeenCalledWith({
      action: "models",
      provider: {
        protocol: "openai",
        endpoint: "https://new.example/v1",
        api_key: "sk-new",
      },
    });
    expect(await within(dialog).findByText("获取模型列表失败：HTTP 401")).toBeInTheDocument();
  });

  it("keeps the LLM endpoint required", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增 Provider" }));
    const dialog = screen.getByRole("dialog", { name: "新增 LLM Provider" });
    await user.type(within(dialog).getByRole("textbox", { name: "名称" }), "新 LLM");
    await user.type(within(dialog).getByRole("textbox", { name: "模型" }), "m");
    const endpoint = within(dialog).getByLabelText(/^端点/);
    expect(endpoint).toBeRequired();
    await user.click(within(dialog).getByRole("button", { name: "检查并保存" }));
    expect(llmMock).not.toHaveBeenCalled();
  });

  it("keeps clear_key and a new API key mutually exclusive and hides clear_key for search", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const llmDialog = screen.getByRole("dialog", { name: "编辑 LLM Provider" });
    const key = within(llmDialog).getByLabelText(/新 API key/);
    const clear = within(llmDialog).getByRole("checkbox", { name: /清除已存密钥/ });
    await user.type(key, "sk-new");
    expect(clear).not.toBeChecked();
    await user.click(clear);
    expect(clear).toBeChecked();
    expect(key).toHaveValue("");
    expect(key).toBeDisabled();
    await user.click(clear);
    expect(key).toBeEnabled();
    await user.type(key, "sk-newer");
    expect(clear).not.toBeChecked();
    await user.click(within(llmDialog).getByRole("button", { name: "关闭 Provider 编辑器" }));
    const discard = await screen.findByRole("dialog", { name: "放弃未保存修改？" });
    await user.click(within(discard).getByRole("button", { name: "放弃修改" }));

    await user.click(within(providerCard("备用搜索源")).getByRole("button", { name: "编辑" }));
    const searchDialog = screen.getByRole("dialog", { name: "编辑搜索源" });
    expect(
      within(searchDialog).queryByRole("checkbox", { name: /清除已存密钥/ }),
    ).not.toBeInTheDocument();
  });

  it("renders provider confirmation preview with Chinese labels and endpoint/clear_key", async () => {
    llmMock.mockResolvedValueOnce({
      need_confirm: true,
      confirm_token: "token-save",
      confirm_nonce: "save-nonce",
      expires_in: 300,
      action: "save",
      preview: {
        id: "primary",
        name: "主力供应商",
        protocol: "openai",
        model: "primary-model",
        endpoint: "https://new.example.test/v1",
        temperature: null,
        max_tokens: null,
        enabled: true,
        key_set: true,
        clear_key: false,
      },
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const name = screen.getByRole("textbox", { name: "名称" });
    await user.clear(name);
    await user.type(name, "主力供应商2");
    await user.click(screen.getByRole("button", { name: "检查并保存" }));
    const confirmation = await screen.findByRole("dialog", { name: "LLM Provider 已保存" });
    expect(within(confirmation).getByText("端点")).toBeInTheDocument();
    expect(within(confirmation).getByText("https://new.example.test/v1")).toBeInTheDocument();
    expect(within(confirmation).getByText("清除旧密钥")).toBeInTheDocument();
    expect(within(confirmation).getAllByText("继承默认").length).toBe(2);
    expect(within(confirmation).queryByText("endpoint")).not.toBeInTheDocument();
    expect(within(confirmation).queryByText("clear_key")).not.toBeInTheDocument();
  });

  it("disables the drawer while saving and ignores ESC/backdrop until done", async () => {
    let resolveSave: ((value: { ok: true; action: "save"; providers: [] }) => void) | undefined;
    llmMock.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSave = resolve;
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const dialog = screen.getByRole("dialog", { name: "编辑 LLM Provider" });
    const name = within(dialog).getByRole("textbox", { name: "名称" });
    await user.type(name, "x");
    await user.click(within(dialog).getByRole("button", { name: "检查并保存" }));

    const close = within(dialog).getByRole("button", { name: "关闭 Provider 编辑器" });
    expect(close).toBeDisabled();
    expect(name).toBeDisabled();
    await user.keyboard("{Escape}");
    const backdrop = document.querySelector('[data-drawer-backdrop="true"]') as HTMLElement;
    expect(backdrop).toHaveAttribute("data-busy", "true");
    fireEvent.click(backdrop);
    expect(screen.getByRole("dialog", { name: "编辑 LLM Provider" })).toBeInTheDocument();
    expect(llmMock).toHaveBeenCalledTimes(1);
    resolveSave?.({ ok: true, action: "save", providers: [] });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "编辑 LLM Provider" })).not.toBeInTheDocument();
    });
  });

  it("keeps the editor mounted when settings polling fails with cached data", async () => {
    const user = userEvent.setup();
    const view = renderPage();
    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "编辑" }));
    const dialog = screen.getByRole("dialog", { name: "编辑 LLM Provider" });
    await user.type(within(dialog).getByRole("textbox", { name: "名称" }), "草稿");

    mocks.settings.mockReturnValue({
      data: settingsFixture,
      isPending: false,
      isError: true,
      isFetching: false,
      error: new Error("offline"),
      refetch: vi.fn(),
    });
    view.rerender(page());
    expect(screen.getByRole("dialog", { name: "编辑 LLM Provider" })).toBeInTheDocument();
    expect(screen.getByText("自动刷新失败，当前显示上次成功读取的数据")).toBeInTheDocument();
    expect(within(dialog).getByRole("textbox", { name: "名称" })).toHaveValue("主力供应商草稿");
  });
});
