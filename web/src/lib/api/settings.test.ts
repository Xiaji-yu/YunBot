import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { apiErrorMessage } from "./settings";

describe("settings apiErrorMessage", () => {
  it("maps cluster_disabled with gate suffix instead of leaking internal code", () => {
    const message = apiErrorMessage(new ApiError(409, "cluster_disabled:AGENT_TTS_ENABLED"));
    expect(message).toBe("对应功能簇当前已关闭，请先启用功能簇再修改。");
    expect(message).not.toContain("cluster_disabled");
    expect(apiErrorMessage(new ApiError(409, "cluster_disabled"))).toBe(message);
  });

  it("maps backend confirmation and env readonly codes", () => {
    expect(apiErrorMessage(new ApiError(400, "confirm_invalid_or_expired"))).toContain("确认凭证已失效");
    expect(apiErrorMessage(new ApiError(400, "confirm_reused"))).toContain("确认凭证已失效");
    expect(apiErrorMessage(new ApiError(409, "env_file_missing"))).toContain(".env");
    expect(apiErrorMessage(new ApiError(409, "stale_revision"))).toContain("其他会话修改");
    expect(apiErrorMessage(new ApiError(422, "guard_clear_not_allowed"))).toContain("不允许清除");
  });

  it("does not render stringified 422 detail arrays", () => {
    expect(apiErrorMessage(new ApiError(422, "[object Object]")))
      .toBe("请求参数校验失败，请检查输入后重试。");
    expect(apiErrorMessage(new ApiError(422, '[{"loc":["body"],"msg":"bad"}]')))
      .toBe("请求参数校验失败，请检查输入后重试。");
  });

  it("falls back to status for empty detail", () => {
    expect(apiErrorMessage(new ApiError(500, ""))).toBe("操作未完成（HTTP 500）。");
    expect(apiErrorMessage(new Error("x"))).toBe("请求失败，请稍后重试。");
  });
});
