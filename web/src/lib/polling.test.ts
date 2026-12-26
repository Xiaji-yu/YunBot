import { QueryClient, QueryObserver, type Query } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { visiblePolling } from "./polling";

function queryWith(data: unknown): Query<unknown> {
  return { state: { data } } as Query<unknown>;
}

afterEach(() => vi.restoreAllMocks());

describe("visiblePolling", () => {
  it("keeps the interval data-driven while the page is visible", () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    expect(visiblePolling(5_000)(queryWith({ ok: true }))).toBe(5_000);
  });

  it("keeps the interval after hidden data arrives so focus can restart it", () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    expect(visiblePolling(5_000)(queryWith({ ok: true }))).toBe(5_000);
  });

  it("does not start polling before the first response", () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    expect(visiblePolling(5_000)(queryWith(undefined))).toBe(false);
  });

  it("does not start polling before a hidden first response", () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    expect(visiblePolling(5_000)(queryWith(undefined))).toBe(false);
  });

  it("resumes polling when visibility returns after a hidden first load", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "hidden";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
    document.dispatchEvent(new Event("visibilitychange"));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const queryFn = vi.fn().mockResolvedValue("loaded");
    const observer = new QueryObserver(client, {
      queryKey: ["visibility-polling"],
      queryFn,
      refetchInterval: visiblePolling(1_000),
      refetchIntervalInBackground: false,
    });
    const unsubscribe = observer.subscribe(() => undefined);

    try {
      await vi.advanceTimersByTimeAsync(0);
      expect(queryFn).toHaveBeenCalledTimes(1);
      expect(observer.getCurrentResult().data).toBe("loaded");

      await vi.advanceTimersByTimeAsync(5_000);
      expect(queryFn).toHaveBeenCalledTimes(1);

      visibility = "visible";
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(1_000);
      expect(queryFn).toHaveBeenCalledTimes(2);
    } finally {
      unsubscribe();
      client.clear();
      visibility = "visible";
      document.dispatchEvent(new Event("visibilitychange"));
      vi.useRealTimers();
    }
  });
});
