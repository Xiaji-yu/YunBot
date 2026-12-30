import { ApiError } from "./client";

export const ENV_FILE_MISSING_MESSAGE =
  "未找到 .env 文件，环境变量写面当前只读；请挂载 .env 文件，或设置 AGENT_ENV_FILE 指向 .env 文件后重启容器。config.yaml 与 Provider 写面不受影响。";

export const ENV_FILE_SYMLINK_MESSAGE =
  ".env 是符号链接，环境变量写面当前只读；请挂载普通 .env 文件，或设置 AGENT_ENV_FILE 指向普通文件后重启容器。config.yaml 与 Provider 写面不受影响。";

const COMMON_ERROR_MESSAGES: Record<string, string> = {
  stale_revision: "配置已被其他会话修改，请刷新后基于最新值重新编辑。",
  env_file_missing: ENV_FILE_MISSING_MESSAGE,
  env_file_is_symlink: ENV_FILE_SYMLINK_MESSAGE,
  confirm_invalid_or_expired: "确认凭证无效或已过期，请重新发起操作。",
  confirm_expired: "确认凭证已过期，请重新发起操作。",
  confirm_invalid: "确认凭证无效，请重新发起操作。",
  confirm_reused: "确认凭证已使用，不能重放；请重新发起操作。",
  key_not_writable: "这项配置当前为只读，不能通过网页修改。",
  yaml_key_not_writable: "这项配置当前为只读，不能通过网页修改。",
  cluster_disabled: "对应功能簇当前已关闭，请先启用功能簇再修改。",
  invalid_token: "访问凭证不正确。",
  session_expired: "会话已过期，请重新登录。",
};

export function apiErrorCode(error: ApiError): string {
  return error.reason || error.code || error.detail || "";
}

export function commonApiErrorMessage(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const code = apiErrorCode(error);
  if (code.startsWith("cluster_disabled")) {
    const gate = code.includes(":") ? code.slice(code.indexOf(":") + 1) : "";
    return gate
      ? `对应功能簇当前已关闭（${gate}），请先启用功能簇再修改。`
      : "对应功能簇当前已关闭，请先启用功能簇再修改。";
  }
  return COMMON_ERROR_MESSAGES[code] ?? null;
}

export function formatApiErrorDetail(error: ApiError): string {
  const code = apiErrorCode(error);
  if (error.serverMessage) return error.serverMessage;
  if (code) {
    return error.detail && error.detail !== code
      ? `${code}: ${error.detail}`
      : code;
  }
  return error.detail || `HTTP ${error.status}`;
}
