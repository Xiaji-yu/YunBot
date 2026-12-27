import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { visiblePolling } from "../../lib/polling";
import { getPersonaDetail, getPersonas, mutatePersona } from "./api";
import type { PersonaMutationInput } from "./types";

const personaKeys = {
  all: ["personas"] as const,
  detail: (name: string, session: number) => ["personas", "detail", name, session] as const,
};

export function usePersonasQuery() {
  return useQuery({
    queryKey: personaKeys.all,
    queryFn: ({ signal }) => getPersonas(signal),
    refetchInterval: visiblePolling(5_000),
    refetchIntervalInBackground: false,
  });
}

export function usePersonaDetailQuery(name: string | null, session: number) {
  return useQuery({
    queryKey: personaKeys.detail(name ?? "", session),
    queryFn: ({ signal }) => getPersonaDetail(name ?? "", signal),
    enabled: name !== null,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
}

export function usePersonaMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: PersonaMutationInput) => mutatePersona(input),
    onSuccess: (result) => {
      if ("need_confirm" in result) return;
      void queryClient.invalidateQueries({ queryKey: personaKeys.all });
      void queryClient.invalidateQueries({ queryKey: ["overview"] });
    },
  });
}
