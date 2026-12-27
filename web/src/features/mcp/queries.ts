import { useMutation, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "../../lib/queryKeys";
import { mutateMcpServer } from "./api";
import type { McpMutationInput } from "./types";

export function useMcpServerMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: McpMutationInput) => mutateMcpServer(input),
    onSuccess: (result) => {
      if ("need_confirm" in result) return;
      if ("action" in result) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.settings });
        void queryClient.invalidateQueries({ queryKey: queryKeys.overview });
      }
    },
  });
}
