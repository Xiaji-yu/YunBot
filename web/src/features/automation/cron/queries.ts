import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { visiblePolling } from "../../../lib/polling";
import { queryKeys } from "../../../lib/queryKeys";
import {
  confirmCron,
  getCronList,
  previewCron,
} from "./api";
import type { CronConfirmInput, CronPreviewInput } from "./types";

export const cronQueryKey = ["automation", "cron"] as const;

export function useCronQuery() {
  return useQuery({
    queryKey: cronQueryKey,
    queryFn: ({ signal }) => getCronList(signal),
    refetchInterval: visiblePolling(10_000),
    refetchIntervalInBackground: false,
  });
}

export function useCronPreviewMutation() {
  return useMutation({
    mutationFn: (input: CronPreviewInput) => previewCron(input),
  });
}

export function useCronConfirmMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: CronConfirmInput) => confirmCron(input),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: cronQueryKey });
      void queryClient.invalidateQueries({ queryKey: queryKeys.overview });
    },
  });
}
