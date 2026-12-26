import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { MemoryPoint } from "./api";
import { getMemoryItem, getMemoryNebula } from "./api";
import { kindForTier, pointId } from "./model";

const memoryKeys = {
  all: ["memory"] as const,
  nebula: (refreshToken: number) => [...memoryKeys.all, "nebula", refreshToken] as const,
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
  const [refreshToken, setRefreshToken] = useState(0);

  const query = useQuery({
    queryKey: memoryKeys.nebula(refreshToken),
    queryFn: ({ signal }) => getMemoryNebula(refreshToken > 0, signal),
    enabled: visible,
    placeholderData: keepPreviousData,
    refetchIntervalInBackground: false,
  });

  return {
    ...query,
    refresh: () => setRefreshToken((current) => current + 1),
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
