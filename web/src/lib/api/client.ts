import type { ApiErrorBody, LoginResponse, LogoutResponse } from "./types";
import {
  clearSession,
  notifyUnauthorized,
  readSession,
  writeSession,
} from "../session";

const API_BASE = "/agent-web/api";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  rawToken?: string;
  skipUnauthorizedEvent?: boolean;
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

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, failureMessage);
  }

  let text: string;
  try {
    text = await response.text();
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(
      0,
      method === "GET"
        ? "响应读取失败，请检查连接后重试。"
        : failureMessage,
    );
  }

  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? String((payload as ApiErrorBody).detail ?? "")
        : "";
    if (response.status === 401 && !options.skipUnauthorizedEvent) {
      notifyUnauthorized();
    }
    throw new ApiError(response.status, detail);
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
      writeSession(result.session);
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
  get<T>(path: string, signal?: AbortSignal) {
    return request<T>(path, { signal });
  },
  post<T>(path: string, body?: unknown, signal?: AbortSignal) {
    return request<T>(path, { method: "POST", body, signal });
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
      return "token 不正确。";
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
