import { api } from "../../lib/api/client";
import type { GroupStatsPayload } from "./types";

export function getGroupStats(signal?: AbortSignal) {
  return api.get<GroupStatsPayload>("/group-stats", signal);
}
