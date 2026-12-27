import type {
  ChangePasswordResponse,
  LoginResponse,
  LogoutResponse,
} from "./types";
import {
  clearSession,
  notifyPasswordChangeRequired,
  notifyUnauthorized,
  readSession,
  writeMustChangePassword,
  writeSession,
} from "../session";

const API_BASE = "/agent-web/api";
export const DEFAULT_REQUEST_TIMEOUT_MS = 20_000;

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly code: string;
  readonly reason?: string;
  readonly scope?: string;
  readonly readOnly?: boolean;
  readonly read_only?: boolean;
  readonly serverMessage?: string;
  readonly rawDetail?: unknown;

  constructor(
    status: number,
    detail: string,
    details: {
      code?: string;
      reason?: string;
      scope?: string;
      readOnly?: boolean;
      serverMessage?: string;
      rawDetail?: unknown;
    } = {},
  ) {
    super(detail || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = details.code ?? detail;
    this.reason = details.reason;
    this.scope = details.scope;
    this.readOnly = details.readOnly;
    this.read_only = details.readOnly;
    this.serverMessage = details.serverMessage;
    this.rawDetail = details.rawDetail;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  rawToken?: string;
  skipUnauthorizedEvent?: boolean;
  timeoutMs?: number;
}

export interface RequestBehaviorOptions {
  timeoutMs?: number;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

function emptyResponseMessage(method: string): string {
  return method === "GET"
    ? "服务器返回了空响应，请稍后重试。"
    : "服务器返回了空响应，结果不确定，请检查后手动确认。";
}

function invalidResponseMessage(method: string): string {
  return method === "GET"
    ? "服务器返回的响应格式不正确，请稍后重试。"
    : "服务器响应无法解析，结果不确定，请检查后手动确认。";
}

function timeoutMessage(method: string): string {
  return method === "GET"
    ? "请求超时，请检查连接后重试。"
    : "请求超时，结果不确定，不会自动重发，请检查后手动确认。";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatValidationDetail(items: unknown[]): string {
  const parts = items.map((item) => {
    if (typeof item === "string") return item;
    if (!isRecord(item)) return String(item);
    const message =
      typeof item.message === "string"
        ? item.message
        : typeof item.msg === "string"
          ? item.msg
          : "";
    const loc = Array.isArray(item.loc)
      ? item.loc
          .filter((part) => part !== "body" && part !== "query" && part !== "path")
          .map(String)
          .join(".")
      : "";
    if (loc && message) return `${loc}: ${message}`;
    if (message) return message;
    if (typeof item.code === "string") return item.code;
    return JSON.stringify(item);
  });
  return parts.filter(Boolean).join("；");
}

function extractErrorDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return formatValidationDetail(detail);
  if (isRecord(detail)) {
    for (const key of ["code", "reason", "message", "detail"]) {
      if (typeof detail[key] === "string" && detail[key]) {
        return detail[key];
      }
    }
    return formatValidationDetail([detail]);
  }
  if (detail === null || detail === undefined) return "";
  return String(detail);
}

function structuredFields(payload: unknown) {
  const source = isRecord(payload) ? payload : {};
  const nested =
    isRecord(source.detail) ? source.detail : ({} as Record<string, unknown>);
  const reason =
    typeof source.reason === "string"
      ? source.reason
      : typeof nested.reason === "string"
        ? nested.reason
        : typeof source.error === "string"
          ? source.error
          : undefined;
  const scope =
    typeof source.scope === "string"
      ? source.scope
      : typeof nested.scope === "string"
        ? nested.scope
        : undefined;
  const readOnlyRaw =
    typeof source.read_only === "boolean"
      ? source.read_only
      : typeof nested.read_only === "boolean"
        ? nested.read_only
        : undefined;
  const serverMessage =
    typeof source.message === "string"
      ? source.message
      : typeof nested.message === "string"
        ? nested.message
        : undefined;
  return { reason, scope, readOnly: readOnlyRaw, serverMessage };
}

function parseJson(text: string): { ok: true; value: unknown } | { ok: false } {
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch {
    return { ok: false };
  }
}

async function request<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers = new Headers({ Accept: "application/json" });
  const token = options.rawToken ?? readSession();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }

  const method = options.method ?? "GET";
  const failureMessage =
    method === "GET"
      ? "网络请求失败，请检查连接后重试。"
      : "结果不确定，不会自动重发，请检查后手动确认。";
  const timeoutMs = options.timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;

  if (options.signal?.aborted) {
    throw isAbortError(options.signal.reason)
      ? options.signal.reason
      : new DOMException("Aborted", "AbortError");
  }

  const controller = new AbortController();
  let timedOut = false;
  const onCallerAbort = () => controller.abort();
  options.signal?.addEventListener("abort", onCallerAbort, { once: true });
  const timeoutId =
    timeoutMs > 0
      ? window.setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : undefined;

  let response: Response;
  let text: string;
  try {
    try {
      response = await fetch(`${API_BASE}${path}`, {
        method,
        headers,
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
        signal: controller.signal,
        credentials: "same-origin",
        cache: "no-store",
      });
    } catch (error) {
      if (timedOut) throw new ApiError(0, timeoutMessage(method));
      if (isAbortError(error)) throw error;
      throw new ApiError(0, failureMessage);
    }

    // Dispatch unauthorized before reading the body: a broken body read must
    // not swallow a 401 session expiry.
    if (response.status === 401 && !options.skipUnauthorizedEvent) {
      notifyUnauthorized();
    }

    try {
      text = await response.text();
    } catch (error) {
      if (response.status === 401) {
        throw new ApiError(401, "会话已失效，请重新登录。");
      }
      if (timedOut) throw new ApiError(0, timeoutMessage(method));
      if (isAbortError(error)) throw error;
      throw new ApiError(
        0,
        method === "GET"
          ? "响应读取失败，请检查连接后重试。"
          : failureMessage,
      );
    }
  } finally {
    if (timeoutId !== undefined) window.clearTimeout(timeoutId);
    options.signal?.removeEventListener("abort", onCallerAbort);
  }

  const parsed = text ? parseJson(text) : null;
  const payload = parsed?.ok ? parsed.value : null;

  if (!response.ok) {
    const source = isRecord(payload) ? payload : null;
    const detailSource = source && "detail" in source ? source.detail : undefined;
    const detail = detailSource !== undefined
      ? extractErrorDetail(detailSource)
      : source
        ? extractErrorDetail(source)
        : "";
    const fields = structuredFields(payload);
    if (
      response.status === 403 &&
      (detail === "password_change_required" ||
        fields.reason === "password_change_required")
    ) {
      notifyPasswordChangeRequired();
    }
    throw new ApiError(response.status, detail, {
      ...fields,
      code: detail || fields.reason || fields.serverMessage,
      rawDetail: payload ?? text,
    });
  }

  if (!text || !parsed?.ok || payload === null) {
    throw new ApiError(
      response.status,
      !text
        ? emptyResponseMessage(method)
        : invalidResponseMessage(method),
    );
  }

  return payload as T;
}

export const api = {
  login(token: string, totpCode: string, signal?: AbortSignal) {
    return request<LoginResponse>("/login", {
      method: "POST",
      rawToken: token,
      body: { totp_code: totpCode },
      signal,
      skipUnauthorizedEvent: true,
    }).then((result) => {
      if (
        !isRecord(result) ||
        typeof result.session !== "string" ||
        result.session.trim().length === 0
      ) {
        throw new ApiError(502, "登录响应缺少有效的会话凭证。");
      }
      writeSession(result.session);
      writeMustChangePassword(result.must_change_password === true);
      return result;
    });
  },
  changePassword(
    currentPassword: string,
    newPassword: string,
    signal?: AbortSignal,
  ) {
    return request<ChangePasswordResponse>("/account/password", {
      method: "POST",
      body: {
        current_password: currentPassword,
        new_password: newPassword,
      },
      signal,
    }).then((result) => {
      if (
        !isRecord(result) ||
        typeof result.session !== "string" ||
        result.session.trim().length === 0
      ) {
        throw new ApiError(502, "改密响应缺少有效的会话凭证。");
      }
      writeSession(result.session);
      writeMustChangePassword(false);
      return result;
    });
  },
  logout(signal?: AbortSignal) {
    return request<LogoutResponse>("/logout", {
      method: "POST",
      signal,
      skipUnauthorizedEvent: true,
    }).then((result) => {
      clearSession();
      return result;
    });
  },
  get<T>(
    path: string,
    signal?: AbortSignal,
    options?: RequestBehaviorOptions,
  ) {
    return request<T>(path, { signal, timeoutMs: options?.timeoutMs });
  },
  post<T>(
    path: string,
    body?: unknown,
    signal?: AbortSignal,
    options?: RequestBehaviorOptions,
  ) {
    return request<T>(path, {
      method: "POST",
      body,
      signal,
      timeoutMs: options?.timeoutMs,
    });
  },
};

export function loginErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return "登录失败，请稍后重试。";
  }
  if (error.status === 403) return "来源 IP 不在允许列表内。";
  if (error.status === 429) return "尝试次数过多，已锁定 15 分钟，稍后再试。";
  switch (error.detail) {
    case "invalid token":
      return "访问密码不正确。";
    case "totp_required":
      return "需要 2FA 验证码：私聊 bot 发「/2fa」获取 6 位滚动码。";
    case "totp_invalid":
      return "2FA 验证码不正确，请私聊 bot 发「/2fa」重新获取。";
    default:
      return error.detail
        ? `登录失败：${error.detail}`
        : `登录失败（HTTP ${error.status}）。`;
  }
}

export function passwordErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return "修改密码失败，请稍后重试。";
  }
  if (error.status === 429) return "尝试次数过多，请稍后再试。";
  if (error.status === 403) {
    if (error.detail === "password_change_required") {
      return "请先修改初始密码后再继续。";
    }
    return "来源 IP 不在允许列表内。";
  }
  if (error.status === 401) return "会话已失效，请重新登录。";
  switch (error.detail) {
    case "current_password_invalid":
      return "当前密码不正确。";
    case "password_too_short":
      return "新密码至少需要 12 个字符。";
    case "password_too_long":
      return "新密码不能超过 128 个字符。";
    case "password_invalid_chars":
      return "新密码只能包含 ASCII 可见字符，不能含空白或控制字符。";
    case "password_unchanged":
      return "新密码不能与当前密码相同。";
    case "password_write_failed":
      return "密码保存失败，请检查服务端 data/state 目录是否可写。";
    case "current_password_required":
      return "请输入当前密码。";
    default:
      return error.detail ? `修改密码失败：${error.detail}` : "修改密码失败，请稍后重试。";
  }
}
