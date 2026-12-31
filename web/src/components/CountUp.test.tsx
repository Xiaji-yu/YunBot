import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { CountUp } from "./CountUp";

const format = (value: number) => value.toLocaleString("zh-CN");
const FRAME_MS = 16;

type ObserverRecord = {
  callback: IntersectionObserverCallback;
  disconnect: Mock<() => void>;
  observed: Element[];
};

/** observe() 时立即回调的 IntersectionObserver 替身；返回每个实例的记录。 */
function stubIntersectionObserver(isIntersecting: boolean) {
  const records: ObserverRecord[] = [];
  class FakeIntersectionObserver {
    private readonly record: ObserverRecord;

    constructor(callback: IntersectionObserverCallback) {
      this.record = { callback, disconnect: vi.fn(), observed: [] };
      records.push(this.record);
    }

    observe(target: Element) {
      this.record.observed.push(target);
      this.record.callback(
        [{ isIntersecting, target } as IntersectionObserverEntry],
        this as unknown as IntersectionObserver,
      );
    }

    unobserve() {}

    disconnect() {
      this.record.disconnect();
    }

    takeRecords(): IntersectionObserverEntry[] {
      return [];
    }
  }
  vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
  return records;
}

/** 由 fake timers 驱动的 rAF 替身；回调时间戳取自被 fake 的 Date.now()。 */
function stubAnimationFrames() {
  const pending = new Map<number, ReturnType<typeof setTimeout>>();
  let nextId = 1;
  const request = vi.fn((callback: FrameRequestCallback) => {
    const id = nextId++;
    const timer = setTimeout(() => {
      pending.delete(id);
      callback(Date.now());
    }, FRAME_MS);
    pending.set(id, timer);
    return id;
  });
  const cancel = vi.fn((id: number) => {
    const timer = pending.get(id);
    if (timer === undefined) return;
    clearTimeout(timer);
    pending.delete(id);
  });
  vi.stubGlobal("requestAnimationFrame", request);
  vi.stubGlobal("cancelAnimationFrame", cancel);
  return { request, cancel };
}

function stubMatchMedia(matches: boolean) {
  const matchMedia = vi.fn((query: string) => ({ matches, media: query }) as MediaQueryList);
  vi.stubGlobal("matchMedia", matchMedia);
  return matchMedia;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("CountUp", () => {
  it("renders the final value when IntersectionObserver is unavailable", () => {
    vi.useFakeTimers();
    const { request } = stubAnimationFrames();
    stubMatchMedia(false);
    vi.stubGlobal("IntersectionObserver", undefined);
    expect(typeof IntersectionObserver).toBe("undefined");

    render(<CountUp value={18000} format={format} />);

    expect(screen.getByText("18,000")).toBeInTheDocument();
    expect(screen.getByText("18,000")).toHaveAttribute("data-count-up", "true");
    expect(request).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(screen.getByText("18,000")).toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });

  it("counts up once when the element enters the viewport", () => {
    vi.useFakeTimers();
    const { request } = stubAnimationFrames();
    stubMatchMedia(false);
    const observers = stubIntersectionObserver(true);

    render(<CountUp value={18000} format={format} />);

    // 首帧即终值；观察者只观察根 span 一次。
    expect(screen.getByText("18,000")).toBeInTheDocument();
    expect(observers).toHaveLength(1);
    expect(observers[0].observed).toHaveLength(1);
    expect(observers[0].observed[0]).toHaveAttribute("data-count-up", "true");

    // 递增中途：介于 0 与终值之间，且不再匹配终值文本。
    act(() => {
      vi.advanceTimersByTime(150);
    });
    expect(screen.queryByText("18,000")).not.toBeInTheDocument();
    const node = document.querySelector('[data-count-up="true"]') as HTMLElement;
    const mid = Number((node.textContent ?? "").replaceAll(",", ""));
    expect(mid).toBeGreaterThan(0);
    expect(mid).toBeLessThan(18_000);

    // 帧时间戳累计满 300ms 后写入终值并断开观察者。
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.getByText("18,000")).toBeInTheDocument();
    expect(observers[0].disconnect).toHaveBeenCalled();

    // 只播一次：结束后不再申请新帧。
    const frames = request.mock.calls.length;
    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(request.mock.calls.length).toBe(frames);
    expect(screen.getByText("18,000")).toBeInTheDocument();
  });

  it("renders the final value under reduced motion", () => {
    vi.useFakeTimers();
    const { request } = stubAnimationFrames();
    stubMatchMedia(true);
    const observers = stubIntersectionObserver(true);

    render(<CountUp value={18000} format={format} />);

    expect(screen.getByText("18,000")).toBeInTheDocument();
    expect(observers).toHaveLength(0);
    expect(request).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(screen.getByText("18,000")).toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });

  it("does not replay when the value changes", () => {
    vi.useFakeTimers();
    const { request } = stubAnimationFrames();
    stubMatchMedia(false);
    stubIntersectionObserver(true);

    const { rerender } = render(<CountUp value={18000} format={format} />);
    act(() => {
      vi.advanceTimersByTime(350);
    });
    expect(screen.getByText("18,000")).toBeInTheDocument();
    const frames = request.mock.calls.length;

    rerender(<CountUp value={250} format={format} />);

    // 直接是新终值，且没有再进入 rAF。
    expect(screen.getByText("250")).toBeInTheDocument();
    expect(request.mock.calls.length).toBe(frames);

    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(screen.getByText("250")).toBeInTheDocument();
    expect(request.mock.calls.length).toBe(frames);
  });
});
