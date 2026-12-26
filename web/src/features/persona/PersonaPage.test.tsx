import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { personaDetailFixture, personaListFixture } from "./fixtures";
import type { PersonaListResponse } from "./types";
import { PersonaPage } from "./PersonaPage";

const mocks = vi.hoisted(() => ({
  personas: vi.fn(),
  detail: vi.fn(),
  mutation: vi.fn(),
}));

vi.mock("./queries", () => ({
  usePersonasQuery: mocks.personas,
  usePersonaDetailQuery: mocks.detail,
  usePersonaMutation: mocks.mutation,
}));

function Page() {
  return (
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={["/settings/persona"]}>
        <PersonaPage />
      </MemoryRouter>
    </ToastProvider>
  );
}

function renderPage() {
  return render(<Page />);
}

function personasResult(data: PersonaListResponse | undefined = personaListFixture(), overrides: Record<string, unknown> = {}) {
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

function personaCard(name: string): HTMLElement {
  const card = screen.getByRole("heading", { name }).closest("article");
  if (!card) throw new Error(`missing persona card: ${name}`);
  return card;
}

function challenge(action: "save" | "delete", preview: Record<string, unknown> = {}) {
  return {
    need_confirm: true as const,
    confirm_token: ["persona", "token"].join("-"),
    confirm_nonce: "persona-confirm-nonce",
    expires_in: 300,
    action,
    preview,
  };
}

describe("persona page", () => {
  let mutateAsync: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    mutateAsync = vi.fn();
    mocks.personas.mockReturnValue(personasResult());
    mocks.detail.mockImplementation((name: string | null) => ({
      data: name ? personaDetailFixture({ name }) : undefined,
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));
    mocks.mutation.mockReturnValue({ mutateAsync, isPending: false });
  });

  it("renders defaults, group bindings and disables delete only for the effective default", () => {
    renderPage();

    expect(screen.getByRole("link", { name: "人格成长配置" })).toHaveAttribute(
      "href",
      "/settings?cluster=persona",
    );
    expect(mocks.personas).toHaveBeenCalled();
    expect(within(personaCard("assistant")).getByText("默认")).toBeInTheDocument();
    expect(within(personaCard("assistant")).getByRole("button", { name: "删除 assistant" })).toBeDisabled();
    expect(within(personaCard("writer")).getByRole("button", { name: "删除 writer" })).toBeEnabled();
    expect(screen.getByText("→ writer")).toBeInTheDocument();
  });

  it("keeps deletion disabled when the effective default is unknown", () => {
    mocks.personas.mockReturnValue(personasResult(personaListFixture({
      effective_default_known: false,
      effective_default: null,
    })));
    renderPage();

    expect(within(personaCard("writer")).getByRole("button", { name: "删除 writer" })).toBeDisabled();
    expect(personaCard("writer")).toHaveTextContent("当前 API 未提供 effective default");
    expect(personaCard("writer")).toHaveTextContent("无法确认该人格是否可删除");
  });

  it("prioritizes the persona effective-default flag over an unknown list default", () => {
    const data = personaListFixture({ effective_default_known: false, effective_default: null });
    data.personas = data.personas.map((persona) => ({
      ...persona,
      effective_default: persona.name === "assistant",
    }));
    mocks.personas.mockReturnValue(personasResult(data));
    renderPage();

    expect(within(personaCard("assistant")).getByRole("button", { name: "删除 assistant" })).toBeDisabled();
    expect(personaCard("assistant")).toHaveTextContent("默认人格不能删除");
    expect(within(personaCard("writer")).getByRole("button", { name: "删除 writer" })).toBeDisabled();
    expect(personaCard("writer")).toHaveTextContent("无法确认该人格是否可删除");
  });

  it("confirms a new persona save with the exact same payload", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("save", {
        name: "tester",
        description: "测试人格",
        default: false,
        body_len: 4,
        overwrite: false,
      }))
      .mockResolvedValueOnce({ ok: true, action: "save", name: "tester", backup: null });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增人格" }));
    const editor = screen.getByRole("dialog", { name: "新增人格" });
    await user.type(within(editor).getByLabelText(/^名字/), "tester");
    await user.type(within(editor).getByLabelText(/描述/), "测试人格");
    await user.type(within(editor).getByLabelText(/正文/), "正文");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    const payload = { name: "tester", description: "测试人格", body: "正文", default: false };
    expect(mutateAsync).toHaveBeenNthCalledWith(1, { kind: "save", payload });
    const confirmation = await screen.findByRole("dialog", { name: "确认保存人格" });
    await user.click(within(confirmation).getByRole("button", { name: "确认保存" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "新增人格" })).not.toBeInTheDocument();
    });
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      kind: "save",
      payload: {
        ...payload,
        confirm_token: ["persona", "token"].join("-"),
        confirm_nonce: "persona-confirm-nonce",
      },
    });
  });

  it("loads edit detail without resetting the form when the list polls", async () => {
    const user = userEvent.setup();
    const { rerender } = renderPage();

    await user.click(within(personaCard("writer")).getByRole("button", { name: "编辑 writer" }));
    const editor = screen.getByRole("dialog", { name: "编辑人格 · writer" });
    const body = within(editor).getByLabelText(/正文/);
    expect(body).toHaveValue("你是一位谨慎的写作编辑。");
    expect(mocks.detail).toHaveBeenCalledWith("writer", expect.any(Number));

    await user.type(within(editor).getByLabelText(/描述/), " 草稿");
    mocks.personas.mockReturnValue(personasResult(personaListFixture({
      personas: [
        ...personaListFixture().personas,
        {
          name: "new",
          description: "新人格",
          default: false,
          effective_default: false,
          revision: "f".repeat(64),
          mtime: null,
        },
      ],
    })));
    rerender(<Page />);

    expect(screen.getByRole("dialog", { name: "编辑人格 · writer" })).toBeInTheDocument();
    expect(within(editor).getByLabelText(/描述/)).toHaveValue("写作与编辑人格 草稿");
  });

  it("does not render cached detail while the forced refresh is still running", async () => {
    const user = userEvent.setup();
    mocks.detail.mockReturnValue({
      data: personaDetailFixture({ body: "旧缓存正文" }),
      isPending: false,
      isFetching: true,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    const { rerender } = renderPage();

    await user.click(within(personaCard("writer")).getByRole("button", { name: "编辑 writer" }));
    expect(screen.getByLabelText("正在读取人格正文…")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("旧缓存正文")).not.toBeInTheDocument();

    mocks.detail.mockReturnValue({
      data: personaDetailFixture({ body: "最新正文" }),
      isPending: false,
      isFetching: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    rerender(<Page />);
    expect(screen.getByDisplayValue("最新正文")).toBeInTheDocument();
  });

  it("uses a fresh detail cache entry for every editor opening", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(within(personaCard("writer")).getByRole("button", { name: "编辑 writer" }));
    await user.click(screen.getByRole("button", { name: "关闭人格编辑器" }));
    await user.click(within(personaCard("writer")).getByRole("button", { name: "编辑 writer" }));

    expect(mocks.detail).toHaveBeenCalledTimes(2);
    expect(mocks.detail.mock.calls[0][1]).not.toBe(mocks.detail.mock.calls[1][1]);
  });

  it("warns that overwrite has a backup but no web restore path", async () => {
    mutateAsync.mockResolvedValueOnce(challenge("save", {
      name: "writer",
      description: "写作与编辑人格",
      default: false,
      body_len: 10,
      overwrite: true,
    }));
    const user = userEvent.setup();
    renderPage();

    await user.click(within(personaCard("writer")).getByRole("button", { name: "编辑 writer" }));
    const editor = screen.getByRole("dialog", { name: "编辑人格 · writer" });
    const body = within(editor).getByLabelText(/正文/);
    await user.type(body, " 修改");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));

    const confirmation = await screen.findByRole("dialog", { name: "确认保存人格" });
    expect(confirmation).toHaveTextContent("没有 Web 恢复入口");
    expect(confirmation).toHaveTextContent("不能在本页撤销");
  });

  it("confirms persona deletion as irreversible", async () => {
    mocks.personas.mockReturnValue(personasResult(personaListFixture({
      effective_default_known: true,
      effective_default: "assistant",
    })));
    mutateAsync
      .mockResolvedValueOnce(challenge("delete", { name: "writer" }))
      .mockResolvedValueOnce({ ok: true, action: "delete", name: "writer" });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(personaCard("writer")).getByRole("button", { name: "删除 writer" }));
    const confirmation = await screen.findByRole("dialog", { name: "删除人格" });
    expect(confirmation).toHaveTextContent("删除不可撤销");
    expect(confirmation).toHaveTextContent("没有 Web 恢复入口");
    await user.click(within(confirmation).getByRole("button", { name: "确认删除" }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      kind: "delete",
      payload: {
        name: "writer",
        confirm_token: ["persona", "token"].join("-"),
        confirm_nonce: "persona-confirm-nonce",
      },
    });
  });

  it("confirms group binding and states that it takes effect immediately", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("save", { group_id: "987654321", persona: "writer" }))
      .mockResolvedValueOnce({ ok: true, action: "save", group_id: "987654321", persona: "writer" });
    const user = userEvent.setup();
    renderPage();

    await user.type(screen.getByLabelText("群号（ASCII 数字）"), "987654321");
    await user.selectOptions(screen.getByLabelText("人格"), "writer");
    await user.click(screen.getByRole("button", { name: "保存群绑定" }));

    expect(mutateAsync).toHaveBeenNthCalledWith(1, {
      kind: "group",
      payload: { action: "save", group_id: "987654321", persona: "writer" },
    });
    const confirmation = await screen.findByRole("dialog", { name: "设置群人格" });
    expect(confirmation).toHaveTextContent("立即生效");
    expect(confirmation).toHaveTextContent("优先级最高");
    await user.click(within(confirmation).getByRole("button", { name: "确认绑定" }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      kind: "group",
      payload: {
        action: "save",
        group_id: "987654321",
        persona: "writer",
        confirm_token: ["persona", "token"].join("-"),
        confirm_nonce: "persona-confirm-nonce",
      },
    });
  });

  it("confirms clearing a group binding and explains the immediate fallback", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("delete", { group_id: "123456789" }))
      .mockResolvedValueOnce({ ok: true, action: "delete", group_id: "123456789" });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "清除群 123456789 的人格" }));
    const confirmation = await screen.findByRole("dialog", { name: "清除群人格" });
    expect(confirmation).toHaveTextContent("立即回落到用户选择或全局默认人格");
    await user.click(within(confirmation).getByRole("button", { name: "确认清除" }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
    expect(mutateAsync).toHaveBeenNthCalledWith(2, {
      kind: "group",
      payload: {
        action: "delete",
        group_id: "123456789",
        confirm_token: ["persona", "token"].join("-"),
        confirm_nonce: "persona-confirm-nonce",
      },
    });
  });

  it("does not close the editor while a save request is busy", async () => {
    let resolveChallenge: ((value: ReturnType<typeof challenge>) => void) | undefined;
    mutateAsync.mockReturnValueOnce(new Promise((resolve) => { resolveChallenge = resolve; }));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增人格" }));
    const editor = screen.getByRole("dialog", { name: "新增人格" });
    await user.type(within(editor).getByLabelText(/^名字/), "tester");
    await user.type(within(editor).getByLabelText(/正文/), "正文");
    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    await user.click(within(editor).getByRole("button", { name: "关闭人格编辑器" }));

    expect(editor).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "确认保存人格" })).not.toBeInTheDocument();
    resolveChallenge?.(challenge("save", { name: "tester" }));
    expect(await screen.findByRole("dialog", { name: "确认保存人格" })).toBeInTheDocument();
  });

  it("imports an old markdown persona file and still saves through two-phase confirmation", async () => {
    mutateAsync
      .mockResolvedValueOnce(challenge("save", { name: "imported", overwrite: false }))
      .mockResolvedValueOnce({ ok: true, action: "save", name: "imported", backup: null });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新增人格" }));
    const editor = screen.getByRole("dialog", { name: "新增人格" });
    const file = new File(
      [
        "---\nname: imported\ndescription: \"导入 \\\"人格\\\"\"\ndefault: true\n---\n\n导入正文\n第二行",
      ],
      "legacy.md",
      { type: "text/markdown" },
    );
    await user.upload(within(editor).getByLabelText("从旧版 .md 文件导入"), file);
    await waitFor(() => {
      expect(within(editor).getByLabelText(/^名字/)).toHaveValue("imported");
    });
    expect(within(editor).getByLabelText(/描述/)).toHaveValue('导入 "人格"');
    expect(within(editor).getByLabelText(/正文/)).toHaveValue("导入正文\n第二行");
    expect(within(editor).getByRole("checkbox", { name: "设为默认人格" })).toBeChecked();

    await user.click(within(editor).getByRole("button", { name: "检查并保存" }));
    expect(mutateAsync).toHaveBeenNthCalledWith(1, {
      kind: "save",
      payload: {
        name: "imported",
        description: '导入 "人格"',
        body: "导入正文\n第二行",
        default: true,
      },
    });
    const confirmation = await screen.findByRole("dialog", { name: "确认保存人格" });
    await user.click(within(confirmation).getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(2));
  });

  it("shows a clear error when importing a file with invalid frontmatter", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: "新增人格" }));
    const editor = screen.getByRole("dialog", { name: "新增人格" });
    const file = new File(["---\nname: bad name\n---\n正文"], "bad.md", {
      type: "text/markdown",
    });
    await user.upload(within(editor).getByLabelText("从旧版 .md 文件导入"), file);
    expect(await within(editor).findByText(/名字只能使用字母、数字、_ 和 -/)).toBeInTheDocument();
    expect(within(editor).getByLabelText(/^名字/)).toHaveValue("");
  });

  it("disables editor fields and the drawer while a preview/save request is pending", async () => {
    let resolveChallenge: ((value: ReturnType<typeof challenge>) => void) | undefined;
    mutateAsync.mockReturnValueOnce(new Promise((resolve) => { resolveChallenge = resolve; }));
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: "新增人格" }));
    const editor = screen.getByRole("dialog", { name: "新增人格" });
    await user.type(within(editor).getByLabelText(/^名字/), "tester");
    await user.type(within(editor).getByLabelText(/正文/), "正文");
    const save = within(editor).getByRole("button", { name: "检查并保存" });
    await user.click(save);
    expect(within(editor).getByRole("button", { name: "关闭人格编辑器" })).toBeDisabled();
    expect(within(editor).getByLabelText(/^名字/)).toBeDisabled();
    expect(within(editor).getByLabelText(/正文/)).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "正在保存…" })).toBeDisabled();
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    resolveChallenge?.(challenge("save", { name: "tester" }));
    expect(await screen.findByRole("dialog", { name: "确认保存人格" })).toBeInTheDocument();
  });

  it("keeps the editor and shows a top warning when persona list polling fails", async () => {
    const user = userEvent.setup();
    const { rerender } = renderPage();
    await user.click(within(personaCard("writer")).getByRole("button", { name: "编辑 writer" }));
    const editor = screen.getByRole("dialog", { name: "编辑人格 · writer" });
    await user.type(within(editor).getByLabelText(/描述/), " 草稿");

    mocks.personas.mockReturnValue(
      personasResult(personaListFixture(), { isError: true, error: new Error("offline") }),
    );
    rerender(<Page />);
    expect(screen.getByRole("dialog", { name: "编辑人格 · writer" })).toBeInTheDocument();
    expect(screen.getByText("自动刷新失败，当前显示上次成功读取的数据")).toBeInTheDocument();
    expect(within(editor).getByLabelText(/描述/)).toHaveValue("写作与编辑人格 草稿");
  });

  it("shows read-only partial and empty states without hiding healthy sections", () => {
    mocks.personas.mockReturnValue(personasResult(personaListFixture({
      personas: [],
      dir: null,
      write_enabled: false,
      group_personas: [],
      known_groups: [],
    })));
    renderPage();

    expect(screen.getByRole("heading", { name: "人格" })).toBeInTheDocument();
    expect(screen.getByText("写面当前关闭")).toBeInTheDocument();
    expect(screen.getByText("人格目录不可用")).toBeInTheDocument();
    expect(screen.getByText("人格状态不可用")).toBeInTheDocument();
    expect(screen.queryByText("尚未配置人格")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "新增人格" })).toBeDisabled();
  });

  it("shows loading and retryable error states", () => {
    mocks.personas.mockReturnValue(personasResult(undefined, {
      data: undefined,
      isPending: true,
    }));
    const { unmount } = renderPage();
    expect(screen.getByLabelText("正在读取人格列表…")).toBeInTheDocument();

    unmount();
    mocks.personas.mockReturnValue(personasResult(undefined, {
      data: undefined,
      isPending: false,
      isError: true,
      error: new Error("offline"),
    }));
    renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent("人格列表读取失败");
    expect(screen.getByRole("button", { name: "重新读取" })).toBeEnabled();
  });
});
