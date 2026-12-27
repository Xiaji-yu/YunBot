import { ApiError, api } from "../../lib/api/client";
import type {
  PersonaDetail,
  PersonaListResponse,
  PersonaMutationInput,
  PersonaMutationResult,
} from "./types";

export function getPersonas(signal?: AbortSignal) {
  return api.get<PersonaListResponse>("/personas", signal);
}

export function getPersonaDetail(name: string, signal?: AbortSignal) {
  return api.get<PersonaDetail>(`/personas/detail/${encodeURIComponent(name)}`, signal);
}

export function mutatePersona(input: PersonaMutationInput, signal?: AbortSignal) {
  if (input.kind === "save") {
    return api.post<PersonaMutationResult>("/personas/save", input.payload, signal);
  }
  if (input.kind === "delete") {
    return api.post<PersonaMutationResult>("/personas/delete", input.payload, signal);
  }
  return api.post<PersonaMutationResult>("/personas/group", input.payload, signal);
}

export function personaErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "人格操作失败，请稍后重试。";
  if (error.status === 0) {
    return "请求结果不确定，操作可能已经完成。不会自动重发；请刷新列表确认后再决定是否继续。";
  }
  switch (error.detail) {
    case "persona_default":
      return "默认人格不能删除。请先把其他人格设为默认，再刷新后重试。";
    case "persona_not_found":
      return "人格不存在或已被删除，请刷新列表。";
    case "persona_manager_not_initialized":
    case "persona_system_not_initialized":
      return "人格系统尚未初始化，请检查服务状态后重试。";
    case "invalid_group_id":
      return "群号必须是 ASCII 数字。";
    case "group_persona_not_found":
      return "该群的人格绑定已不存在，请刷新后重试。";
    case "stale_revision":
      return "状态已变化，请刷新后重新发起。";
    case "confirm_expired":
    case "confirm_invalid":
    case "confirm_reused":
      return "确认凭证已失效或已使用，请重新发起操作。";
    default:
      return error.detail
        ? `人格操作未完成：${error.detail}`
        : `人格操作未完成（HTTP ${error.status}）。`;
  }
}
