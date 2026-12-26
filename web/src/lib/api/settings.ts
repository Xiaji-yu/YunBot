import { ApiError, api } from "./client";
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
  input: { key: string; value: unknown },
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

export function apiErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "请求失败，请稍后重试。";
  if (error.status === 0) return error.detail;
  switch (error.detail) {
    case "stale_revision":
      return "这项配置已被其他会话修改。请刷新后基于最新值重新编辑。";
    case "provider_key_required_for_endpoint_change":
      return "更换端点或协议时必须同时填写新的 API key，或明确清除旧 key。";
    case "cluster_disabled":
      return "对应功能簇当前已关闭，请先启用功能簇再修改。";
    case "key_not_writable":
    case "yaml_key_not_writable":
      return "这项配置当前为只读，不能通过网页修改。";
    case "confirm_expired":
    case "confirm_invalid":
      return "确认凭证已失效，请重新发起修改。";
    default:
      return error.detail
        ? `操作未完成：${error.detail}`
        : `操作未完成（HTTP ${error.status}）。`;
  }
}
