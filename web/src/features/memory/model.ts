import type {
  MemoryKind,
  MemoryPoint,
  MemoryTier,
  NebulaCluster,
} from "./api";

export const PAGE_SIZE = 20;

export const TIER_META: Record<
  MemoryTier,
  { label: string; kind: MemoryKind | null; code: string }
> = {
  0: { label: "事实", kind: "fact", code: "FACT" },
  1: { label: "知识", kind: "kb", code: "KB" },
  2: { label: "摘要", kind: "session", code: "SESSION" },
  3: { label: "用户", kind: "user", code: "USER" },
  4: { label: "时间轨道", kind: null, code: "TIMELINE" },
};

export type KindFilter = "all" | MemoryKind | "timeline";

export const KIND_FILTERS: ReadonlyArray<{ value: KindFilter; label: string }> = [
  { value: "all", label: "全部" },
  { value: "fact", label: "事实" },
  { value: "session", label: "摘要" },
  { value: "user", label: "用户" },
  { value: "kb", label: "知识" },
  { value: "timeline", label: "时间轨道" },
];

const dateTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

export function formatTimestamp(seconds: number | null | undefined) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) {
    return "—";
  }
  const date = new Date(seconds * 1_000);
  return Number.isNaN(date.getTime()) ? "—" : dateTimeFormatter.format(date);
}

export function isMemoryTier(value: unknown): value is MemoryTier {
  return value === 0 || value === 1 || value === 2 || value === 3 || value === 4;
}

export function isMemoryPoint(value: unknown): value is MemoryPoint {
  if (!Array.isArray(value) || value.length < 6) return false;
  const [x, y, z, tier, clusterIndex, id] = value;
  return (
    typeof x === "number" && Number.isFinite(x) &&
    typeof y === "number" && Number.isFinite(y) &&
    typeof z === "number" && Number.isFinite(z) &&
    isMemoryTier(tier) &&
    typeof clusterIndex === "number" && Number.isInteger(clusterIndex) && clusterIndex >= 0 &&
    (typeof id === "string" || (typeof id === "number" && Number.isFinite(id)))
  );
}

export function pointId(point: MemoryPoint) {
  return String(point[5]);
}

export function kindForTier(tier: MemoryTier): MemoryKind | null {
  return TIER_META[tier].kind;
}

export function pointKey(point: MemoryPoint) {
  // 时间轨道点与所属会话恒星共享 (tier, clusterIndex, id) 之外的标识；
  // 坐标来自确定性布局，作为稳定键可区分同一会话的多个轨道点。
  return JSON.stringify([
    point[3],
    point[4],
    pointId(point),
    point[0],
    point[1],
    point[2],
  ]);
}

export function clusterKey(tier: number, clusterIndex: number) {
  return `${tier}:${clusterIndex}`;
}

export function pointClusterKey(point: MemoryPoint) {
  return clusterKey(point[3], point[4]);
}

export function clusterLabel(
  clusters: NebulaCluster[],
  tier: MemoryTier,
  index: number,
) {
  // 后端协议的 clusterIndex 始终是 clusters 数组的全局下标。时间轨道点
  // (tier=4) 共享所属会话簇 (tier=2) 的下标，因此直接按 clusters[index]
  // 映射，而不是在 tier=4 的簇里再找一次。
  const direct = clusters[index];
  if (direct && (direct.tier === tier || (tier === 4 && direct.tier === 2))) {
    return direct.label || `${TIER_META[tier].label}聚类 ${index}`;
  }
  // 兼容早期仅含局部序号的 payload：回落为同层（时间轨道映射到会话层）序号。
  const mappedTier = tier === 4 ? 2 : tier;
  const tierClusters = clusters.filter((cluster) => cluster.tier === mappedTier);
  const byExplicit = tierClusters.find((item) => {
    const explicit = item["clusterIndex"] ?? item["cluster_index"] ?? item["index"];
    return typeof explicit === "number" && explicit === index;
  });
  const cluster = byExplicit ?? tierClusters[index];
  return cluster?.label || `${TIER_META[tier].label}聚类 ${index}`;
}

