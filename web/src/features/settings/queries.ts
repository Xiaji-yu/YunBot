import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  getSettings,
  previewSetting,
  writeSetting,
  type SettingWriteInput,
} from "../../lib/api/settings";
import { visiblePolling } from "../../lib/polling";
import { queryKeys } from "../../lib/queryKeys";

export function useSettingsQuery(pollMs?: number, enabled = true) {
  return useQuery({
    queryKey: queryKeys.settings,
    queryFn: ({ signal }) => getSettings(signal),
    enabled,
    refetchInterval: pollMs ? visiblePolling(pollMs) : false,
    refetchIntervalInBackground: false,
  });
}

export function usePreviewSetting() {
  return useMutation({
    mutationFn: (input: Parameters<typeof previewSetting>[0]) => previewSetting(input),
  });
}

export function useWriteSetting() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: SettingWriteInput) => writeSetting(input),
    onSuccess: (result) => {
      if ("ok" in result) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.settings });
        void queryClient.invalidateQueries({ queryKey: queryKeys.overview });
      }
    },
  });
}

export type { SettingWriteInput };
