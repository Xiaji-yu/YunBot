import { ApiError, api } from "../../lib/api/client";
import type {
  BackupDeleteConfirmation,
  BackupDeleteResult,
  BackupDownloadConfirmation,
  BackupDownloadTicket,
  BackupResponse,
  BackupRunConfirmation,
  BackupRunResult,
  BackupVerifyResult,
} from "./types";

export const backupQueryKey = ["backup"] as const;
const backupDownloadPath = "/agent-web/api/backup/download/file";
const backupDownloadIdRe = /^[A-Za-z0-9_-]{16,64}$/;

export function getBackup(signal?: AbortSignal) {
  return api.get<BackupResponse>("/backup", signal);
}

export function verifyBackup(name: string, signal?: AbortSignal) {
  return api.post<BackupVerifyResult>("/backup/verify", { name }, signal);
}

export function requestBackupRun(
  input: { confirm_token?: string; confirm_nonce?: string } = {},
  signal?: AbortSignal,
) {
  return api.post<BackupRunConfirmation | BackupRunResult>("/backup/run", input, signal);
}

export function requestBackupDelete(
  input: { name: string; confirm_token?: string; confirm_nonce?: string },
  signal?: AbortSignal,
) {
  return api.post<BackupDeleteConfirmation | BackupDeleteResult>(
    "/backup/delete",
    input,
    signal,
  );
}

export function requestBackupDownload(
  input: { name: string; confirm_token?: string; confirm_nonce?: string },
  signal?: AbortSignal,
) {
  return api.post<BackupDownloadConfirmation | BackupDownloadTicket>(
    "/backup/download",
    input,
    signal,
  );
}

export const backupDownloadLockName = "yunbot-backup-download";

export async function withBackupDownloadLock<T>(task: () => T | Promise<T>, signal?: AbortSignal): Promise<T> {
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  if (!locks || typeof locks.request !== "function") return await task();
  return await locks.request(backupDownloadLockName, { mode: "exclusive", signal }, async () => task());
}

async function readDownloadErrorDetail(response: Response): Promise<string> {
  try {
    const text = await response.text();
    if (!text) return "";
    try {
      const parsed = JSON.parse(text) as { detail?: unknown };
      return typeof parsed.detail === "string" ? parsed.detail : "";
    } catch {
      return "";
    }
  } catch {
    return "";
  }
}

function triggerDownload(blob: Blob, fileName: string): void {
  const href = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = fileName;
  anchor.hidden = true;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(href), 0);
  }
}

function parseFileName(disposition: string | null | undefined): string {
  if (!disposition) return "";
  const star = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1].trim());
    } catch {
      return star[1].trim();
    }
  }
  const plain = disposition.match(/filename="?([^";]+)"?/i);
  return plain?.[1]?.trim() ?? "";
}

/**
 * 下载备份文件：先 fetch 校验最终 GET 响应，再生成 Blob 触发下载。
 * 不能直接用 anchor 指向一次性票据地址——票据会先被消费，若最终 GET
 * 失败（过期/换 IP/文件变化），浏览器会把 SPA 导航到错误 JSON 且前端
 * 无法感知。票据保存在 HttpOnly cookie 中，fetch 同源请求会自动携带。
 */
export async function startBackupDownload(
  downloadUrl: string,
  options: { fileName?: string; signal?: AbortSignal } = {},
): Promise<void> {
  let target: URL;
  try {
    target = new URL(downloadUrl, window.location.origin);
  } catch {
    throw new Error("下载地址无效，未开始下载。");
  }

  const downloadId = target.searchParams.get("download_id");
  if (
    target.origin !== window.location.origin ||
    target.pathname !== backupDownloadPath ||
    downloadUrl.includes("#") ||
    target.hash !== "" ||
    target.username !== "" ||
    target.password !== "" ||
    !downloadId ||
    !backupDownloadIdRe.test(downloadId) ||
    target.search !== `?download_id=${downloadId}`
  ) {
    throw new Error("下载地址无效，未开始下载。");
  }

  const downloadPath = `${target.pathname}${target.search}`;
  let response: Response;
  try {
    response = await fetch(downloadPath, {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
      signal: options.signal,
    });
  } catch (caught) {
    if (
      (caught instanceof DOMException && caught.name === "AbortError") ||
      (caught instanceof Error && caught.name === "AbortError")
    ) {
      throw caught;
    }
    throw new ApiError(0, "下载请求失败，请检查连接后重试。");
  }

  if (!response.ok) {
    const detail = await readDownloadErrorDetail(response);
    throw new ApiError(response.status, detail || `下载失败（HTTP ${response.status}）`);
  }

  const blob = await response.blob();
  const fileName =
    options.fileName ||
    parseFileName(response.headers?.get("Content-Disposition")) ||
    "backup";
  triggerDownload(blob, fileName);
}

export function backupErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "备份请求失败，请稍后重试。";
  if (error.status === 0) return error.detail;

  switch (error.detail) {
    case "latest_protected":
      return "最新一份备份受保护，不能删除。";
    case "verify_running":
      return "已有校验任务正在运行，请稍后再试。";
    case "confirm_expired":
    case "confirm_invalid":
    case "confirm_invalid_or_expired":
    case "confirm_reused":
      return "确认凭证已失效，请重新发起操作。";
    case "download_ticket_invalid":
      return "下载票据无效、已过期或来源不匹配，请重新发起下载。";
    case "backup_changed":
      return "备份归档已变化，请刷新后重新发起。";
    case "stale_revision":
      return "备份状态已变化，请刷新后重新发起。";
    default:
      return error.detail
        ? `备份请求未完成：${error.detail}`
        : `备份请求未完成（HTTP ${error.status}）。`;
  }
}
