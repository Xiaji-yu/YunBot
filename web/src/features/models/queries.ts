import {
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import {
  mutateLlmProvider,
  mutateSearchProvider,
  type LlmProviderInput,
  type SearchProviderInput,
} from "../../lib/api/providers";
import { queryKeys } from "../../lib/queryKeys";

function useInvalidateConfig() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.settings });
    void queryClient.invalidateQueries({ queryKey: queryKeys.overview });
  };
}

export function useLlmProviderMutation() {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (input: LlmProviderInput) => mutateLlmProvider(input),
    onSuccess: (result) => {
      if ("action" in result) invalidate();
    },
  });
}

export function useSearchProviderMutation() {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (input: SearchProviderInput) => mutateSearchProvider(input),
    onSuccess: (result) => {
      if ("action" in result) invalidate();
    },
  });
}

export type { LlmProviderInput, SearchProviderInput };
