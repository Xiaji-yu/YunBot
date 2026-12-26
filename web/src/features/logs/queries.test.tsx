import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getLogWindow } from "./api";
import { createLogLine, createLogWindowFixture } from "./fixtures";
import { useLogFeed, type UseLogFeedOptions } from "./queries";
import type { LogWindowResponse } from "./types";

vi.mock("./api", () => ({
  getLogFiles: vi.fn(),
  getLogWindow: vi.fn(),
}));

let visibility: DocumentVisibilityState = "visible";

function setVisibility(next: DocumentVisibilityState) {
  visibility = next;
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => visibility,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

const baseOptions: UseLogFeedOptions = {
  file: "agent.log",
  level: undefined,
  module: undefined,
  grep: undefined,
  bytes: 65536,
  autoRefresh: false,
};

async function flushMicrotasks() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
}

describe("useLogFeed", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setVisibility("visible");
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("loads the initial window and appends incrementally using the byte cursor", async () => {
    vi.useFakeTimers();
    const lineA = createLogLine({ msg: "first" });
    const lineB = createLogLine({ msg: "second" });
    const lineC = createLogLine({ msg: "reset" });
    vi.mocked(getLogWindow)
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: [lineA],
          start_offset: 0,
          end_offset: 10,
          returned: 1,
        }),
      )
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: [lineB],
          start_offset: 10,
          end_offset: 25,
          returned: 1,
        }),
      )
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: [lineC],
          start_offset: 25,
          end_offset: 30,
          returned: 1,
          reset: true,
        }),
      );

    const { result } = renderHook(() =>
      useLogFeed({ ...baseOptions, autoRefresh: true }),
    );

    await flushMicrotasks();

    expect(getLogWindow).toHaveBeenCalledTimes(1);
    expect(getLogWindow).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({ file: "agent.log", bytes: 65536, after: 0 }),
      expect.any(AbortSignal),
    );
    expect(result.current.lines.map((line) => line.msg)).toEqual(["first"]);
    expect(result.current.meta?.endOffset).toBe(10);
    expect(result.current.hasLoaded).toBe(true);
    expect(result.current.isInitialLoading).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(getLogWindow).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ file: "agent.log", after: 10 }),
      expect.any(AbortSignal),
    );
    expect(result.current.lines.map((line) => line.msg)).toEqual(["first", "second"]);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(getLogWindow).toHaveBeenNthCalledWith(
      3,
      expect.objectContaining({ after: 25 }),
      expect.any(AbortSignal),
    );
    expect(result.current.lines.map((line) => line.msg)).toEqual(["reset"]);
    expect(result.current.meta?.reset).toBe(true);
  });

  it("retains the cursor and keeps errors visible when HTTP 200 has no end_offset", async () => {
    vi.useFakeTimers();
    const failedWindow = createLogWindowFixture({
      lines: [],
      errors: ["read: OSError"],
      size: 200,
      start_offset: undefined,
      end_offset: undefined,
      returned: 0,
    });
    vi.mocked(getLogWindow)
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: [createLogLine({ msg: "initial" })],
          end_offset: 100,
          returned: 1,
        }),
      )
      .mockResolvedValueOnce(failedWindow)
      .mockResolvedValueOnce(failedWindow);

    const { result } = renderHook(() =>
      useLogFeed({ ...baseOptions, autoRefresh: true }),
    );
    await flushMicrotasks();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getLogWindow).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ after: 100 }),
      expect.any(AbortSignal),
    );
    expect(result.current.errors).toEqual(["read: OSError"]);
    expect(result.current.meta?.endOffset).toBeUndefined();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getLogWindow).toHaveBeenNthCalledWith(
      3,
      expect.objectContaining({ after: 100 }),
      expect.any(AbortSignal),
    );
    expect(result.current.errors).toEqual(["read: OSError"]);
  });

  it("resets the cursor and replaces lines when filters change", async () => {
    vi.useFakeTimers();
    const first = createLogLine({ msg: "original" });
    const filtered = createLogLine({ msg: "filtered" });
    vi.mocked(getLogWindow)
      .mockResolvedValueOnce(
        createLogWindowFixture({ lines: [first], end_offset: 100, returned: 1 }),
      )
      .mockResolvedValueOnce(
        createLogWindowFixture({ lines: [filtered], end_offset: 50, returned: 1 }),
      );

    const { result, rerender } = renderHook(
      ({ grep }: { grep: string }) =>
        useLogFeed({ ...baseOptions, grep: grep || undefined }),
      { initialProps: { grep: "" } },
    );

    await flushMicrotasks();
    expect(result.current.lines.map((line) => line.msg)).toEqual(["original"]);

    rerender({ grep: "boom" });
    await flushMicrotasks();

    expect(getLogWindow).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ grep: "boom", after: 0 }),
      expect.any(AbortSignal),
    );
    expect(result.current.lines.map((line) => line.msg)).toEqual(["filtered"]);
    expect(result.current.meta?.endOffset).toBe(50);
  });

  it("keeps only the newest 3000 lines when appending", async () => {
    vi.useFakeTimers();
    const initialLines = Array.from({ length: 2500 }, (_, index) =>
      createLogLine({ msg: `line-${index}` }),
    );
    const appendedLines = Array.from({ length: 1000 }, (_, index) =>
      createLogLine({ msg: `line-${2500 + index}` }),
    );
    vi.mocked(getLogWindow)
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: initialLines,
          end_offset: 2500,
          returned: initialLines.length,
        }),
      )
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: appendedLines,
          end_offset: 3500,
          returned: appendedLines.length,
        }),
      );

    const { result } = renderHook(() =>
      useLogFeed({ ...baseOptions, autoRefresh: true }),
    );
    await flushMicrotasks();
    expect(result.current.lines).toHaveLength(2500);
    const retainedId = result.current.lines[500].id;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(result.current.lines).toHaveLength(3000);
    expect(result.current.lines[0].msg).toBe("line-500");
    expect(result.current.lines[0].id).toBe(retainedId);
    expect(result.current.lines[2999].msg).toBe("line-3499");
    expect(new Set(result.current.lines.map((line) => line.id)).size).toBe(3000);
  });

  it("does not overlap requests while an incremental request is in flight", async () => {
    vi.useFakeTimers();
    let resolveInitial!: (value: LogWindowResponse) => void;
    const initialPromise = new Promise<LogWindowResponse>((resolve) => {
      resolveInitial = resolve;
    });
    vi.mocked(getLogWindow)
      .mockReturnValueOnce(initialPromise)
      .mockResolvedValueOnce(
        createLogWindowFixture({ lines: [createLogLine({ msg: "later" })], end_offset: 20 }),
      );

    renderHook(() => useLogFeed({ ...baseOptions, autoRefresh: true }));
    await flushMicrotasks();
    expect(getLogWindow).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000);
    });
    expect(getLogWindow).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveInitial(
        createLogWindowFixture({
          lines: [createLogLine({ msg: "initial" })],
          end_offset: 10,
          returned: 1,
        }),
      );
      await Promise.resolve();
    });
    await flushMicrotasks();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getLogWindow).toHaveBeenCalledTimes(2);
    expect(getLogWindow).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ after: 10 }),
      expect.any(AbortSignal),
    );
  });

  it("polls only while the document is visible", async () => {
    vi.useFakeTimers();
    vi.mocked(getLogWindow).mockResolvedValue(
      createLogWindowFixture({ lines: [createLogLine()], end_offset: 10, returned: 1 }),
    );

    const { result } = renderHook(() =>
      useLogFeed({ ...baseOptions, autoRefresh: true }),
    );
    await flushMicrotasks();
    expect(getLogWindow).toHaveBeenCalledTimes(1);
    expect(result.current.isVisible).toBe(true);

    act(() => {
      setVisibility("hidden");
    });
    await flushMicrotasks();
    expect(result.current.isVisible).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000);
    });
    expect(getLogWindow).toHaveBeenCalledTimes(1);

    act(() => {
      setVisibility("visible");
    });
    await flushMicrotasks();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getLogWindow).toHaveBeenCalledTimes(2);
  });

  it("stops auto refresh when the option is disabled", async () => {
    vi.useFakeTimers();
    vi.mocked(getLogWindow).mockResolvedValue(
      createLogWindowFixture({ lines: [createLogLine()], end_offset: 10, returned: 1 }),
    );

    const { rerender } = renderHook(
      ({ auto }: { auto: boolean }) =>
        useLogFeed({ ...baseOptions, autoRefresh: auto }),
      { initialProps: { auto: true } },
    );
    await flushMicrotasks();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getLogWindow).toHaveBeenCalledTimes(2);

    rerender({ auto: false });
    await flushMicrotasks();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000);
    });
    expect(getLogWindow).toHaveBeenCalledTimes(2);
  });

  it("retains partial errors and recovers after a refresh", async () => {
    vi.useFakeTimers();
    vi.mocked(getLogWindow)
      .mockRejectedValueOnce(new Error("network down"))
      .mockResolvedValueOnce(
        createLogWindowFixture({
          lines: [createLogLine({ msg: "recovered" })],
          errors: ["grep: ignored"],
          end_offset: 30,
          returned: 1,
        }),
      );

    const { result } = renderHook(() => useLogFeed(baseOptions));
    await flushMicrotasks();

    expect(result.current.error?.message).toBe("network down");
    expect(result.current.hasLoaded).toBe(false);
    expect(result.current.lines).toEqual([]);

    await act(async () => {
      result.current.refresh();
    });
    await flushMicrotasks();

    expect(getLogWindow).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ after: 0 }),
      expect.any(AbortSignal),
    );
    expect(result.current.error).toBeNull();
    expect(result.current.errors).toEqual(["grep: ignored"]);
    expect(result.current.lines.map((line) => line.msg)).toEqual(["recovered"]);
    expect(result.current.meta?.returned).toBe(1);
  });
});
