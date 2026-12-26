import { QueryClient, QueryObserver, focusManager } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { backupQueryKey, getBackup } from "./api";
import { createBackupFixture } from "./fixtures";
import { backupPolling } from "./queries";
import type { BackupResponse } from "./types";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, getBackup: vi.fn() };
});

type BackupQuery = { state: { data: unknown } };

function queryWith(data: unknown) {
  return { state: { data } } as BackupQuery as Parameters<typeof backupPolling>[0];
}

function setVisibility(value: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value,
  });
}

afterEach(() => {
  setVisibility("visible");
  focusManager.setFocused(undefined);
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("backup polling", () => {
  it("waits for the first snapshot before scheduling polls", () => {
    setVisibility("visible");
    expect(backupPolling(queryWith(undefined))).toBe(false);
  });

  it("defends against 2xx null or malformed snapshots", () => {
    expect(backupPolling(queryWith(null))).toBe(false);
    expect(backupPolling(queryWith({}))).toBe(false);
    expect(backupPolling(queryWith({ job: null }))).toBe(false);
    expect(backupPolling(queryWith({ job: "bad" }))).toBe(false);
  });

  it("returns the interval even while hidden so background behavior controls pausing", () => {
    setVisibility("hidden");
    expect(backupPolling(queryWith(createBackupFixture()))).toBe(30_000);
    const running = createBackupFixture();
    running.job.running = true;
    expect(backupPolling(queryWith(running))).toBe(5_000);
  });

  it("polls every five seconds while a backup job is running", () => {
    setVisibility("visible");
    const data = createBackupFixture();
    data.job.running = true;
    expect(backupPolling(queryWith(data))).toBe(5_000);
  });

  it("polls every thirty seconds while idle", () => {
    setVisibility("visible");
    expect(backupPolling(queryWith(createBackupFixture()))).toBe(30_000);
  });

  it("resumes polling after the first snapshot arrives while unfocused", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.mocked(getBackup);
    fetchMock.mockResolvedValue(createBackupFixture());
    focusManager.setFocused(false);

    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity } },
    });
    const observer = new QueryObserver<BackupResponse>(client, {
      queryKey: backupQueryKey,
      queryFn: ({ signal }) => getBackup(signal),
      refetchInterval: backupPolling,
      refetchIntervalInBackground: false,
    });
    const unsubscribe = observer.subscribe(() => undefined);
    try {
      await vi.advanceTimersByTimeAsync(0);
      expect(fetchMock).toHaveBeenCalledTimes(1);

      await vi.advanceTimersByTimeAsync(60_000);
      expect(fetchMock).toHaveBeenCalledTimes(1);

      focusManager.setFocused(true);
      await vi.advanceTimersByTimeAsync(31_000);
      expect(fetchMock.mock.calls.length).toBeGreaterThan(1);
    } finally {
      unsubscribe();
      client.clear();
      focusManager.setFocused(undefined);
    }
  });
});
