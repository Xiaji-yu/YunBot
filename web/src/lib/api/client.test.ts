import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./client";
import { clearSession, readSession, SESSION_KEY, UNAUTHORIZED_EVENT } from "../session";

const retryMessage = "网络请求失败，请检查连接后重试。";
const uncertainMessage = "结果不确定，不会自动重发，请检查后手动确认。";

function response(
  body: string,
  status = 200,
  ok = status >= 200 && status < 300,
): Response {
  return {
    ok,
    status,
    text: vi.fn().mockResolvedValue(body),
  } as unknown as Response;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
  clearSession();
});

describe("api request failures", () => {
  it("allows GET network failures to be retried", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));

    await expect(api.get("/overview")).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      detail: retryMessage,
    });
  });

  it("does not suggest automatic retry for write network failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));

    await expect(api.post("/settings", { enabled: true })).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      detail: uncertainMessage,
    });
  });

  it("allows GET body read failures to be retried", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: vi.fn().mockRejectedValue(new TypeError("body interrupted")),
      }),
    );

    await expect(api.get("/overview")).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      detail: "响应读取失败，请检查连接后重试。",
    });
  });

  it("uses the uncertain-result message for write body read failures", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: vi.fn().mockRejectedValue(new TypeError("body interrupted")),
      }),
    );

    await expect(api.post("/settings", { enabled: true })).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      detail: uncertainMessage,
    });
  });

  it("preserves abort errors instead of presenting them as request failures", async () => {
    const abortError = new DOMException("Aborted", "AbortError");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: vi.fn().mockRejectedValue(abortError),
      }),
    );

    await expect(api.post("/settings", { enabled: true })).rejects.toBe(abortError);
  });

  it("rejects a hung request with a timeout ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((_url: string, init: RequestInit) =>
        new Promise((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
      ),
    );

    await expect(
      api.get("/overview", undefined, { timeoutMs: 10 }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      detail: "请求超时，请检查连接后重试。",
    });

    await expect(
      api.post("/settings/write", {}, undefined, { timeoutMs: 10 }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      detail: "请求超时，结果不确定，不会自动重发，请检查后手动确认。",
    });
  });

  it("keeps API error details for completed non-success responses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(response(JSON.stringify({ detail: "invalid input" }), 400)),
    );

    await expect(api.post("/settings", { enabled: true })).rejects.toMatchObject({
      name: "ApiError",
      status: 400,
      detail: "invalid input",
    });
  });

  it("rejects empty, HTML, truncated JSON, and null 2xx responses", async () => {
    for (const body of ["", "<html>proxy error</html>", "{\"ok\":", "null"]) {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(body, 200)));
      const error = await api.get("/overview").catch((cause) => cause);
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).status).toBe(200);
      expect((error as ApiError).detail).toMatch(/响应/);
    }
  });


  it("keeps sending Authorization from the in-memory fallback when storage writes fail", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("quota exceeded", "QuotaExceededError");
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(JSON.stringify({ session: "memory-session", expires_in: 7200 })))
      .mockResolvedValueOnce(response(JSON.stringify({ ok: true })));
    vi.stubGlobal("fetch", fetchMock);

    await api.login("raw-token", "");
    await api.get("/overview");

    const [, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect((init.headers as Headers).get("Authorization")).toBe("Bearer memory-session");
    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
  });

  it("rejects invalid login payloads without storing an undefined session", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(response(JSON.stringify({}), 200)),
    );
    const fetchMock = vi.mocked(fetch);

    await expect(api.login("raw-token", "")).rejects.toMatchObject({
      name: "ApiError",
      detail: "登录响应缺少有效的会话凭证。",
    });
    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
    expect(readSession()).toBe("");

    fetchMock.mockResolvedValueOnce(response(JSON.stringify({ session: "   " }), 200));
    await expect(api.login("raw-token", "")).rejects.toBeInstanceOf(ApiError);
    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
  });

  it("notifies unauthorized before failing to read a 401 response body", async () => {
    const listener = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, listener);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 401,
        text: vi.fn().mockRejectedValue(new TypeError("body interrupted")),
      }),
    );

    await expect(api.get("/overview")).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
    });
    expect(listener).toHaveBeenCalledOnce();
    window.removeEventListener(UNAUTHORIZED_EVENT, listener);
  });

  it("preserves structured error fields and formats 422 validation arrays", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        response(
          JSON.stringify({
            detail: "env_file_missing",
            reason: "env_file_missing",
            scope: "env",
            read_only: true,
            message: "未找到 .env 文件",
          }),
          409,
        ),
      ),
    );
    await expect(api.post("/settings/preview", {})).rejects.toMatchObject({
      status: 409,
      detail: "env_file_missing",
      reason: "env_file_missing",
      scope: "env",
      readOnly: true,
      read_only: true,
      serverMessage: "未找到 .env 文件",
    });

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        response(
          JSON.stringify({
            detail: [
              { loc: ["body", "value"], msg: "field required", type: "missing" },
              { loc: ["body", "key"], msg: "invalid key", type: "value_error" },
            ],
          }),
          422,
        ),
      ),
    );
    const error = await api.post("/settings/preview", {}).catch((cause) => cause);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).detail).toBe("value: field required；key: invalid key");
    expect((error as ApiError).detail).not.toContain("[object Object]");
  });
});
