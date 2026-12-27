import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../../components/Toast";
import { ApiError } from "../../../lib/api/client";
import { CRON_DEFAULT_TIME_ZONE, cronDateTimeFromMs } from "./time";
import { CronPage } from "./CronPage";
import {
  cronAgentTurnDetailFixture,
  cronListFixture,
  cronPreviewFixture,
  cronReminderDetailFixture,
} from "./fixtures";
import type { CronDetail, CronListData } from "./types";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  preview: vi.fn(),
  confirm: vi.fn(),
  detail: vi.fn(),
}));

vi.mock("./queries", () => ({
  useCronQuery: mocks.query,
  useCronPreviewMutation: mocks.preview,
  useCronConfirmMutation: mocks.confirm,
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, getCronDetail: mocks.detail };
});

function cloneValue<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function cloneFixture(): CronListData {
  return cloneValue(cronListFixture);
}

function renderPage() {
  return render(
    <ToastProvider>
      <CronPage />
    </ToastProvider>,
  );
}

describe("cron page", () => {
  let previewMock: ReturnType<typeof vi.fn>;
  let confirmMock: ReturnType<typeof vi.fn>;
  let detailMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    // Keep one-time reminders in the future without freezing user-event timers.
    vi.spyOn(Date, "now").mockReturnValue(Date.UTC(2026, 11, 26));
    previewMock = vi.fn();
    confirmMock = vi.fn();
    detailMock = mocks.detail as ReturnType<typeof vi.fn>;
    detailMock.mockImplementation((kind: string): Promise<CronDetail> => Promise.resolve(
      kind === "agent_turn" ? cloneValue(cronAgentTurnDetailFixture) : cloneValue(cronReminderDetailFixture),
    ));
    mocks.query.mockReturnValue({
      data: cloneFixture(),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    mocks.preview.mockReturnValue({ mutateAsync: previewMock, isPending: false });
    mocks.confirm.mockReturnValue({ mutateAsync: confirmMock, isPending: false });
  });

  it("renders jobs, reminders, partial errors and blocks partial run", () => {
    renderPage();

    expect(screen.getByRole("heading", { name: "每日简报" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "每周复盘" })).toBeInTheDocument();
    expect(screen.getByText("示例告警：一条历史任务配置需要检查")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "提醒 #8" })).toBeInTheDocument();
    expect(screen.queryByText("记得喝水")).not.toBeInTheDocument();
    expect(screen.getByText("正文 12 字（编辑时加载详情）")).toBeInTheDocument();
    expect(screen.getByText("0 9 * * *")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "试跑 每周复盘" })).toBeDisabled();
    expect(screen.getByText(/为避免已成功的目标重复收件/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "试跑 每日简报" })).toBeEnabled();
  });

  it("shows loading, error and empty states", () => {
    mocks.query.mockReturnValueOnce({
      data: undefined,
      isPending: true,
      isError: false,
      isFetching: true,
      error: null,
      refetch: vi.fn(),
    });
    const { unmount } = renderPage();
    expect(screen.getAllByRole("status").some((node) => node.textContent?.includes("正在读取定时任务…"))).toBe(true);
    unmount();

    mocks.query.mockReturnValueOnce({
      data: undefined,
      isPending: false,
      isError: true,
      isFetching: false,
      error: new ApiError(404, "not found"),
      refetch: vi.fn(),
    });
    const errorView = renderPage();
    expect(screen.getByText(/定时任务接口不可用/)).toBeInTheDocument();
    errorView.unmount();

    mocks.query.mockReturnValueOnce({
      data: {
        jobs: [],
        reminders: [],
        errors: [],
        default_owner: "10001",
        superusers: ["10001"],
      },
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();
    expect(screen.getByText("还没有定时任务")).toBeInTheDocument();
  });

  it("confirms toggle with preview and sends the bound second stage", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "每日简报", summary: "停用", enabled: false },
    });
    confirmMock.mockResolvedValueOnce({ toggle: { ok: true, enabled: false } });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "停用 每日简报" }));
    expect(previewMock).toHaveBeenCalledWith({
      action: "toggle",
      kind: "agent_turn",
      id: "daily-brief",
      enabled: false,
      revision: "job-rev-1",
    });

    const dialog = await screen.findByRole("dialog", { name: "确认停用任务" });
    expect(within(dialog).getByText(/停用后不再自动执行/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认停用" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "确认停用任务" })).not.toBeInTheDocument();
    });
    expect(confirmMock).toHaveBeenCalledWith({
      action: "toggle",
      kind: "agent_turn",
      id: "daily-brief",
      enabled: false,
      confirm_token: "cron-token",
      confirm_nonce: "cron-nonce",
      revision: "job-rev-1",
    });
    expect(await screen.findByText("已停用：daily-brief")).toBeInTheDocument();
  });

  it("validates, previews and saves the exact same payload after confirmation", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      revision: "",
      preview: {
        ...cronPreviewFixture.preview,
        name: "晨间提醒",
        summary: "每天 09:00",
        revision: "",
      },
    });
    confirmMock.mockResolvedValueOnce({ save: { ok: true, id: "morning-reminder", kind: "agent_turn" } });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新建任务" }));
    const form = screen.getByRole("dialog", { name: "新建定时任务" });
    const submit = within(form).getByRole("button", { name: "预览并保存" });

    await user.click(submit);
    expect(within(form).getByText("任务名称不能为空")).toBeInTheDocument();
    expect(previewMock).not.toHaveBeenCalled();

    await user.type(within(form).getByLabelText("任务名称"), "晨间提醒");
    await user.type(within(form).getByLabelText("任务内容"), "提醒我整理今天的待办");
    expect(within(form).getByText(/每天 09:00 · 1 个目标/)).toBeInTheDocument();
    await user.click(submit);

    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(1));
    const sentPayload = previewMock.mock.calls[0][0];
    expect(sentPayload).toMatchObject({
      id: "",
      kind: "agent_turn",
      name: "晨间提醒",
      freq: "daily",
      time: "09:00",
      message: "提醒我整理今天的待办",
      target: "private:10001",
      targets: ["private:10001"],
      trusted: false,
      owner: "10001",
      enabled: true,
      delete_after_run: false,
    });

    const confirmDialog = await screen.findByRole("dialog", { name: "确认保存定时任务" });
    expect(within(confirmDialog).getByText("每天 09:00")).toBeInTheDocument();
    expect(within(confirmDialog).getByText(/保存本身不会立即发送消息/)).toBeInTheDocument();
    await user.click(within(confirmDialog).getByRole("button", { name: "确认保存" }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    const confirmInput = confirmMock.mock.calls[0][0];
    expect(confirmInput).toEqual({
      action: "save",
      payload: sentPayload,
      confirm_token: "cron-token",
      confirm_nonce: "cron-nonce",
      revision: "",
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "新建定时任务" })).not.toBeInTheDocument();
    });
    expect(await screen.findByText("已保存：morning-reminder")).toBeInTheDocument();
  });

  it("enforces trusted and reminder field coupling", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新建任务" }));
    const form = screen.getByRole("dialog", { name: "新建定时任务" });
    const trusted = within(form).getByLabelText("trusted（超管权限执行）");
    const enabled = within(form).getByLabelText("保存后立即启用");

    expect(enabled).toBeChecked();
    expect(enabled).toBeEnabled();
    await user.click(trusted);
    expect(enabled).not.toBeChecked();
    expect(enabled).toBeDisabled();
    expect(within(form).getByLabelText("执行身份 QQ")).toHaveValue("10001");

    await user.click(trusted);
    expect(trusted).not.toBeChecked();
    expect(enabled).toBeEnabled();
    expect(enabled).not.toBeChecked();

    await user.selectOptions(form.querySelector("select")!, "reminder");
    expect(within(form).getByLabelText("trusted（超管权限执行）")).toBeDisabled();
    expect(within(form).getByLabelText("trusted（超管权限执行）")).not.toBeChecked();
    expect(within(form).getByLabelText("保存后立即启用")).toBeChecked();
    expect(within(form).getByLabelText("保存后立即启用")).toBeDisabled();
    expect(within(form).getByLabelText("任务内容")).toHaveAttribute("maxlength", "200");
  });

  it("does not resend when a run request has an uncertain network result", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "daily-brief", summary: "试跑（真实执行）" },
    });
    confirmMock.mockRejectedValueOnce(new ApiError(0, "网络请求失败，请检查连接后重试。"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "试跑 每日简报" }));
    expect(previewMock).toHaveBeenCalledWith({
      action: "run",
      kind: "agent_turn",
      id: "daily-brief",
      revision: "job-rev-1",
    });
    const dialog = await screen.findByRole("dialog", { name: "确认试跑任务" });
    expect(within(dialog).getByText(/不代表已送达/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认试跑" }));

    expect(await screen.findByText("试跑结果不确定")).toBeInTheDocument();
    expect(screen.getByText(/已停止自动重发/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "确认试跑任务" })).not.toBeInTheDocument();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(previewMock).toHaveBeenCalledTimes(1);
  });

  it("deletes a reminder only after preview and confirmation", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      revision: "reminder-rev-1",
      preview: {
        ...cronPreviewFixture.preview,
        name: "8",
        kind: "reminder",
        summary: "删除",
        target: "private:10001",
        revision: "reminder-rev-1",
      },
    });
    confirmMock.mockResolvedValueOnce({ delete: { ok: true } });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "删除提醒 8" }));
    expect(previewMock).toHaveBeenCalledWith({ action: "delete", kind: "reminder", id: "8", revision: "reminder-rev-1" });
    const dialog = await screen.findByRole("dialog", { name: "确认删除任务" });
    expect(within(dialog).getByText(/删除后不可恢复/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认删除" }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock).toHaveBeenCalledWith({
      action: "delete",
      kind: "reminder",
      id: "8",
      confirm_token: "cron-token",
      confirm_nonce: "cron-nonce",
      revision: "reminder-rev-1",
    });
    expect(await screen.findByText("已删除：8")).toBeInTheDocument();
  });

  it("keeps the task kind fixed while editing", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    const kind = within(form).getByRole("combobox", { name: /任务类型/ });

    expect(kind).toHaveValue("agent_turn");
    expect(kind).toBeDisabled();
  });

  it("disables running trials and shows redacted target results in the backend timezone", () => {
    const data = cloneFixture();
    const job = data.jobs[0];
    job.last_status = "running";
    job.last_run = {
      status: "running",
      targets: {
        "private:10001": { status: "sending" },
        "group:20002": { status: "pending" },
      },
    };
    job.tz = null;
    job.next_run_at_ms = Date.UTC(2026, 11, 27, 1, 0, 0);
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();

    expect(screen.getByRole("button", { name: "试跑 每日简报" })).toBeDisabled();
    expect(screen.getByText(/上次运行仍在进行/)).toBeInTheDocument();
    const fallback = cronDateTimeFromMs(Date.UTC(2026, 11, 27, 1, 0, 0), null)!;
    expect(within(screen.getByRole("article", { name: "自主任务 每日简报" }))
      .getByText(`${fallback.date} ${fallback.time}（${CRON_DEFAULT_TIME_ZONE}）`)).toBeInTheDocument();
    expect(screen.getByText(`${CRON_DEFAULT_TIME_ZONE}（API 未返回，使用本地时区）`)).toBeInTheDocument();

    const summary = screen.getByRole("list", { name: "上次逐目标投递摘要" });
    expect(within(summary).getByText("private:1***1")).toBeInTheDocument();
    expect(within(summary).getByText("group:2***2")).toBeInTheDocument();
    expect(within(summary).getByText("发送中")).toBeInTheDocument();
    expect(within(summary).getByText("待执行")).toBeInTheDocument();
    expect(within(summary).queryByText("private:10001")).not.toBeInTheDocument();
    expect(within(summary).queryByText("group:20002")).not.toBeInTheDocument();
  });

  it("does not silently replace an owner omitted by the detail API", async () => {
    const detail = cloneValue(cronAgentTurnDetailFixture);
    delete detail.owner;
    detailMock.mockResolvedValueOnce(detail);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });

    expect(detailMock).toHaveBeenCalledWith("agent_turn", "daily-brief");
    expect(within(form).getByText("执行身份无法安全往返")).toBeInTheDocument();
    expect(within(form).getAllByText(/API 未返回 owner/)).toHaveLength(2);
    expect(within(form).getByLabelText("执行身份 QQ")).toBeDisabled();
    expect(within(form).getByRole("button", { name: "无法安全保存" })).toBeDisabled();
  });

  it("blocks editing a one-shot schedule when once_at_ms is omitted", async () => {
    const detail = cloneValue(cronAgentTurnDetailFixture);
    detail.delete_after_run = true;
    delete detail.once_at_ms;
    detailMock.mockResolvedValueOnce(detail);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });

    expect(within(form).getByText(/API 未返回 once_at_ms/)).toBeInTheDocument();
    expect(within(form).getByLabelText("cron 表达式")).toBeDisabled();
    expect(within(form).getByRole("button", { name: "无法安全保存" })).toBeDisabled();
  });

  it("drops the old timestamp when rescheduling in the task timezone (M5)", async () => {
    const detail = { ...cronReminderDetailFixture, tz: "UTC" };
    detailMock.mockResolvedValueOnce(detail);
    previewMock.mockResolvedValueOnce(cronPreviewFixture);
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: "编辑提醒 8" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    const time = within(form).getByLabelText("时间");
    expect(time).toHaveValue("01:00");
    fireEvent.change(time, { target: { value: "01:01" } });
    fireEvent.change(within(form).getByLabelText("日期"), { target: { value: "2033-12-27" } });
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));
    expect(previewMock.mock.calls[0][0]).not.toHaveProperty("once_at_ms");
    expect(previewMock.mock.calls[0][0]).toMatchObject({ tz: "UTC", time: "01:01", date: "2033-12-27" });
  });

  it("loads reminder detail and round-trips owner, timezone and revision", async () => {
    const detail = cloneValue(cronReminderDetailFixture);
    detail.owner = "10002";
    detailMock.mockResolvedValueOnce(detail);
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      revision: "reminder-rev-1",
      preview: {
        ...cronPreviewFixture.preview,
        kind: "reminder",
        name: "提醒",
        revision: "reminder-rev-1",
      },
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑提醒 8" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    expect(detailMock).toHaveBeenCalledWith("reminder", "8");
    expect(within(form).getByLabelText("任务内容")).toHaveValue("记得喝水");
    expect(within(form).getByLabelText("执行身份 QQ")).toHaveValue("10002");
    expect(within(form).getByLabelText("日期")).toHaveValue("2026-12-27");
    expect(within(form).getByLabelText("时间")).toHaveValue("09:00");
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));

    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(1));
    expect(previewMock.mock.calls[0][0]).toMatchObject({
      id: "8",
      kind: "reminder",
      owner: "10002",
      freq: "once",
      tz: "Asia/Shanghai",
      revision: "reminder-rev-1",
      once_at_ms: Date.UTC(2026, 11, 27, 1, 0, 0),
    });
  });

  it("preserves a returned once_at_ms, timezone and revision in the edit payload", async () => {
    const detail = cloneValue(cronAgentTurnDetailFixture);
    detail.delete_after_run = true;
    detail.once_at_ms = Date.UTC(2026, 11, 27, 1, 0, 0);
    detailMock.mockResolvedValueOnce(detail);
    previewMock.mockResolvedValueOnce(cronPreviewFixture);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));

    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(1));
    expect(previewMock.mock.calls[0][0]).toMatchObject({
      id: "daily-brief",
      kind: "agent_turn",
      delete_after_run: true,
      once_at_ms: Date.UTC(2026, 11, 27, 1, 0, 0),
      tz: "Asia/Shanghai",
      revision: "job-rev-1",
    });
  });

  it("drops the old once_at_ms when editing a custom one-shot schedule", async () => {
    const detail = cloneValue(cronAgentTurnDetailFixture);
    detail.delete_after_run = true;
    detail.once_at_ms = Date.UTC(2026, 11, 27, 1, 0, 0);
    detailMock.mockResolvedValueOnce(detail);
    previewMock.mockResolvedValueOnce(cronPreviewFixture);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    fireEvent.change(within(form).getByLabelText("cron 表达式"), {
      target: { value: "0 10 * * *" },
    });
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));

    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(1));
    expect(previewMock.mock.calls[0][0]).not.toHaveProperty("once_at_ms");
    expect(previewMock.mock.calls[0][0]).toMatchObject({
      cron: "0 10 * * *",
      delete_after_run: true,
    });
  });

  it("loads edit bodies from detail instead of list metadata", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(screen.queryByText("汇总今天的日程与待办。")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });

    expect(detailMock).toHaveBeenCalledWith("agent_turn", "daily-brief");
    expect(within(form).getByLabelText("任务内容")).toHaveValue("汇总今天的日程与待办。");
    expect(within(form).getByText(/revision job-rev-1/)).toBeInTheDocument();
  });

  it("keeps redacted reminder params omitted by default and supports clear/replace", async () => {
    detailMock.mockResolvedValueOnce({
      ...cloneValue(cronReminderDetailFixture),
      params: { nested: { api_key: "[redacted]" } },
    });
    const reminderPreview = {
      ...cronPreviewFixture,
      revision: "reminder-rev-1",
      preview: {
        ...cronPreviewFixture.preview,
        kind: "reminder",
        name: "提醒",
        revision: "reminder-rev-1",
      },
    };
    previewMock.mockResolvedValue(reminderPreview);
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑提醒 8" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });

    expect(within(form).getByText("提醒参数含脱敏凭据")).toBeInTheDocument();
    expect(within(form).getAllByText(/nested\.api_key/).length).toBeGreaterThan(0);
    expect(within(form).getByRole("button", { name: "预览并保存" })).toBeEnabled();

    const mode = within(form).getByLabelText("提醒参数（params）");
    expect(mode).toHaveValue("keep");
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));
    await waitFor(() => expect(previewMock).toHaveBeenCalled());
    expect(previewMock.mock.calls[0][0]).not.toHaveProperty("params");
    let confirm = await screen.findByRole("dialog", { name: "确认保存定时任务" });
    await user.click(within(confirm).getByRole("button", { name: "取消" }));

    await user.selectOptions(mode, "clear");
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));
    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(2));
    expect(previewMock.mock.calls[1][0].params).toEqual({});
    confirm = await screen.findByRole("dialog", { name: "确认保存定时任务" });
    await user.click(within(confirm).getByRole("button", { name: "取消" }));

    await user.selectOptions(mode, "replace");
    fireEvent.change(within(form).getByLabelText("提醒参数 JSON"), {
      target: { value: '{"note":"new"}' },
    });
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));
    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(3));
    expect(previewMock.mock.calls[2][0].params).toEqual({ note: "new" });
  });

  it("closes stale confirmations and surfaces job_running without resending", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "daily-brief", summary: "试跑（真实执行）" },
    });
    confirmMock.mockRejectedValueOnce(new ApiError(409, "stale_revision"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "试跑 每日简报" }));
    const dialog = await screen.findByRole("dialog", { name: "确认试跑任务" });
    await user.click(within(dialog).getByRole("button", { name: "确认试跑" }));

    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.getAllByText(/任务已被其他会话修改/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("dialog", { name: "确认试跑任务" })).not.toBeInTheDocument();
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ revision: "job-rev-1" }));
  });

  it("maps job_running to a disabled local run state", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "daily-brief", summary: "试跑（真实执行）" },
    });
    confirmMock.mockRejectedValueOnce(new ApiError(409, "job_running"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "试跑 每日简报" }));
    const dialog = await screen.findByRole("dialog", { name: "确认试跑任务" });
    await user.click(within(dialog).getByRole("button", { name: "确认试跑" }));

    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.getAllByText(/任务正在运行，不能重复试跑/).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "试跑 每日简报" })).toBeDisabled();
    expect(confirmMock).toHaveBeenCalledTimes(1);
  });

  it("does not open duplicate run confirmations or submit one twice", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "daily-brief", summary: "试跑（真实执行）" },
    });
    let resolveConfirm: (value: unknown) => void = () => undefined;
    confirmMock.mockReturnValueOnce(new Promise((resolve) => {
      resolveConfirm = resolve;
    }));
    const user = userEvent.setup();
    renderPage();

    const runButton = screen.getByRole("button", { name: "试跑 每日简报" });
    await user.click(runButton);
    const dialog = await screen.findByRole("dialog", { name: "确认试跑任务" });
    expect(runButton).toBeDisabled();
    fireEvent.click(runButton);
    expect(previewMock).toHaveBeenCalledTimes(1);

    const confirmButton = within(dialog).getByRole("button", { name: "确认试跑" });
    await act(async () => {
      confirmButton.click();
      confirmButton.click();
    });
    expect(confirmMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveConfirm({ run: { ok: true, message: "试跑已发起：daily-brief" } });
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "确认试跑任务" })).not.toBeInTheDocument();
    });
  });

  it("guards dirty edits when closing the form", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    const nameInput = within(form).getByLabelText("任务名称");
    expect(nameInput).toHaveValue("每日简报");
    await user.type(nameInput, "（改）");

    await user.click(within(form).getByRole("button", { name: "关闭任务表单" }));
    let discard = await screen.findByRole("dialog", { name: "放弃未保存的修改" });
    await user.click(within(discard).getByRole("button", { name: "取消" }));
    expect(screen.getByRole("dialog", { name: "编辑定时任务" })).toBeInTheDocument();

    await user.click(within(form).getByRole("button", { name: "关闭任务表单" }));
    discard = await screen.findByRole("dialog", { name: "放弃未保存的修改" });
    await user.click(within(discard).getByRole("button", { name: "放弃修改" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "编辑定时任务" })).not.toBeInTheDocument();
    });
  });
  it("clears local uncertain after a server refresh returns terminal status (M30)", async () => {
    const data = cloneFixture();
    data.jobs[0].last_status = "ok";
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "daily-brief", summary: "试跑（真实执行）" },
    });
    confirmMock.mockRejectedValueOnce(new ApiError(0, "网络请求失败"));
    const user = userEvent.setup();
    const view = renderPage();

    await user.click(screen.getByRole("button", { name: "试跑 每日简报" }));
    const dialog = await screen.findByRole("dialog", { name: "确认试跑任务" });
    await user.click(within(dialog).getByRole("button", { name: "确认试跑" }));
    expect(await screen.findByText("试跑结果不确定")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "试跑 每日简报" })).toBeDisabled();

    mocks.query.mockReturnValue({
      data: cloneFixture(),
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    view.rerender(
      <ToastProvider>
        <CronPage />
      </ToastProvider>,
    );
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "试跑 每日简报" })).toBeEnabled();
    });
  });

  it("unlocks run after a stale confirmation so a fresh click works (M31)", async () => {
    const previewResult = {
      ...cronPreviewFixture,
      preview: { ...cronPreviewFixture.preview, name: "daily-brief", summary: "试跑（真实执行）" },
    };
    previewMock
      .mockResolvedValueOnce(previewResult)
      .mockResolvedValueOnce(previewResult);
    confirmMock.mockRejectedValueOnce(new ApiError(409, "stale_revision"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "试跑 每日简报" }));
    const dialog = await screen.findByRole("dialog", { name: "确认试跑任务" });
    await user.click(within(dialog).getByRole("button", { name: "确认试跑" }));
    expect(await screen.findByText("操作未完成")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "确认试跑任务" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "试跑 每日简报" }));
    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("dialog", { name: "确认试跑任务" })).toBeInTheDocument();
  });

  it("keeps the editor draft when background polling fails (M78)", async () => {
    const user = userEvent.setup();
    const view = renderPage();
    await user.click(screen.getByRole("button", { name: "编辑 每日简报" }));
    const form = await screen.findByRole("dialog", { name: "编辑定时任务" });
    const nameInput = within(form).getByLabelText("任务名称");
    await user.type(nameInput, "（草稿）");

    mocks.query.mockReturnValue({
      data: cloneFixture(),
      isPending: false,
      isError: true,
      isFetching: false,
      error: new ApiError(500, "临时失败"),
      refetch: vi.fn(),
    });
    view.rerender(
      <ToastProvider>
        <CronPage />
      </ToastProvider>,
    );
    expect(await screen.findByText("自动刷新失败")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "编辑定时任务" })).toBeInTheDocument();
    expect(within(form).getByLabelText("任务名称")).toHaveValue("每日简报（草稿）");
  });

  it("disables form fields and prevents duplicate submission while preview is pending (M77/M79)", async () => {
    let resolvePreview: (value: unknown) => void = () => undefined;
    previewMock.mockReturnValueOnce(new Promise((resolve) => {
      resolvePreview = resolve;
    }));
    confirmMock.mockResolvedValueOnce({ save: { ok: true, id: "daily-brief", kind: "agent_turn" } });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "新建任务" }));
    const form = await screen.findByRole("dialog", { name: "新建定时任务" });
    await user.type(within(form).getByLabelText("任务名称"), "晨间提醒");
    await user.type(within(form).getByLabelText("任务内容"), "提醒我整理今天的待办");
    const submit = within(form).getByRole("button", { name: "预览并保存" });
    fireEvent.click(submit);
    fireEvent.click(submit);

    expect(previewMock).toHaveBeenCalledTimes(1);
    expect(within(form).getByLabelText("任务名称")).toBeDisabled();
    expect(within(form).getByRole("button", { name: "关闭任务表单" })).toBeDisabled();

    resolvePreview(cronPreviewFixture);
    expect(await screen.findByRole("dialog", { name: "确认保存定时任务" })).toBeInTheDocument();
  });

  it("formats reminder times using the reminder timezone (M32)", () => {
    const data = cloneFixture();
    data.reminders[0].tz = "America/New_York";
    data.reminders[0].next_run = Date.UTC(2026, 11, 27, 14, 0, 0) / 1000;
    mocks.query.mockReturnValue({
      data,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    });
    renderPage();
    expect(screen.getByText("2026-12-27 09:00（America/New_York）")).toBeInTheDocument();
  });

  it("uses preview tz in the confirmation and header code from navigation metadata", async () => {
    previewMock.mockResolvedValueOnce({
      ...cronPreviewFixture,
      preview: {
        ...cronPreviewFixture.preview,
        tz: "America/New_York",
        next_run_text: "12-27 09:00",
      },
    });
    const user = userEvent.setup();
    renderPage();
    expect(screen.getByText("BETA / 07")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "新建任务" }));
    const form = await screen.findByRole("dialog", { name: "新建定时任务" });
    await user.type(within(form).getByLabelText("任务名称"), "晨间提醒");
    await user.type(within(form).getByLabelText("任务内容"), "正文");
    await user.click(within(form).getByRole("button", { name: "预览并保存" }));
    const dialog = await screen.findByRole("dialog", { name: "确认保存定时任务" });
    expect(within(dialog).getByText(/America\/New_York/)).toBeInTheDocument();
  });

});
