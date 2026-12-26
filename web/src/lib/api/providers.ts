import { api } from "./client";
import type {
  LlmProvider,
  LlmProviderAction,
  LlmProviderMutationResult,
  ProviderConfirmation,
  SearchProvider,
  SearchProviderAction,
  SearchProviderMutationResult,
} from "./types";

export interface LlmProviderInput {
  action: LlmProviderAction;
  id?: string;
  ids?: string[];
  provider?: Partial<LlmProvider> & { api_key?: string };
  expected_rev?: string;
  clear_key?: boolean;
  confirm_token?: string;
  confirm_nonce?: string;
}

export interface SearchProviderInput {
  action: SearchProviderAction;
  id?: string;
  ids?: string[];
  provider?: Partial<SearchProvider> & { api_key?: string };
  expected_rev?: string;
  clear_key?: boolean;
  confirm_token?: string;
  confirm_nonce?: string;
}

export function mutateLlmProvider(input: LlmProviderInput, signal?: AbortSignal) {
  return api.post<ProviderConfirmation | LlmProviderMutationResult>(
    "/settings/llm/providers",
    input,
    signal,
  );
}

export function mutateSearchProvider(
  input: SearchProviderInput,
  signal?: AbortSignal,
) {
  return api.post<ProviderConfirmation | SearchProviderMutationResult>(
    "/settings/search/providers",
    input,
    signal,
  );
}
