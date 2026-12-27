import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { visiblePolling } from "../../../lib/polling";
import { queryKeys } from "../../../lib/queryKeys";
import { getNudgeState, runNudge, saveNudge } from "./api";
import type {
  NudgeRunInput,
  NudgeRunPreviewResponse,
  NudgeRunResult,
  NudgeSaveInput,
  NudgeSavePreviewResponse,
  NudgeSaveResult,
} from "./types";

export const nudgeQueryKey = ["automation", "nudge"] as const;

export function useNudgeQuery() {
  return useQuery({
    queryKey: nudgeQueryKey,
    queryFn: ({ signal }) => getNudgeState(signal),
    refetchInterval: visiblePolling(10_000),
    refetchIntervalInBackground: false,
  });
}

export function useNudgeSaveMutation() {
  const queryClient = useQueryClient();
  return useMutation<NudgeSavePreviewResponse | NudgeSaveResult, Error, NudgeSaveInput>({
    mutationFn: (input) => saveNudge(input),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: nudgeQueryKey });
      void queryClient.invalidateQueries({ queryKey: queryKeys.overview });
    },
  });
}

export function useNudgeRunMutation() {
  const queryClient = useQueryClient();
  return useMutation<NudgeRunPreviewResponse | NudgeRunResult, Error, NudgeRunInput>({
    mutationFn: (input) => runNudge(input),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: nudgeQueryKey });
      void queryClient.invalidateQueries({ queryKey: queryKeys.overview });
    },
  });
}
