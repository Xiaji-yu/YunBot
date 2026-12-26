import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useLlmProviderMutation, useSearchProviderMutation } from "./queries";

const mocks = vi.hoisted(() => ({
  mutateLlmProvider: vi.fn(),
  mutateSearchProvider: vi.fn(),
}));

vi.mock("../../lib/api/providers", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api/providers")>();
  return {
    ...actual,
    mutateLlmProvider: mocks.mutateLlmProvider,
    mutateSearchProvider: mocks.mutateSearchProvider,
  };
});

function wrapperFor(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

describe("provider mutation queries", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("does not invalidate settings/overview on need_confirm and clears mutation variables", async () => {
    mocks.mutateLlmProvider.mockResolvedValue({
      need_confirm: true,
      confirm_token: "token",
      confirm_nonce: "nonce",
      expires_in: 300,
      action: "save",
      preview: { id: "main" },
    });
    const client = new QueryClient();
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useLlmProviderMutation(), {
      wrapper: wrapperFor(client),
    });

    await act(async () => {
      await result.current.mutateAsync({
        action: "save",
        provider: { name: "Main", api_key: "sk-not-retained" },
      });
    });

    await waitFor(() => {
      expect(result.current.isIdle).toBe(true);
    });
    expect(invalidateSpy).not.toHaveBeenCalled();
    expect(result.current.variables).toBeUndefined();

    // 真正写入成功后才失效配置查询
    mocks.mutateLlmProvider.mockResolvedValue({
      ok: true,
      action: "save",
      active: "main",
      providers: [],
    });
    await act(async () => {
      await result.current.mutateAsync({ action: "save", provider: { name: "Main" } });
    });
    expect(invalidateSpy).toHaveBeenCalled();
    expect(result.current.variables).toBeUndefined();
  });

  it("clears search mutation variables after failure without leaking key", async () => {
    mocks.mutateSearchProvider.mockRejectedValue(new Error("offline"));
    const client = new QueryClient();
    const { result } = renderHook(() => useSearchProviderMutation(), {
      wrapper: wrapperFor(client),
    });
    await expect(
      result.current.mutateAsync({
        action: "save",
        provider: { name: "S", api_key: "sk-search-secret" },
      }),
    ).rejects.toThrow("offline");
    await waitFor(() => {
      expect(result.current.variables).toBeUndefined();
    });
  });
});
