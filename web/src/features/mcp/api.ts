import { ApiError, api } from "../../lib/api/client";
import type { McpMutationInput, McpMutationResult } from "./types";

export function mutateMcpServer(input: McpMutationInput, signal?: AbortSignal) {
  return api.post<McpMutationResult>("/settings/mcp/servers", input, signal);
}

export function mcpErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "MCP 操作失败，请稍后重试。";
  if (error.status === 0) {
    return "请求结果不确定，操作可能已经完成。不会自动重发；请刷新配置确认后再决定是否继续。";
  }
  switch (error.detail) {
    case "mcp_config_changed_since_confirm":
      return "MCP 配置在确认期间已被其他会话修改。请刷新后基于最新配置重新操作。";
    case "mcp_stale_revision":
    case "mcp_expected_state_mismatch":
      return "MCP Server 状态已变化，请刷新后基于最新 revision 重新发起。";
    case "mcp_expected_exists_required":
    case "mcp_expected_rev_required":
    case "mcp_expected_rev_invalid":
    case "mcp_expected_rev_must_be_null":
      return "MCP 期望状态参数缺失或无效，请刷新页面；仍失败时请升级前端后重试。";
    case "mcp_credentials_required_for_endpoint_change":
      return "更换 HTTP/SSE 端点时必须填写新的凭据，避免旧 token 或 header 发往新端点。";
    case "mcp_stdio_test_requires_explicit_opt_in":
      return "stdio 测试会启动本地进程，必须先明确允许测试。";
    case "mcp_config_invalid":
      return "MCP 配置文件损坏或不可读，请先通过既有运维流程修复。";
    case "mcp_server_not_found":
      return "MCP Server 已不存在，请刷新列表。";
    case "confirm_expired":
    case "confirm_invalid":
    case "confirm_reused":
      return "确认凭证已失效或已使用，请刷新后重新发起操作。";
    default:
      return error.detail
        ? `MCP 操作未完成：${error.detail}`
        : `MCP 操作未完成（HTTP ${error.status}）。`;
  }
}
