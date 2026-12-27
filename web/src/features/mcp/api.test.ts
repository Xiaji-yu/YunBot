import { describe, expect, it } from "vitest";
import { ApiError } from "../../lib/api/client";
import { mcpErrorMessage } from "./api";

describe("MCP API errors", () => {
  it.each([
    "mcp_stale_revision",
    "mcp_expected_state_mismatch",
  ])("asks for a refreshed revision after %s", (detail) => {
    expect(mcpErrorMessage(new ApiError(409, detail))).toContain("刷新");
    expect(mcpErrorMessage(new ApiError(409, detail))).toContain("revision");
  });

  it.each([
    "mcp_expected_exists_required",
    "mcp_expected_rev_required",
    "mcp_expected_rev_invalid",
    "mcp_expected_rev_must_be_null",
  ])("asks for a refresh or frontend upgrade after %s", (detail) => {
    const message = mcpErrorMessage(new ApiError(422, detail));
    expect(message).toContain("刷新");
    expect(message).toContain("升级前端");
  });
});
