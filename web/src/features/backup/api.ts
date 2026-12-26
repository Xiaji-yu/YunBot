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

export function startBackupDownload(downloadUrl: string): void {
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

  const anchor = document.createElement("a");
  anchor.href = `${target.pathname}${target.search}`;
  anchor.hidden = true;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
  }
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
