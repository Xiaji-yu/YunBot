import { ApiError, api } from "../../../lib/api/client";
import { apiErrorMessage } from "../../../lib/api/settings";
import type {
  CronConfirmInput,
  CronConfirmResult,
  CronDeleteResult,
  CronDetail,
  CronKind,
  CronListData,
  CronPreviewInput,
  CronPreviewResponse,
  CronRunResult,
  CronSaveResult,
  CronToggleResult,
} from "./types";

export function getCronList(signal?: AbortSignal) {
  return api.get<CronListData>("/cron", signal);
}

export function getCronDetail(kind: CronKind, id: string, signal?: AbortSignal): Promise<CronDetail> {
  if (kind !== "agent_turn" && kind !== "reminder") {
    return Promise.reject(new Error("任务类型不合法"));
  }
  if (!id) return Promise.reject(new Error("缺少任务 ID"));
  return api.get<CronDetail>(`/cron/detail/${kind}/${encodeURIComponent(id)}`, signal);
}

export function previewCron(input: CronPreviewInput, signal?: AbortSignal) {
  return api.post<CronPreviewResponse>("/cron/preview", input, signal);
}

export async function confirmCron(input: CronConfirmInput): Promise<CronConfirmResult> {
  switch (input.action) {
    case "save": {
      const result = await api.post<CronSaveResult>("/cron/save", {
        payload: input.payload,
        confirm_token: input.confirm_token,
        confirm_nonce: input.confirm_nonce,
        revision: input.revision,
      });
      return { save: result };
    }
    case "toggle": {
      const result = await api.post<CronToggleResult>("/cron/toggle", {
        kind: input.kind,
        id: input.id,
        enabled: input.enabled,
        confirm_token: input.confirm_token,
        confirm_nonce: input.confirm_nonce,
        revision: input.revision,
      });
      return { toggle: result };
    }
    case "delete": {
      const result = await api.post<CronDeleteResult>("/cron/delete", {
        kind: input.kind,
        id: input.id,
        confirm_token: input.confirm_token,
        confirm_nonce: input.confirm_nonce,
        revision: input.revision,
      });
      return { delete: result };
    }
    case "run": {
      const result = await api.post<CronRunResult>("/cron/run", {
        id: input.id,
        confirm_token: input.confirm_token,
        confirm_nonce: input.confirm_nonce,
        revision: input.revision,
      });
      return { run: result };
    }
  }
}

export function cronErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.detail) {
      case "confirm_expired":
      case "confirm_invalid":
      case "confirm_reused":
      case "confirm_invalid_or_expired":
        return "确认凭证已失效或已使用，请关闭后重新发起操作。";
      case "reminder_toggle_unsupported":
        return "提醒任务不支持单独启停，请编辑提醒。";
      case "missing_id":
        return "缺少任务 ID，请刷新后重试。";
      case "missing_payload":
        return "保存内容缺失，请重新填写表单。";
      case "stale_revision":
        return "任务已被其他会话修改，当前确认已失效；请刷新并基于最新详情重新操作。";
      case "job_running":
        return "任务正在运行，不能重复试跑；请等待完成并刷新状态。";
      case "目标为空":
        return "至少需要一个推送目标。";
      default:
        break;
    }
    if (error.status === 0) return error.detail;
    if (error.status === 404) return "任务不存在，或定时任务写面未开启。请刷新后再试。";
    return apiErrorMessage(error);
  }
  return "请求失败，请稍后重试。";
}

export function cronListErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 404) {
    return "定时任务接口不可用：当前部署可能未开启 web 写面，或路由尚未挂载。";
  }
  return cronErrorMessage(error);
}
