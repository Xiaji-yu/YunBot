import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./client";

const retryMessage = "网络请求失败，请检查连接后重试。";
const uncertainMessage = "结果不确定，不会自动重发，请检查后手动确认。";

afterEach(() => vi.unstubAllGlobals());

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

  it("keeps API error details for completed non-success responses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 400,
        text: vi.fn().mockResolvedValue(JSON.stringify({ detail: "invalid input" })),
      }),
    );

    await expect(api.post("/settings", { enabled: true })).rejects.toEqual(
      new ApiError(400, "invalid input"),
    );
  });
});
