import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../../components/Toast";
import { ApiError } from "../../../lib/api/client";
import { collectNudgeConfig, createNudgeFormValues } from "./NudgeForm";
import { NudgePage } from "./NudgePage";
import {
  nudgeRunPreviewFixture,
  nudgeSavePreviewFixture,
  nudgeStateFixture,
} from "./fixtures";
import type { NudgeListData } from "./types";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  save: vi.fn(),
  run: vi.fn(),
}));

vi.mock("./queries", () => ({
  useNudgeQuery: mocks.query,
  useNudgeSaveMutation: mocks.save,
  useNudgeRunMutation: mocks.run,
}));

function cloneFixture(): NudgeListData {
  return JSON.parse(JSON.stringify(nudgeStateFixture)) as NudgeListData;
}

function page() {
  return (
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={["/automation/nudge"]}>
        <NudgePage />
      </MemoryRouter>
    </ToastProvider>
  );
}

function renderPage() {
  return render(page());
}

async function openConfigForm(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getAllByRole("button", { name: "编辑配置" })[0]);
  return screen.getByRole("dialog", { name: "编辑主动联系配置" });
}

describe("nudge page", () => {
  let saveMock: ReturnType<typeof vi.fn>;
  let runMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    saveMock = vi.fn();
    runMock = vi.fn();
    mocks.query.mockReturnValue({
      data: cloneFixture(),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    mocks.save.mockReturnValue({ mutateAsync: saveMock, isPending: false });
    mocks.run.mockReturnValue({ mutateAsync: runMock, isPending: false });
  });

  it("renders config summary, targets, hotspot and events states", () => {
    renderPage();

    expect(screen.getByRole("link", { name: "主动联系配置" })).toHaveAttribute(
      "href",
      "/settings?cluster=nudge",
    );
    const status = screen.getByRole("region", { name: "主动联系状态" });
    expect(status).toHaveTextContent("运行中");
    expect(status).toHaveTextContent("23:00–08:00");
    expect(status).toHaveTextContent("普通 2 / 总 4");
    expect(screen.getByRole("article", { name: "目标 private:10001" })).toHaveTextContent("静默时段");
    expect(screen.getByRole("article", { name: "目标 private:10002" })).toHaveTextContent("等你先开口");
    expect(screen.getByRole("article", { name: "目标 private:10002" })).toHaveTextContent("连续未回复已达上限");
    expect(screen.getByRole("article", { name: "热点状态" })).toHaveTextContent("2026-W52");
    expect(screen.getByRole("article", { name: "记忆事件" })).toHaveTextContent("followup");
    expect(screen.getByText("已问 1 次")).toBeInTheDocument();
  });

  it("shows each event target and keeps event identity when order changes", () => {
    const data = cloneFixture();
    data.events = [
      { kind: "followup", target: "private:10001", at: 1798246800, next_trigger: 1798250000 },
      { kind: "followup", target: "private:10002", at: 1798246800, next_trigger: 1798250000 },
    ];
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    const { rerender } = renderPage();
    const firstEvent = screen.getByText("目标 private:10001").closest("li");
    expect(firstEvent).not.toBeNull();
    expect(screen.getByText("目标 private:10002")).toBeInTheDocument();

    data.events.reverse();
    rerender(page());

    expect(screen.getByText("目标 private:10001").closest("li")).toBe(firstEvent);
  });

  it("shows disabled hotspot and empty events messages", () => {
    const data = cloneFixture();
    data.config.hot_topics = false;
    data.hotspot = { enabled: false };
    data.events = [];
    mocks.query.mockReturnValueOnce({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    expect(screen.getByText("未开启（hot_topics=false）")).toBeInTheDocument();
    expect(screen.getByText("没有待问的事件")).toBeInTheDocument();
  });

  it("shows loading and error states", () => {
    mocks.query.mockReturnValueOnce({
      data: undefined,
      isPending: true,
      isError: false,
      isFetching: true,
      error: null,
      refetch: vi.fn(),
    });
    const { unmount } = renderPage();
    expect(screen.getAllByRole("status").some((node) => node.textContent?.includes("正在读取主动联系状态…"))).toBe(true);
    unmount();

    mocks.query.mockReturnValueOnce({
      data: undefined,
      isPending: false,
      isError: true,
      isFetching: false,
      error: new ApiError(404, "not found"),
      refetch: vi.fn(),
    });
    renderPage();
    expect(screen.getByText(/主动联系接口不可用/)).toBeInTheDocument();
  });

  it("explains unavailable service and disables manual trials", () => {
    const data = cloneFixture();
    data.available = false;
    mocks.query.mockReturnValueOnce({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    expect(screen.getByText(/启动时目标列表为空，服务未注册/)).toBeInTheDocument();
    expect(screen.getByText(/重启一次 bot 才会注册/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "立即试发一条" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "试发告别" })).toBeDisabled();
    expect(screen.getByText("服务未注册，暂不可试发")).toBeInTheDocument();
  });

  it("validates numeric, target, pair and list constraints explicitly", async () => {
    const user = userEvent.setup();
    renderPage();
    const form = await openConfigForm(user);
    const submit = within(form).getByRole("button", { name: "预览并保存" });

    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "0");
    await user.click(submit);
    expect(within(form).getByText("正文字数上限应为 10–500 的整数")).toBeInTheDocument();
    expect(saveMock).not.toHaveBeenCalled();

    await user.clear(maxChars);
    await user.type(maxChars, "120");
    const targets = within(form).getByLabelText("目标（private:QQ，每行一个）");
    await user.clear(targets);
    await user.type(targets, "group:12345");
    await user.click(submit);
    expect(within(form).getByText(/目标（private:QQ，每行一个）格式错误/)).toBeInTheDocument();
    expect(saveMock).not.toHaveBeenCalled();

    await user.clear(targets);
    await user.type(targets, "private:10001");
    const candidate = within(form).getByLabelText("候选分数线");
    await user.clear(candidate);
    await user.type(candidate, "9");
    await user.click(submit);
    expect(within(form).getByText("候选分数线不能高于爆点分数线")).toBeInTheDocument();
    expect(saveMock).not.toHaveBeenCalled();
  }, 15000);

  it("blocks a stale open form from saving old values with a new revision", async () => {
    const data = cloneFixture();
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    const user = userEvent.setup();
    const { rerender } = renderPage();
    const form = await openConfigForm(user);
    const submit = within(form).getByRole("button", { name: "预览并保存" });

    data.revision = "nudge-rev-2";
    rerender(page());

    expect(within(form).getByText("配置版本已变化，请关闭并重新打开表单后再保存。")).toBeInTheDocument();
    expect(submit).toBeDisabled();
    await user.click(submit);
    expect(saveMock).not.toHaveBeenCalled();
  });

  it("rejects invalid float, time and list values in the config collector", () => {
    const base = createNudgeFormValues(nudgeStateFixture.config);
    expect(() => collectNudgeConfig({ ...base, hot_tech_weight: "1.5" })).toThrow(/0–1/);
    expect(() => collectNudgeConfig({ ...base, quiet_start: "25:00" })).toThrow(/HH:MM/);
    expect(() =>
      collectNudgeConfig({ ...base, hot_tech_queries: Array.from({ length: 21 }, () => "x").join("\n") }),
    ).toThrow(/最多 20 项/);
    expect(() => collectNudgeConfig({ ...base, event_words: "这是一个超过十二个字的事件词" })).toThrow(/每项最多 12 字/);
  });

  it("previews then saves with the bound config and shows the backup", async () => {
    saveMock
      .mockResolvedValueOnce({
        ...nudgeSavePreviewFixture,
        preview: { ...nudgeSavePreviewFixture.preview, max_chars: 150 },
      })
      .mockResolvedValueOnce({ ok: true, backup: "nudge-20261226-120000.json" });
    const user = userEvent.setup();
    renderPage();
    const form = await openConfigForm(user);

    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "150");
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));

    await waitFor(() => expect(saveMock).toHaveBeenCalledTimes(1));
    const firstInput = saveMock.mock.calls[0][0];
    // M24：前端只提交用户实际修改的字段
    expect(firstInput.config).toEqual({ max_chars: 150 });
    expect(firstInput.revision).toBe("nudge-rev-1");

    const dialog = await screen.findByRole("dialog", { name: "确认写入主动联系配置" });
    expect(within(dialog).getByText("23:00-08:00")).toBeInTheDocument();
    expect(within(dialog).getByText("private:10001")).toBeInTheDocument();
    expect(within(dialog).getByText("150 字")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认保存" }));

    await waitFor(() => expect(saveMock).toHaveBeenCalledTimes(2));
    expect(saveMock).toHaveBeenNthCalledWith(2, {
      config: firstInput.config,
      confirm_token: "nudge-token",
      confirm_nonce: "nudge-nonce",
      revision: "nudge-rev-1",
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "编辑主动联系配置" })).not.toBeInTheDocument();
    });
    expect(screen.getByText("配置已保存")).toBeInTheDocument();
    expect(screen.getByText(/旧配置已备份为 nudge-20261226-120000\.json/)).toBeInTheDocument();
    expect(await screen.findByText("已保存（旧配置已备份 nudge-20261226-120000.json）")).toBeInTheDocument();
  });

  it("runs manual trial with confirmation and surfaces uncertain results without resending", async () => {
    runMock
      .mockResolvedValueOnce(nudgeRunPreviewFixture)
      .mockResolvedValueOnce({ ok: true, result: "结果不确定，未重发" });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));
    expect(runMock).toHaveBeenNthCalledWith(1, {
      kind: "normal",
      target: "private:10001",
      revision: "nudge-rev-1",
    });
    const dialog = await screen.findByRole("dialog", { name: "确认立即试发一条" });
    expect(within(dialog).getByText(/忽略静默\/晚睡\/活跃保护/)).toBeInTheDocument();
    expect(within(dialog).getByText(/不会自动重发/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认发送" }));

    await waitFor(() => expect(runMock).toHaveBeenCalledTimes(2));
    expect(runMock).toHaveBeenNthCalledWith(2, {
      kind: "normal",
      target: "private:10001",
      revision: "nudge-rev-1",
      confirm_token: "run-token",
      confirm_nonce: "run-nonce",
    });
    expect(await screen.findByText("投递结果不确定")).toBeInTheDocument();
    expect(screen.getByText(/服务端返回：结果不确定，未重发/)).toBeInTheDocument();
    expect(screen.getByText("结果不确定，未重发")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "确认立即试发一条" })).not.toBeInTheDocument();
    expect(runMock).toHaveBeenCalledTimes(2);
  });

  it("distinguishes a scheduled retry from an uncertain delivery", async () => {
    runMock
      .mockResolvedValueOnce(nudgeRunPreviewFixture)
      .mockResolvedValueOnce({ ok: true, result: "retry_scheduled（已安排重试）" });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));
    const dialog = await screen.findByRole("dialog", { name: "确认立即试发一条" });
    await user.click(within(dialog).getByRole("button", { name: "确认发送" }));

    expect(await screen.findByText("投递失败，已安排重试")).toBeInTheDocument();
    expect(screen.getByText(/服务端已确认本次投递失败/)).toBeInTheDocument();
    expect(screen.getByText(/这不是结果不确定/)).toBeInTheDocument();
    expect(screen.queryByText("投递结果不确定")).not.toBeInTheDocument();
    expect(runMock).toHaveBeenCalledTimes(2);
  });

  it("freezes the run target and blocks target edits and duplicate confirmation", async () => {
    const data = cloneFixture();
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    runMock.mockResolvedValueOnce(nudgeRunPreviewFixture);
    const user = userEvent.setup();
    const { rerender } = renderPage();
    const form = await openConfigForm(user);
    const targetsInput = within(form).getByLabelText("目标（private:QQ，每行一个）");
    const saveButton = within(form).getByRole("button", { name: "预览并保存" });
    const runButton = screen.getByRole("button", { name: "立即试发一条" });

    await user.click(runButton);
    const dialog = await screen.findByRole("dialog", { name: "确认立即试发一条" });
    expect(within(dialog).getByText("private:10001")).toBeInTheDocument();
    expect(targetsInput).toBeDisabled();
    expect(saveButton).toBeDisabled();
    expect(runButton).toBeDisabled();
    fireEvent.click(runButton);
    expect(runMock).toHaveBeenCalledTimes(1);

    data.config.targets[0] = "private:10002";
    data.revision = "nudge-rev-2";
    rerender(page());

    expect(within(dialog).getByText("private:10001")).toBeInTheDocument();
    expect(within(dialog).queryByText("private:10002")).not.toBeInTheDocument();
    expect(within(dialog).getByText(/目标或版本已变化/)).toBeInTheDocument();
    expect(within(dialog).getByText("nudge-rev-1")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "取消并重新发起" }));
    expect(screen.queryByRole("dialog", { name: "确认立即试发一条" })).not.toBeInTheDocument();
    expect(runMock).toHaveBeenCalledTimes(1);
  });

  it("closes a stale save confirmation and asks for a fresh config", async () => {
    saveMock
      .mockResolvedValueOnce(nudgeSavePreviewFixture)
      .mockRejectedValueOnce(new ApiError(409, "stale_revision"));
    const user = userEvent.setup();
    renderPage();
    const form = await openConfigForm(user);

    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "130");
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));
    const dialog = await screen.findByRole("dialog", { name: "确认写入主动联系配置" });
    await user.click(within(dialog).getByRole("button", { name: "确认保存" }));

    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.getAllByText(/配置已被其他会话修改/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("dialog", { name: "确认写入主动联系配置" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "编辑主动联系配置" })).not.toBeInTheDocument();
    expect(saveMock).toHaveBeenCalledTimes(2);
  });

  it("rejects a run preview whose frozen revision no longer matches", async () => {
    const data = cloneFixture();
    data.revision = "nudge-rev-2";
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    runMock.mockResolvedValueOnce(nudgeRunPreviewFixture);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));

    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.getAllByText(/配置已被其他会话修改/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("dialog", { name: "确认立即试发一条" })).not.toBeInTheDocument();
    expect(runMock).toHaveBeenCalledTimes(1);
  });

  it("treats a network failure on run confirmation as uncertain and stops", async () => {
    runMock
      .mockResolvedValueOnce(nudgeRunPreviewFixture)
      .mockRejectedValueOnce(new ApiError(0, "网络请求失败，请检查连接后重试。"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));
    const dialog = await screen.findByRole("dialog", { name: "确认立即试发一条" });
    await user.click(within(dialog).getByRole("button", { name: "确认发送" }));

    expect(await screen.findByText("试发结果不确定")).toBeInTheDocument();
    expect(screen.getByText(/已停止自动重发/)).toBeInTheDocument();
    expect(runMock).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("dialog", { name: "确认立即试发一条" })).not.toBeInTheDocument();
  });

  it("supports goodbye trial with its own confirmation copy", async () => {
    runMock
      .mockResolvedValueOnce({
        ...nudgeRunPreviewFixture,
        confirm_token: "bye-token",
        confirm_nonce: "bye-nonce",
        preview: { kind: "goodbye", target: "private:10001", revision: "nudge-rev-1" },
      })
      .mockResolvedValueOnce({ ok: true, result: "已发送（告别）" });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "试发告别" }));
    const dialog = await screen.findByRole("dialog", { name: "确认试发告别" });
    expect(within(dialog).getByText(/告别私聊消息/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认发送告别" }));

    await waitFor(() => expect(runMock).toHaveBeenCalledTimes(2));
    expect(runMock).toHaveBeenNthCalledWith(2, {
      kind: "goodbye",
      target: "private:10001",
      revision: "nudge-rev-1",
      confirm_token: "bye-token",
      confirm_nonce: "bye-nonce",
    });
    expect(await screen.findByText("试发已发送")).toBeInTheDocument();
  });

  it("guards dirty config edits when closing the form", async () => {
    const user = userEvent.setup();
    renderPage();
    const form = await openConfigForm(user);

    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "130");
    await user.click(within(form).getByRole("button", { name: "关闭配置表单" }));

    let discard = await screen.findByRole("dialog", { name: "放弃未保存的修改" });
    await user.click(within(discard).getByRole("button", { name: "取消" }));
    expect(screen.getByRole("dialog", { name: "编辑主动联系配置" })).toBeInTheDocument();

    await user.click(within(form).getByRole("button", { name: "关闭配置表单" }));
    discard = await screen.findByRole("dialog", { name: "放弃未保存的修改" });
    await user.click(within(discard).getByRole("button", { name: "放弃修改" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "编辑主动联系配置" })).not.toBeInTheDocument();
    });
  });
  it("disables trial buttons after an uncertain confirmation until explicitly cleared (M25)", async () => {
    runMock
      .mockResolvedValueOnce(nudgeRunPreviewFixture)
      .mockRejectedValueOnce(new ApiError(0, "网络请求失败"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));
    const dialog = await screen.findByRole("dialog", { name: "确认立即试发一条" });
    await user.click(within(dialog).getByRole("button", { name: "确认发送" }));

    expect(await screen.findByText("试发结果不确定，已禁用试发")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "立即试发一条" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "试发告别" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "我已核对，刷新并解除试发禁用" }));
    expect(screen.getByRole("button", { name: "立即试发一条" })).toBeEnabled();
  });

  it("unlocks run and save after stale/target_changed confirmation (M31)", async () => {
    runMock
      .mockResolvedValueOnce(nudgeRunPreviewFixture)
      .mockRejectedValueOnce(new ApiError(409, "stale_revision"))
      .mockResolvedValueOnce(nudgeRunPreviewFixture);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));
    const dialog = await screen.findByRole("dialog", { name: "确认立即试发一条" });
    await user.click(within(dialog).getByRole("button", { name: "确认发送" }));
    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "确认立即试发一条" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "立即试发一条" }));
    await waitFor(() => expect(runMock).toHaveBeenCalledTimes(3));
    expect(await screen.findByRole("dialog", { name: "确认立即试发一条" })).toBeInTheDocument();
    await user.click(within(await screen.findByRole("dialog", { name: "确认立即试发一条" })).getByRole("button", { name: "取消" }));
    const form = await openConfigForm(user);
    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "130");
    expect(within(form).getByRole("button", { name: "预览并保存" })).toBeEnabled();
  });

  it("keeps the config draft when background polling fails (M78)", async () => {
    const user = userEvent.setup();
    const view = renderPage();
    const form = await openConfigForm(user);
    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "130");

    mocks.query.mockReturnValue({
      data: cloneFixture(),
      isPending: false,
      isError: true,
      isFetching: false,
      error: new ApiError(500, "临时失败"),
      refetch: vi.fn(),
    });
    view.rerender(page());
    expect(await screen.findByText("自动刷新失败")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "编辑主动联系配置" })).toBeInTheDocument();
    expect(within(form).getByLabelText("正文字数上限")).toHaveValue("130");
  });

  it("disables fields and close while save preview is pending and prevents double submit (M77/M79)", async () => {
    let resolveSave: (value: unknown) => void = () => undefined;
    saveMock.mockReturnValueOnce(new Promise((resolve) => {
      resolveSave = resolve;
    }));
    const user = userEvent.setup();
    renderPage();
    const form = await openConfigForm(user);
    const maxChars = within(form).getByLabelText("正文字数上限");
    await user.clear(maxChars);
    await user.type(maxChars, "130");
    const submit = within(form).getByRole("button", { name: "预览并保存" });
    fireEvent.click(submit);
    fireEvent.click(submit);

    expect(saveMock).toHaveBeenCalledTimes(1);
    expect(within(form).getByLabelText("正文字数上限")).toBeDisabled();
    expect(within(form).getByRole("button", { name: "关闭配置表单" })).toBeDisabled();
    resolveSave(nudgeSavePreviewFixture);
    expect(await screen.findByRole("dialog", { name: "确认写入主动联系配置" })).toBeInTheDocument();
  });

  it("exposes header code 08 and env override notice", () => {
    const data = cloneFixture();
    data.env_overrides = ["enabled", "tick_seconds"];
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();
    expect(screen.getByText("BETA / 08")).toBeInTheDocument();
    expect(screen.getByText(/环境变量正在覆盖|被环境变量覆盖/)).toBeInTheDocument();
  });

});
