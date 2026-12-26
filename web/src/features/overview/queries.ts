import { useQuery, type Query } from "@tanstack/react-query";
import { getOverview } from "../../lib/api/overview";
import type { OverviewPayload } from "../../lib/api/types";
import { visiblePolling } from "../../lib/polling";
import { queryKeys } from "../../lib/queryKeys";

const overviewPolling = visiblePolling(5_000) as (
  query: Query<OverviewPayload, Error, OverviewPayload, readonly unknown[]>,
) => number | false;

export function useOverviewQuery() {
  return useQuery({
    queryKey: queryKeys.overview,
    queryFn: ({ signal }) => getOverview(signal),
    refetchInterval: overviewPolling,
    refetchIntervalInBackground: false,
  });
}
