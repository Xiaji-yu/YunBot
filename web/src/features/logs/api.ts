import { ApiError, api } from "../../lib/api/client";
import { notifyUnauthorized, readSession } from "../../lib/session";
import type {
  LogFilesResponse,
  LogQueryParams,
  LogWindowResponse,
} from "./types";
import { MAX_LOG_DOWNLOAD_BYTES } from "./types";

const API_BASE = "/agent-web/api";

export function buildLogQueryString(params: LogQueryParams): string {
  const query = new URLSearchParams();
  query.set("file", params.file);
  query.set("bytes", String(params.bytes));
  if (params.after > 0) {
    query.set("after", String(params.after));
  }
  if (params.level) {
    query.set("level", params.level);
  }
  if (params.module) {
    query.set("module", params.module);
  }
  if (params.grep) {
    query.set("grep", params.grep);
  }
  return query.toString();
}

export function getLogFiles(signal?: AbortSignal): Promise<LogFilesResponse> {
  return api.get<LogFilesResponse>("/logs/files", signal);
}

export function getLogWindow(
  params: LogQueryParams,
  signal?: AbortSignal,
): Promise<LogWindowResponse> {
  return api.get<LogWindowResponse>(`/logs?${buildLogQueryString(params)}`, signal);
}

async function readErrorDetail(response: Response): Promise<string> {
  try {
    const text = await response.text();
    if (!text) {
      return `请求失败（HTTP ${response.status}）`;
    }
    const parsed = JSON.parse(text) as { detail?: unknown; error?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail) {
      return parsed.detail;
    }
    if (typeof parsed.error === "string" && parsed.error) {
      return parsed.error;
    }
    return `请求失败（HTTP ${response.status}）`;
  } catch {
    return `请求失败（HTTP ${response.status}）`;
  }
}

function downloadLimitLabel(maxBytes: number): string {
  return maxBytes % (1024 * 1024) === 0
    ? `${maxBytes / (1024 * 1024)} MiB`
    : `${maxBytes} B`;
}

function downloadTooLarge(maxBytes: number) {
  return new ApiError(413, `日志文件超过 ${downloadLimitLabel(maxBytes)} 下载上限。`);
}

export async function downloadLogFile(
  file: string,
  signal?: AbortSignal,
  maxBytes = MAX_LOG_DOWNLOAD_BYTES,
): Promise<Blob> {
  const sessionValue = readSession();
  const headers: Record<string, string> = { Accept: "text/plain, */*" };
  if (sessionValue) {
    headers.Authorization = `Bearer ${sessionValue}`;
  }
  let response: Response;
  try {
    response = await fetch(
      `${API_BASE}/logs/download?file=${encodeURIComponent(file)}`,
      {
        method: "GET",
        headers,
        cache: "no-store",
        signal,
      },
    );
  } catch (caught) {
    if (
      (caught instanceof DOMException && caught.name === "AbortError") ||
      (caught instanceof Error && caught.name === "AbortError")
    ) {
      throw caught;
    }
    throw new ApiError(0, "网络请求失败，请检查连接后重试。");
  }
  if (!response.ok) {
    if (response.status === 401) {
      notifyUnauthorized();
    }
    const detail = await readErrorDetail(response);
    throw new ApiError(response.status, detail);
  }

  const contentLength = Number(response.headers?.get("Content-Length") ?? Number.NaN);
  if (Number.isFinite(contentLength) && contentLength > maxBytes) {
    await response.body?.cancel().catch(() => undefined);
    throw downloadTooLarge(maxBytes);
  }
  if (!response.body) {
    const blob = await response.blob();
    if (blob.size > maxBytes) throw downloadTooLarge(maxBytes);
    return blob;
  }

  const reader = response.body.getReader();
  const chunks: BlobPart[] = [];
  let received = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.byteLength;
      if (received > maxBytes) {
        await reader.cancel();
        throw downloadTooLarge(maxBytes);
      }
      chunks.push(new Uint8Array(value).buffer);
    }
  } finally {
    reader.releaseLock();
  }
  return new Blob(chunks, {
    type: response.headers?.get("Content-Type") ?? "text/plain; charset=utf-8",
  });
}
