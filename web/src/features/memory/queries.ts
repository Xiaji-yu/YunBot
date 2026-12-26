import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import type { MemoryPoint } from "./api";
import { getMemoryItem, getMemoryNebula } from "./api";
import { kindForTier, pointId } from "./model";

const memoryKeys = {
  all: ["memory"] as const,
  nebula: () => [...memoryKeys.all, "nebula"] as const,
  item: (kind: string, id: string) =>
    [...memoryKeys.all, "item", kind, id] as const,
};

function usePageVisible() {
  const [visible, setVisible] = useState(
    () => typeof document === "undefined" || document.visibilityState === "visible",
  );

  useEffect(() => {
    const update = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);

  return visible;
}

export function useMemoryNebulaQuery() {
  const visible = usePageVisible();
  // 手动刷新只在下一轮请求上带 refresh=1 绕过服务端缓存；不能把 flag
  // 固化进 query key，否则后续自动 refetch 也会永久绕过缓存。
  const forceRefreshRef = useRef(false);

  const query = useQuery({
    queryKey: memoryKeys.nebula(),
    queryFn: ({ signal }) => {
      const force = forceRefreshRef.current;
      forceRefreshRef.current = false;
      return getMemoryNebula(force, signal);
    },
    enabled: visible,
    placeholderData: keepPreviousData,
    refetchIntervalInBackground: false,
  });

  const refetch = query.refetch;
  const refresh = useCallback(() => {
    forceRefreshRef.current = true;
    return refetch();
  }, [refetch]);

  return {
    ...query,
    refresh,
  };
}

export function useMemoryItemQuery(point: MemoryPoint | null) {
  const kind = point ? kindForTier(point[3]) : null;
  const id = point ? pointId(point) : "";

  const query = useQuery({
    queryKey: memoryKeys.item(kind ?? "none", id),
    queryFn: ({ signal }) => {
      if (!point || !kind) {
        throw new Error("时间轨道没有可读取的详情。");
      }
      return getMemoryItem(kind, pointId(point), signal);
    },
    enabled: point !== null && kind !== null,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });

  return query;
}
