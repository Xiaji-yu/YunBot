import { api } from "../../lib/api/client";

export const MEMORY_KINDS = ["fact", "kb", "session", "user"] as const;

export type MemoryKind = (typeof MEMORY_KINDS)[number];
export type MemoryTier = 0 | 1 | 2 | 3 | 4;
export type MemoryPoint = readonly [
  number,
  number,
  number,
  MemoryTier,
  number,
  string | number,
];

export interface NebulaCluster {
  tier: number;
  label: string;
  size: number;
  shown: number;
  x: number;
  y: number;
  z: number;
  [key: string]: unknown;
}

export interface NebulaResponse {
  generated_at: number;
  cache_ttl: number;
  tiers: Array<{ key: string; [key: string]: unknown }>;
  clusters: NebulaCluster[];
  points: MemoryPoint[];
  sampling: Record<string, number>;
  db: Record<string, number>;
  errors?: string[];
}

/**
 * Item payloads differ by kind and may gain fields over time. Keep unknown
 * fields available to the renderer while modelling the documented ones.
 */
export interface MemoryItemResponse {
  kind?: unknown;
  id?: unknown;
  content?: unknown;
  chunk?: unknown;
  text?: unknown;
  body?: unknown;
  title?: unknown;
  source?: unknown;
  source_id?: unknown;
  created_at?: unknown;
  user_label?: unknown;
  summary?: unknown;
  scope?: unknown;
  messages?: unknown;
  recent?: unknown;
  persona?: unknown;
  persona_growth?: unknown;
  facts?: unknown;
  sessions?: unknown;
  chat_count?: unknown;
  [key: string]: unknown;
}

export function getMemoryNebula(refresh = false, signal?: AbortSignal) {
  return api.get<NebulaResponse>(
    `/memory/nebula?refresh=${refresh ? "1" : "0"}`,
    signal,
  );
}

export function getMemoryItem(
  kind: MemoryKind,
  id: string,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ kind, id });
  return api.get<MemoryItemResponse>(
    `/memory/nebula/item?${params.toString()}`,
    signal,
  );
}
