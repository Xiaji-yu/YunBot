import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { settingsFixture } from "../../test/fixtures";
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

function renderPage() {
  return render(
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={["/settings/models"]}>
        <ModelsPage />
      </MemoryRouter>
    </ToastProvider>,
  );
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
    llmMock
      .mockResolvedValueOnce({
        need_confirm: true,
        confirm_token: "provider-token",
        confirm_nonce: "provider-nonce",
        expires_in: 300,
        action: "reorder",
        preview: { action: "reorder", value: ["fallback", "primary"] },
      })
      .mockResolvedValueOnce({ ok: true, action: "reorder", providers: [] });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(providerCard("主力供应商")).getByRole("button", { name: "下移 主力供应商" }));
    expect(llmMock).toHaveBeenNthCalledWith(1, {
      action: "reorder",
      ids: ["fallback", "primary"],
    });
    const confirmation = await screen.findByRole("dialog", { name: "线路顺序已更新" });
    await user.click(within(confirmation).getByRole("button", { name: "确认执行" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "线路顺序已更新" })).not.toBeInTheDocument();
    });
    expect(llmMock).toHaveBeenNthCalledWith(2, {
      action: "reorder",
      ids: ["fallback", "primary"],
      confirm_token: "provider-token",
      confirm_nonce: "provider-nonce",
    });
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
});
