import { useCallback } from "react";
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
import type {
  LlmProviderMutationResult,
  ProviderConfirmation,
  SearchProviderMutationResult,
} from "../../lib/api/types";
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
  const mutation = useMutation<
    ProviderConfirmation | LlmProviderMutationResult,
    Error,
    LlmProviderInput
  >({
    mutationFn: (input: LlmProviderInput) => mutateLlmProvider(input),
    gcTime: 0,
    onSuccess: (result) => {
      // L14：need_confirm 也带 action 字段，第一阶段只发挑战并未写配置，
      // 不得触发 settings/overview 失效。
      if ("need_confirm" in result) return;
      if ("action" in result) invalidate();
    },
  });
  const { mutateAsync, reset } = mutation;
  const mutateWithoutKeyRetention = useCallback(
    async (input: LlmProviderInput) => {
      try {
        return await mutateAsync(input);
      } finally {
        // 不把包含 api_key 的 mutation variables 留在页面挂载期间的 mutation cache。
        reset();
      }
    },
    [mutateAsync, reset],
  );
  return { ...mutation, mutateAsync: mutateWithoutKeyRetention };
}

export function useSearchProviderMutation() {
  const invalidate = useInvalidateConfig();
  const mutation = useMutation<
    ProviderConfirmation | SearchProviderMutationResult,
    Error,
    SearchProviderInput
  >({
    mutationFn: (input: SearchProviderInput) => mutateSearchProvider(input),
    gcTime: 0,
    onSuccess: (result) => {
      if ("need_confirm" in result) return;
      if ("action" in result) invalidate();
    },
  });
  const { mutateAsync, reset } = mutation;
  const mutateWithoutKeyRetention = useCallback(
    async (input: SearchProviderInput) => {
      try {
        return await mutateAsync(input);
      } finally {
        reset();
      }
    },
    [mutateAsync, reset],
  );
  return { ...mutation, mutateAsync: mutateWithoutKeyRetention };
}

export type { LlmProviderInput, SearchProviderInput };
