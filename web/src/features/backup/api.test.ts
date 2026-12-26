import { afterEach, describe, expect, it, vi } from "vitest";
import {
  backupErrorMessage,
  getBackup,
  requestBackupDownload,
  startBackupDownload,
} from "./api";
import { createBackupFixture } from "./fixtures";
import { ApiError } from "../../lib/api/client";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("backup api", () => {
  it("uses the existing API client with Bearer session and AbortSignal", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(createBackupFixture()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    sessionStorage.setItem("agent_web_token", "test-session-value");
    const controller = new AbortController();

    await getBackup(controller.signal);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/agent-web/api/backup");
    expect(init.signal).toBeInstanceOf(AbortSignal);
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer test-session-value");
    expect(new Headers(init.headers).get("Accept")).toBe("application/json");
  });

  it("posts download confirmation fields without putting them in the URL", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    sessionStorage.setItem("agent_web_token", "test-session-value");
    const controller = new AbortController();

    await requestBackupDownload(
      {
        name: "backup-test.tar.gz",
        confirm_token: ["test", "confirm", "token"].join("-"),
        confirm_nonce: "test-download-nonce",
      },
      controller.signal,
    );

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/agent-web/api/backup/download");
    expect(init.signal).toBeInstanceOf(AbortSignal);
    expect(JSON.parse(String(init.body))).toEqual({
      name: "backup-test.tar.gz",
      confirm_token: ["test", "confirm", "token"].join("-"),
      confirm_nonce: "test-download-nonce",
    });
  });

  it("fetches the cookie-authenticated file, detects failures and saves a blob", async () => {
    const clicked: HTMLAnchorElement[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this);
    });
    const blob = new Blob(["backup-bytes"], { type: "application/gzip" });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({
        "Content-Type": "application/gzip",
        "Content-Disposition": 'attachment; filename="backup.tar.gz"',
      }),
      blob: async () => blob,
    });
    vi.stubGlobal("fetch", fetchMock);
    const createObjectURL = vi.fn(() => "blob:backup-download");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: createObjectURL,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: revokeObjectURL,
    });
    const originalUrl = window.location.href;

    const downloadId = "abcdefghijklmnop";
    const downloadPath = `/agent-web/api/backup/download/file?download_id=${downloadId}`;
    await startBackupDownload(downloadPath, { fileName: "yunbot-2026-12-26.sql.gz" });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(downloadPath);
    expect(init.method).toBe("GET");
    expect(init.cache).toBe("no-store");
    expect(new Headers(init.headers).get("Authorization")).toBeNull();
    expect(clicked).toHaveLength(1);
    expect(clicked[0]?.getAttribute("href")).toBe("blob:backup-download");
    expect(clicked[0]?.download).toBe("yunbot-2026-12-26.sql.gz");
    expect(clicked[0]?.isConnected).toBe(false);
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
    expect(window.location.href).toBe(originalUrl);
  });

  it("reports a failed final GET instead of navigating to the error body", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "download_ticket_invalid" }), {
        status: 403,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      startBackupDownload("/agent-web/api/backup/download/file?download_id=abcdefghijklmnop", {
        fileName: "yunbot-2026-12-26.sql.gz",
      }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 403,
      detail: "download_ticket_invalid",
    });
    expect(click).not.toHaveBeenCalled();
  });

  it.each([
    "https://example.test/agent-web/api/backup/download/file?download_id=abcdefghijklmnop",
    "/agent-web/api/backup/download/file",
    "/agent-web/api/backup/download/file?ticket=abcdefghijklmnop",
    "/agent-web/api/backup/download/file?download_id=abcdefghijklmnop&download_id=opqrstuvwxyzabcd",
    "/agent-web/api/backup/download/file?download_id=abcdefghijklmnop&extra=value",
    "/agent-web/api/backup/download/file?download_id=short",
    `/agent-web/api/backup/download/file?download_id=${"a".repeat(65)}`,
    "/agent-web/api/backup/download/file?download_id=invalid.value",
    "/agent-web/api/backup/download/file?download_id=abcdefghijklmnop#ticket=test-value",
    "/agent-web/api/backup/download/file?download_id=abcdefghijklmnop#",
    "/agent-web/api/other?download_id=abcdefghijklmnop",
    "//example.test/agent-web/api/backup/download/file?download_id=abcdefghijklmnop",
  ])("rejects an unsafe download URL: %s", async (url) => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(startBackupDownload(url)).rejects.toThrow("下载地址无效，未开始下载。");
    expect(click).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("maps contract errors to actionable messages", () => {
    expect(backupErrorMessage(new ApiError(409, "latest_protected")))
      .toBe("最新一份备份受保护，不能删除。");
    expect(backupErrorMessage(new ApiError(409, "verify_running")))
      .toBe("已有校验任务正在运行，请稍后再试。");
    expect(backupErrorMessage(new ApiError(400, "confirm_expired")))
      .toBe("确认凭证已失效，请重新发起操作。");
    expect(backupErrorMessage(new ApiError(400, "confirm_invalid_or_expired")))
      .toBe("确认凭证已失效，请重新发起操作。");
    expect(backupErrorMessage(new ApiError(409, "backup_changed")))
      .toBe("备份归档已变化，请刷新后重新发起。");
    expect(backupErrorMessage(new ApiError(409, "stale_revision")))
      .toBe("备份状态已变化，请刷新后重新发起。");
  });
});
