import { ApiError, api } from "../../../lib/api/client";
import { apiErrorMessage } from "../../../lib/api/settings";
import type {
  NudgeListData,
  NudgeRunInput,
  NudgeRunPreviewResponse,
  NudgeRunResult,
  NudgeSaveInput,
  NudgeSavePreviewResponse,
  NudgeSaveResult,
} from "./types";

export function getNudgeState(signal?: AbortSignal) {
  return api.get<NudgeListData>("/nudge", signal);
}

export function saveNudge(
  input: NudgeSaveInput,
  signal?: AbortSignal,
): Promise<NudgeSavePreviewResponse | NudgeSaveResult> {
  return api.post<NudgeSavePreviewResponse | NudgeSaveResult>(
    "/nudge/save",
    input,
    signal,
  );
}

export function runNudge(
  input: NudgeRunInput,
  signal?: AbortSignal,
): Promise<NudgeRunPreviewResponse | NudgeRunResult> {
  return api.post<NudgeRunPreviewResponse | NudgeRunResult>(
    "/nudge/run",
    input,
    signal,
  );
}

export function nudgeErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail || "";
    if (detail.startsWith("confirm_expired")) return "确认凭证已过期，请关闭后重新发起操作。";
    if (detail.startsWith("confirm_invalid")) return "确认凭证无效或已使用，请关闭后重新发起操作。";
    if (detail.startsWith("confirm_reused")) return "确认凭证已使用，不能重放；请重新发起操作。";
    if (detail === "stale_revision") return "配置已被其他会话修改，当前确认已失效；请刷新后重新发起。";
    if (detail === "target_changed") return "试发目标已变化，当前确认已阻止；请刷新后重新发起。";
    if (detail.startsWith("targets_empty")) {
      return "至少配置一个目标，格式为 private:<5–12位QQ号>。";
    }
    if (detail.startsWith("nudge_config_outside_data")) {
      return "配置路径越界（不在 data 目录内或经过符号链接），已拒绝保存。";
    }
    if (detail.startsWith("nudge_not_initialized")) {
      return "主动联系服务尚未注册：先保存目标并重启一次 bot；本次确认凭证已消费，重试需重新发起。";
    }
    if (detail === "write_failed") return "写入配置失败，请检查服务端日志与磁盘权限。";
    if (detail === "bad_kind") return "试发类型不合法。";
    if (detail === "config_not_an_object") return "配置内容缺失或格式错误。";
    if (error.status === 0) return detail;
    if (error.status === 404) return "主动联系接口不可用：当前部署可能未开启 web 写面，或路由尚未挂载。";
    return apiErrorMessage(error);
  }
  return "请求失败，请稍后重试。";
}

export function nudgeListErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 404) {
    return "主动联系接口不可用：当前部署可能未开启 web 写面，或路由尚未挂载。";
  }
  return nudgeErrorMessage(error);
}
