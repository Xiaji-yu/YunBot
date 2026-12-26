import { api } from "./client";
import type { OverviewPayload } from "./types";

export function getOverview(signal?: AbortSignal) {
  return api.get<OverviewPayload>("/overview", signal);
}
