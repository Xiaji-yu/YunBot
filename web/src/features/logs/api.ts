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
  if (params.generation) {
    query.set("generation", params.generation);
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

async function fetchLogDownload(
  file: string,
  signal: AbortSignal | undefined,
  maxBytes: number,
): Promise<Response> {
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
  return response;
}

async function readResponseChunks(
  body: ReadableStream<Uint8Array>,
  maxBytes: number,
  onChunk: (chunk: Uint8Array) => void | Promise<void>,
): Promise<void> {
  const reader = body.getReader();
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
      await onChunk(value);
    }
  } catch (error) {
    try {
      await reader.cancel();
    } catch {
      // ignore cancel failure; preserve the original streaming error
    }
    throw error;
  } finally {
    reader.releaseLock();
  }
}

export async function downloadLogFile(
  file: string,
  signal?: AbortSignal,
  maxBytes = MAX_LOG_DOWNLOAD_BYTES,
): Promise<Blob> {
  const response = await fetchLogDownload(file, signal, maxBytes);
  if (!response.body) {
    const blob = await response.blob();
    if (blob.size > maxBytes) throw downloadTooLarge(maxBytes);
    return blob;
  }

  const chunks: BlobPart[] = [];
  await readResponseChunks(response.body, maxBytes, (chunk) => {
    chunks.push(new Uint8Array(chunk).buffer);
  });
  return new Blob(chunks, {
    type: response.headers?.get("Content-Type") ?? "text/plain; charset=utf-8",
  });
}

interface WritableFileLike {
  write: (data: Blob | Uint8Array) => Promise<void>;
  close: () => Promise<void>;
  abort?: () => Promise<void>;
}

interface FileHandleLike {
  name?: string;
  createWritable: () => Promise<WritableFileLike>;
}

type ShowSaveFilePicker = (options?: {
  suggestedName?: string;
}) => Promise<FileHandleLike>;

function getSaveFilePicker(): ShowSaveFilePicker | null {
  if (typeof window === "undefined") return null;
  const picker = (window as unknown as { showSaveFilePicker?: unknown }).showSaveFilePicker;
  return typeof picker === "function" ? (picker as ShowSaveFilePicker) : null;
}

export function supportsLogFileStreaming(): boolean {
  return getSaveFilePicker() !== null;
}

/**
 * L15：优先把日志响应流式写入用户选择的文件，避免 200 MiB 上限被整段
 * 读入 Blob 内存。浏览器不支持 File System Access API 时由调用方回退到
 * downloadLogFile（Blob + anchor），并继续受同一大小上限保护。
 */
export async function saveLogFileToDisk(
  file: string,
  signal?: AbortSignal,
  maxBytes = MAX_LOG_DOWNLOAD_BYTES,
): Promise<string> {
  const picker = getSaveFilePicker();
  if (!picker) {
    throw new Error("当前浏览器不支持流式保存日志。");
  }
  const handle = await picker({ suggestedName: file });
  const response = await fetchLogDownload(file, signal, maxBytes);
  let writable: WritableFileLike | null = null;
  try {
    writable = await handle.createWritable();
    if (!response.body) {
      const blob = await response.blob();
      if (blob.size > maxBytes) throw downloadTooLarge(maxBytes);
      await writable.write(blob);
    } else {
      const writer = writable;
      await readResponseChunks(response.body, maxBytes, async (chunk) => {
        await writer.write(chunk);
      });
    }
    await writable.close();
    writable = null;
  } catch (error) {
    if (writable?.abort) {
      try {
        await writable.abort();
      } catch {
        // ignore abort failure; preserve the original write/limit error
      }
    }
    throw error;
  }
  return handle.name || file;
}
