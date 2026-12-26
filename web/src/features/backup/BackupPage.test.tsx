import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { ApiError } from "../../lib/api/client";
import {
  createBackupDeleteConfirmation,
  createBackupDownloadConfirmation,
  createBackupFixture,
  createBackupItem,
  createBackupRunConfirmation,
  createBackupVerifyResult,
  createEmptyBackupFixture,
} from "./fixtures";
import { BackupPage } from "./BackupPage";
import styles from "./BackupPage.module.css";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  run: vi.fn(),
  delete: vi.fn(),
  download: vi.fn(),
  verify: vi.fn(),
  startDownload: vi.fn(),
}));

vi.mock("./queries", () => ({
  useBackupQuery: mocks.query,
  useRunBackupMutation: mocks.run,
  useDeleteBackupMutation: mocks.delete,
  useDownloadBackupMutation: mocks.download,
  useVerifyBackupMutation: mocks.verify,
}));

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return { ...actual, startBackupDownload: mocks.startDownload };
});

let refetch: ReturnType<typeof vi.fn>;
let runMock: ReturnType<typeof vi.fn>;
let deleteMock: ReturnType<typeof vi.fn>;
let downloadMock: ReturnType<typeof vi.fn>;
let verifyMock: ReturnType<typeof vi.fn>;

function renderPage() {
  return render(
    <ToastProvider>
      <BackupPage />
    </ToastProvider>,
  );
}

function mockQuery(data: ReturnType<typeof createBackupFixture> | undefined, overrides: Record<string, unknown> = {}) {
  mocks.query.mockReturnValue({
    data,
    isPending: data === undefined,
    isError: false,
    isFetching: false,
    error: null,
    refetch,
    ...overrides,
  });
}

afterEach(() => {
  Reflect.deleteProperty(navigator, "locks");
});

describe("BackupPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    refetch = vi.fn();
    runMock = vi.fn();
    deleteMock = vi.fn();
    downloadMock = vi.fn();
    verifyMock = vi.fn();
    mocks.startDownload.mockReset();
    mockQuery(createBackupFixture());
    mocks.run.mockReturnValue({ mutateAsync: runMock, isPending: false });
    mocks.delete.mockReturnValue({ mutateAsync: deleteMock, isPending: false });
    mocks.download.mockReturnValue({ mutateAsync: downloadMock, isPending: false });
    mocks.verify.mockReturnValue({ mutateAsync: verifyMock, isPending: false });
  });

  it("renders a named loading state before the first snapshot", () => {
    mockQuery(undefined);
    renderPage();

    expect(screen.getByRole("heading", { name: "备份与恢复" })).toBeInTheDocument();
    expect(screen.getByText("正在读取备份状态…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "立即备份" })).toBeDisabled();
  });

  it("renders an error state with a retry action when the first read fails", async () => {
    const user = userEvent.setup();
    mockQuery(undefined, {
      isPending: false,
      isError: true,
      error: new Error("network unavailable"),
    });
    renderPage();

    expect(screen.getByRole("alert")).toHaveTextContent("备份状态读取失败");
    await user.click(screen.getByRole("button", { name: "重新读取" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("distinguishes an empty archive list from a partial missing list", () => {
    mockQuery(createEmptyBackupFixture());
    const { rerender } = renderPage();
    expect(screen.getByText("暂无备份归档")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "清理旧归档" })).toBeDisabled();

    mockQuery(createBackupFixture({
      items: null,
      totals: null,
      errors: ["disk: PermissionError"],
    }));
    rerender(
      <ToastProvider>
        <BackupPage />
      </ToastProvider>,
    );

    expect(screen.getByText("部分备份状态不可用 · 1 项")).toBeInTheDocument();
    expect(screen.getByText("disk: PermissionError")).toBeInTheDocument();
    expect(screen.getByText("归档列表暂不可用")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "备份摘要" })).toBeInTheDocument();
  });

  it("renders archive metadata, stale-latest warning and protected latest state", () => {
    const data = createBackupFixture();
    data.latest = createBackupItem({ age_h: 36 });
    mockQuery(data);
    renderPage();

    expect(screen.getByText("最新归档已超过 30 小时")).toBeInTheDocument();
    expect(screen.getByText("最新 · 受保护")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "备份归档列表" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `校验归档 ${data.latest.name}` })).toBeEnabled();
    expect(screen.getByRole("button", { name: `下载归档 ${data.latest.name}` })).toBeEnabled();
    expect(screen.queryByRole("button", { name: `清理归档 ${data.latest.name}` })).not.toBeInTheDocument();
  });

  it("renders a zero-hour archive as less than one hour old", () => {
    const data = createBackupFixture();
    if (data.latest) data.latest.age_h = 0;
    mockQuery(data);
    renderPage();

    expect(screen.getAllByText("不足1小时").length).toBeGreaterThan(0);
  });

  it("keeps verify and download available while the write surface is closed", () => {
    const data = createBackupFixture({ write_enabled: false });
    mockQuery(data);
    renderPage();

    expect(screen.getByText("写面当前关闭")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "立即备份" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "清理旧归档" })).toBeDisabled();
    expect(screen.getByRole("button", { name: `校验归档 ${data.latest?.name}` })).toBeEnabled();
    expect(screen.getByRole("button", { name: `下载归档 ${data.latest?.name}` })).toBeEnabled();
  });

  it("starts a backup through the two-stage confirmation contract", async () => {
    const user = userEvent.setup();
    const challenge = createBackupRunConfirmation();
    runMock
      .mockResolvedValueOnce(challenge)
      .mockResolvedValueOnce({ ok: true, job: "running" });
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即备份" }));
    expect(runMock).toHaveBeenNthCalledWith(1, { signal: expect.any(AbortSignal) });

    const dialog = await screen.findByRole("dialog", { name: "确认启动备份" });
    expect(within(dialog).getByText("/srv/yunbot-backups")).toBeInTheDocument();
    expect(within(dialog).getByText("10")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认启动备份" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "确认启动备份" })).not.toBeInTheDocument();
    });
    expect(runMock).toHaveBeenNthCalledWith(2, {
      confirm: challenge,
      signal: expect.any(AbortSignal),
    });
    expect(screen.getByText("备份任务已启动，请等待状态更新。")).toBeInTheDocument();
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("cleans an old archive through a destructive two-stage confirmation", async () => {
    const user = userEvent.setup();
    const data = createBackupFixture();
    const older = data.items?.find((item) => item.name !== data.latest?.name);
    if (!older) throw new Error("fixture is missing an older archive");
    const challenge = createBackupDeleteConfirmation(older);
    deleteMock
      .mockResolvedValueOnce(challenge)
      .mockResolvedValueOnce({ ok: true, name: older.name });
    renderPage();

    await user.click(screen.getByRole("button", { name: "清理旧归档" }));
    const drawer = screen.getByRole("dialog", { name: "清理旧归档" });
    await user.click(within(drawer).getByRole("button", { name: `清理归档 ${older.name}` }));
    expect(deleteMock).toHaveBeenNthCalledWith(1, {
      name: older.name,
      signal: expect.any(AbortSignal),
    });

    const dialog = await screen.findByRole("dialog", { name: "确认永久删除备份" });
    expect(within(dialog).getByText(older.name)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "永久删除此备份" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "确认永久删除备份" })).not.toBeInTheDocument();
    });
    expect(deleteMock).toHaveBeenNthCalledWith(2, {
      name: older.name,
      confirm: challenge,
      signal: expect.any(AbortSignal),
    });
    expect(screen.getByText(`归档 ${older.name} 已删除`)).toBeInTheDocument();
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("downloads with a one-time ticket without exposing or persisting it", async () => {
    const user = userEvent.setup();
    const lockRequest = vi.fn(async (_name: string, _options: unknown, callback: () => Promise<void>) => callback());
    Object.defineProperty(navigator, "locks", { configurable: true, value: { request: lockRequest } });
    const data = createBackupFixture();
    const item = data.latest ?? createBackupItem();
    const challenge = createBackupDownloadConfirmation(item);
    const downloadUrl = "/agent-web/api/backup/download/file?download_id=abcdefghijklmnop";
    downloadMock
      .mockResolvedValueOnce(challenge)
      .mockResolvedValueOnce({
        ok: true,
        name: item.name,
        bytes: item.bytes,
        download_url: downloadUrl,
        expires_in: 90,
      });
    renderPage();

    await user.click(screen.getByRole("button", { name: `下载归档 ${item.name}` }));
    expect(downloadMock).toHaveBeenNthCalledWith(1, {
      name: item.name,
      signal: expect.any(AbortSignal),
    });
    const dialog = await screen.findByRole("dialog", { name: "确认下载备份" });
    expect(within(dialog).getByText(/90 秒内有效、一次性且绑定来源 IP/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认并下载" }));

    await waitFor(() => {
      expect(mocks.startDownload).toHaveBeenCalledWith(downloadUrl, {
        fileName: item.name,
        signal: expect.any(AbortSignal),
      });
    });
    expect(downloadMock).toHaveBeenNthCalledWith(2, {
      name: item.name,
      confirm: challenge,
      signal: expect.any(AbortSignal),
    });
    expect(lockRequest).toHaveBeenCalledWith(
      "yunbot-backup-download",
      expect.objectContaining({ mode: "exclusive" }),
      expect.any(Function),
    );
    expect(screen.queryByText(downloadUrl)).not.toBeInTheDocument();
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
  });

  it("reports a failed final download GET after the one-time ticket is issued", async () => {
    const user = userEvent.setup();
    const data = createBackupFixture();
    const item = data.latest ?? createBackupItem();
    const challenge = createBackupDownloadConfirmation(item);
    const downloadUrl = "/agent-web/api/backup/download/file?download_id=abcdefghijklmnop";
    downloadMock
      .mockResolvedValueOnce(challenge)
      .mockResolvedValueOnce({
        ok: true,
        name: item.name,
        bytes: item.bytes,
        download_url: downloadUrl,
        expires_in: 90,
      });
    mocks.startDownload.mockRejectedValueOnce(new ApiError(403, "download_ticket_invalid"));
    renderPage();

    await user.click(screen.getByRole("button", { name: `下载归档 ${item.name}` }));
    const dialog = await screen.findByRole("dialog", { name: "确认下载备份" });
    await user.click(within(dialog).getByRole("button", { name: "确认并下载" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "确认下载备份" })).not.toBeInTheDocument();
    });
    expect((await screen.findAllByText(/下载票据无效、已过期或来源不匹配/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/下载票据已使用，请重新发起下载/).length).toBeGreaterThan(0);
    expect(screen.queryByText("下载已发起；一次性票据未被保存。")).not.toBeInTheDocument();
  });

  it("does not automatically retry an uncertain confirmed write", async () => {
    const user = userEvent.setup();
    runMock
      .mockResolvedValueOnce(createBackupRunConfirmation())
      .mockRejectedValueOnce(new Error("network lost"));
    renderPage();

    await user.click(screen.getByRole("button", { name: "立即备份" }));
    const dialog = await screen.findByRole("dialog", { name: "确认启动备份" });
    await user.click(within(dialog).getByRole("button", { name: "确认启动备份" }));

    expect((await screen.findAllByText(/结果不确定，未自动重试/)).length).toBeGreaterThan(0);
    expect(runMock).toHaveBeenCalledTimes(2);
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("verifies only the selected archive and maps real checksum/status/kind enums", async () => {
    const user = userEvent.setup();
    const data = createBackupFixture();
    const item = data.latest ?? createBackupItem();
    verifyMock.mockResolvedValueOnce(createBackupVerifyResult({
      name: item.name,
      kind: "pg_dump",
      status: "ok",
      checksum: "verified",
    }));
    renderPage();

    await user.click(screen.getByRole("button", { name: `校验归档 ${item.name}` }));

    expect(await screen.findByText("校验通过")).toBeInTheDocument();
    expect(screen.getByText("SHA-256 一致（已比对 sidecar）")).toBeInTheDocument();
    expect(screen.getByText("归档类型").parentElement).toHaveTextContent("pg_dump");
    expect(screen.getByText("校验状态").parentElement).toHaveTextContent("ok · 结构校验通过");
    expect(screen.queryByText("sha256-test-checksum")).not.toBeInTheDocument();
    expect(verifyMock).toHaveBeenCalledWith({
      name: item.name,
      signal: expect.any(AbortSignal),
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("does not claim checksum verification when the sidecar is missing or unreadable", async () => {
    const user = userEvent.setup();
    const data = createBackupFixture();
    const item = data.latest ?? createBackupItem();
    verifyMock
      .mockResolvedValueOnce(createBackupVerifyResult({
        name: item.name,
        ok: true,
        kind: "jsonl",
        status: "ok",
        checksum: "missing",
      }))
      .mockResolvedValueOnce(createBackupVerifyResult({
        name: item.name,
        ok: false,
        kind: "jsonl",
        status: "unreadable",
        checksum: "unreadable",
        error: "sha256 sidecar 不可读：PermissionError",
      }))
      .mockResolvedValueOnce(createBackupVerifyResult({
        name: item.name,
        ok: false,
        kind: "jsonl",
        status: "corrupt",
        checksum: "mismatch",
        error: "sha256 校验和不符",
      }));
    renderPage();

    const verifyButton = screen.getByRole("button", { name: `校验归档 ${item.name}` });
    await user.click(verifyButton);
    expect(await screen.findByText("校验通过（未比对 SHA-256）")).toBeInTheDocument();
    expect(screen.getByText("未找到 .sha256 sidecar，未做摘要比对")).toBeInTheDocument();
    expect(screen.getByText("归档类型").parentElement).toHaveTextContent("jsonl");
    expect(screen.queryByText("SHA-256 一致（已比对 sidecar）")).not.toBeInTheDocument();

    await user.click(verifyButton);
    expect(await screen.findByText("校验失败")).toBeInTheDocument();
    expect(screen.getByText("校验文件或归档不可读，未完成 SHA-256 比对")).toBeInTheDocument();
    expect(screen.getByText("sha256 sidecar 不可读：PermissionError")).toBeInTheDocument();
    expect(screen.getByText(/· 归档不可读/)).toBeInTheDocument();

    await user.click(verifyButton);
    expect(await screen.findByText("SHA-256 不一致（文件可能被篡改或写入中断）")).toBeInTheDocument();
    expect(screen.getByText("sha256 校验和不符")).toBeInTheDocument();
    expect(screen.getByText(/· 归档已损坏/)).toBeInTheDocument();
  });

  it("invalidates a cached verification when the archive identity changes", async () => {
    const user = userEvent.setup();
    const data = createBackupFixture();
    const item = data.latest ?? createBackupItem();
    verifyMock.mockResolvedValue(createBackupVerifyResult({ name: item.name, checksum: "verified" }));
    mockQuery(data);
    const { rerender } = renderPage();

    await user.click(screen.getByRole("button", { name: `校验归档 ${item.name}` }));
    expect(await screen.findByText("校验通过")).toBeInTheDocument();
    expect(screen.getByText("SHA-256 一致（已比对 sidecar）")).toBeInTheDocument();

    const changed = createBackupFixture();
    const changedItem = changed.items?.find((candidate) => candidate.name === item.name);
    if (!changedItem) throw new Error("fixture is missing the latest archive");
    changedItem.bytes += 1;
    changedItem.mtime += 1;
    mockQuery(changed);
    rerender(
      <ToastProvider>
        <BackupPage />
      </ToastProvider>,
    );

    expect(screen.queryByText("校验通过")).not.toBeInTheDocument();
    expect(screen.queryByText("SHA-256 一致（已比对 sidecar）")).not.toBeInTheDocument();
  });

  it("freezes the confirmed download target and blocks duplicate archive actions", async () => {
    const user = userEvent.setup();
    const data = createBackupFixture();
    const item = data.latest ?? createBackupItem();
    const challenge = createBackupDownloadConfirmation(item);
    downloadMock.mockResolvedValueOnce(challenge);
    mockQuery(data);
    const { rerender } = renderPage();

    await user.click(screen.getByRole("button", { name: `下载归档 ${item.name}` }));
    const dialog = await screen.findByRole("dialog", { name: "确认下载备份" });
    expect(dialog).toHaveTextContent("勿并行下载");
    expect(screen.getByRole("button", { name: "立即备份" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "清理旧归档" })).toBeDisabled();
    expect(screen.getByRole("button", { name: `校验归档 ${item.name}` })).toBeDisabled();
    expect(screen.getByRole("button", { name: `下载归档 ${item.name}` })).toBeDisabled();

    const changed = createBackupFixture();
    const changedItem = changed.items?.find((candidate) => candidate.name === item.name);
    if (!changedItem) throw new Error("fixture is missing the latest archive");
    changedItem.bytes += 1;
    changedItem.mtime += 1;
    mockQuery(changed);
    rerender(
      <ToastProvider>
        <BackupPage />
      </ToastProvider>,
    );
    await user.click(within(dialog).getByRole("button", { name: "确认并下载" }));

    expect((await screen.findAllByText(/归档在确认期间已变化/)).length).toBeGreaterThan(0);
    expect(downloadMock).toHaveBeenCalledTimes(1);
    expect(mocks.startDownload).not.toHaveBeenCalled();
  });

  it("requires an explicit risk acknowledgement without calling a restore API", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "查看恢复风险与步骤" }));
    const dialog = screen.getByRole("dialog", { name: "恢复风险确认" });
    expect(within(dialog).getByText("当前没有 Web 恢复 API")).toBeInTheDocument();
    expect(within(dialog).getByText("数据覆盖范围")).toBeInTheDocument();
    expect(within(dialog).getByText("不可撤销与回退")).toBeInTheDocument();
    const acknowledge = within(dialog).getByRole("button", { name: "确认已知悉" });
    expect(acknowledge).toBeDisabled();

    await user.click(within(dialog).getByRole("checkbox"));
    expect(acknowledge).toBeEnabled();
    await user.click(acknowledge);

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "恢复风险确认" })).not.toBeInTheDocument();
    });
    expect(screen.getByText("已确认恢复风险；Web 不会执行恢复。")).toBeInTheDocument();
    expect(runMock).not.toHaveBeenCalled();
    expect(deleteMock).not.toHaveBeenCalled();
    expect(downloadMock).not.toHaveBeenCalled();
    expect(verifyMock).not.toHaveBeenCalled();
  });

  it("keeps archive actions in a semantic, named mobile-friendly flow", () => {
    const data = createBackupFixture();
    mockQuery(data);
    const { container } = renderPage();

    expect(container.firstElementChild).toHaveClass(styles.page);
    expect(container.querySelector(`.${styles.summaryGrid}`)).toBeInTheDocument();
    expect(container.querySelector(`.${styles.archiveList}`)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "备份归档" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `下载归档 ${data.latest?.name}` })).toBeEnabled();
    expect(screen.getByRole("button", { name: "查看恢复风险与步骤" })).toBeEnabled();
  });
});
