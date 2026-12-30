import { ApiError, api } from "./client";
import { ENV_FILE_MISSING_MESSAGE, ENV_FILE_SYMLINK_MESSAGE } from "./errors";
import type {
  SettingConfirmation,
  SettingPreview,
  SettingWriteResult,
  SettingsPayload,
} from "./types";

export interface SettingWriteInput {
  key: string;
  value: unknown;
  clear?: boolean;
  base_rev: string;
  confirm_token?: string;
  confirm_nonce?: string;
}

export function getSettings(signal?: AbortSignal) {
  return api.get<SettingsPayload>("/settings", signal);
}

export function previewSetting(
  input: { key: string; value: unknown; clear?: boolean },
  signal?: AbortSignal,
) {
  return api.post<SettingPreview>("/settings/preview", input, signal);
}

export function writeSetting(input: SettingWriteInput, signal?: AbortSignal) {
  return api.post<SettingConfirmation | SettingWriteResult>(
    "/settings/write",
    input,
    signal,
  );
}

export function envWriteReadonlyMessage(reason?: string | null): string {
  if (reason === "env_file_missing") return ENV_FILE_MISSING_MESSAGE;
  if (reason === "env_file_is_symlink") return ENV_FILE_SYMLINK_MESSAGE;
  return "环境变量写面当前只读；请检查 .env 挂载或 AGENT_ENV_FILE 设置。config.yaml 与 Provider 写面不受影响。";
}

export function apiErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "请求失败，请稍后重试。";
  if (error.status === 0) return error.detail;
  const detail = error.reason || error.detail || "";
  // M83：后端以 ``cluster_disabled:<gate_key>`` 携带被关闭的功能簇，按前缀
  // 映射而不是只匹配无后缀的内部码。
  if (detail.startsWith("cluster_disabled")) {
    return "对应功能簇当前已关闭，请先启用功能簇再修改。";
  }
  if (detail.startsWith("[object Object]")) {
    // 旧版 client 把 FastAPI 422 detail 数组 String 化；不要向管理员展示内部串。
    return "请求参数校验失败，请检查输入后重试。";
  }
  if (detail.startsWith("[")) {
    try {
      if (Array.isArray(JSON.parse(detail))) {
        return "请求参数校验失败，请检查输入后重试。";
      }
    } catch {
      // 非 JSON 数组：走普通映射。
    }
  }
  switch (detail) {
    case "stale_revision":
      return "这项配置已被其他会话修改。请刷新后基于最新值重新编辑。";
    case "provider_key_required_for_endpoint_change":
      return "更换端点或协议时必须同时填写新的 API key，或明确清除旧 key。";
    case "key_not_writable":
    case "yaml_key_not_writable":
      return "这项配置当前为只读，不能通过网页修改。";
    case "confirm_invalid_or_expired":
    case "confirm_reused":
    case "confirm_expired":
    case "confirm_invalid":
      return "确认凭证已失效或已使用，请刷新后重新发起修改。";
    case "env_file_missing":
      return ENV_FILE_MISSING_MESSAGE;
    case "env_file_is_symlink":
      return ENV_FILE_SYMLINK_MESSAGE;
    case "guard_clear_not_allowed":
      return "这项配置不允许清除（清空可能导致服务或 Web 面无法再次访问）。";
    case "guard_token_too_short":
      return "Web 访问令牌至少需要 16 个字符。";
    case "guard_token_invalid_chars":
      return "Web 访问令牌只能包含 ASCII 可见字符，不能含空白或控制字符。";
    case "guard_2fa_secret_dedicated_file_required":
      return "2FA secret 只能使用专用文件 2fa-secret.json。";
    case "guard_tts_endpoint_change_requires_ssh":
      return "已有 TTS 端点或 key 时，更换端点需经 SSH 成对修改，避免旧 key 发往新端点。";
    case "guard_current_ip_required":
      return "新的访问白名单必须包含当前访问 IP，否则保存后会立即失去访问权。";
    case "guard_database_unreachable":
      return "数据库连接测试未通过，写入已取消。";
    case "guard_path_invalid":
      return "路径必须是绝对路径，且父目录可创建。";
    case "guard_path_parent_not_writable":
      return "路径最近的已有父目录不可写，无法创建。";
    case "guard_cidr_invalid":
      return "CIDR/IP 列表格式不正确。";
    case "value_contains_forbidden_chars":
      return "值不能包含换行、引号或 #。";
    case "not_an_object":
      return "请求格式无效，请刷新页面后重试。";
    default:
      return detail
        ? `操作未完成：${detail}`
        : `操作未完成（HTTP ${error.status}）。`;
  }
}
