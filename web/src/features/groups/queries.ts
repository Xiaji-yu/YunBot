import { useQuery, type Query } from "@tanstack/react-query";
import { visiblePolling } from "../../lib/polling";
import { getGroupStats } from "./api";
import type { GroupStatsPayload } from "./types";

const groupStatsKey = ["group-stats"] as const;

const groupStatsPolling = visiblePolling(60_000) as (
  query: Query<GroupStatsPayload, Error, GroupStatsPayload, readonly unknown[]>,
) => number | false;

export function useGroupStatsQuery() {
  return useQuery({
    queryKey: groupStatsKey,
    queryFn: ({ signal }) => getGroupStats(signal),
    refetchInterval: groupStatsPolling,
    refetchIntervalInBackground: false,
  });
}
