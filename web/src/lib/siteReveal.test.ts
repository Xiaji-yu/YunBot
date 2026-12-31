import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SITE_REVEAL_BLOCK_CLASS,
  SITE_REVEAL_EDGE_STAGGER_MS,
  SITE_REVEAL_GUIDE_CLASS,
  SITE_REVEAL_GUIDE_DRAW_MS,
  SITE_REVEAL_GUIDE_EXIT_MS,
  SITE_REVEAL_GUIDE_HOLD_MS,
  SITE_REVEAL_OVERLAY_ATTR,
  SITE_REVEAL_TRACE_CLASS,
  playSiteReveal,
  siteRevealBoxStaggerMs,
  siteRevealSchedule,
} from "./siteReveal";

function rect(left: number, top: number, width: number, height: number): DOMRect {
  return {
    x: left,
    y: top,
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
    toJSON: () => ({}),
  } as DOMRect;
}

function stubReducedMotion(matches: boolean) {
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches }));
}

function stubRect(element: HTMLElement, value: DOMRect) {
  Object.defineProperty(element, "getBoundingClientRect", {
    configurable: true,
    value: () => value,
  });
}

function setupShell() {
  const shell = document.createElement("div");
  shell.innerHTML = `
    <aside data-site-reveal-block="sidebar"></aside>
    <header data-site-reveal-block="topbar"></header>
    <main><div data-site-reveal-root=""></div></main>
  `;
  document.body.appendChild(shell);
  const sidebar = shell.querySelector<HTMLElement>('[data-site-reveal-block="sidebar"]')!;
  const topbar = shell.querySelector<HTMLElement>('[data-site-reveal-block="topbar"]')!;
  const routeView = shell.querySelector<HTMLElement>("main")!;
  stubRect(sidebar, rect(0, 0, 240, 700));
  stubRect(topbar, rect(240, 0, 1000, 64));
  return { shell, sidebar, topbar, routeView };
}

function setViewport(width: number, height: number) {
  Object.defineProperty(window, "innerWidth", { configurable: true, value: width });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: height });
}

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  setViewport(1024, 768);
});

describe("playSiteReveal", () => {
  it("sweeps full-screen guide lines that ink the UI edges and then exit", () => {
    vi.useFakeTimers();
    stubReducedMotion(false);
    const { shell, sidebar, topbar, routeView } = setupShell();
    const onDone = vi.fn();

    const stop = playSiteReveal({ shell, routeView, onDone });
    const schedule = siteRevealSchedule(2);

    expect(shell.dataset.siteReveal).toBe("active");
    const overlay = document.querySelector<HTMLElement>(`[${SITE_REVEAL_OVERLAY_ATTR}]`);
    expect(overlay).not.toBeNull();
    const guides = Array.from(overlay!.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_GUIDE_CLASS}`));
    const traces = Array.from(overlay!.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_TRACE_CLASS}`));
    // 顶栏右半超出屏幕宽：横向边按屏幕宽分成两段，各有一条一屏长的构建线。
    expect(guides).toHaveLength(10);
    expect(traces).toHaveLength(10);

    // 横向构建线从最左侧进入、贯穿一屏、到最右侧离场（中心线压在 1px 边框中间）。
    expect(guides[0].getAttribute("d")).toBe("M -40.0 0.5 L 1064.0 0.5");
    // 纵向构建线从最上方进入、贯穿一屏、到最下方离场。
    expect(guides[2].getAttribute("d")).toBe("M 0.5 -40.0 L 0.5 808.0");
    // 构建线长度固定为屏幕尺寸（屏幕 1024×768 + 两端 40px 进场/离场余量）。
    for (const guide of guides) {
      const match = /^M ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+)$/.exec(
        guide.getAttribute("d") ?? "",
      )!;
      const length = Math.hypot(
        Number(match[3]) - Number(match[1]),
        Number(match[4]) - Number(match[2]),
      );
      expect([window.innerWidth + 80, window.innerHeight + 80]).toContain(length);
    }
    // 痕迹只落在 UI 边所在的区间。
    expect(traces[0].getAttribute("d")).toBe("M 0.0 0.5 L 240.0 0.5");
    expect(traces[2].getAttribute("d")).toBe("M 0.5 0.0 L 0.5 700.0");

    for (const guide of guides) {
      expect(guide.style.getPropertyValue("--guide-len")).not.toBe("");
      expect(guide.style.getPropertyValue("--guide-out-offset")).toMatch(/^-\d+px$/);
      expect(guide.style.getPropertyValue("--guide-out-delay")).not.toBe("");
      expect(guide.style.getPropertyValue("--line-width")).toBe("1px");
    }
    for (const trace of traces) {
      expect(trace.style.getPropertyValue("--trace-len")).not.toBe("");
      expect(trace.style.getPropertyValue("--trace-delay")).not.toBe("");
      expect(trace.style.getPropertyValue("--line-width")).toBe("1px");
    }

    expect(sidebar.classList.contains(SITE_REVEAL_BLOCK_CLASS)).toBe(true);
    expect(topbar.classList.contains(SITE_REVEAL_BLOCK_CLASS)).toBe(true);
    expect(sidebar.getAttribute("data-site-reveal-hidden")).toBe("true");
    expect(sidebar.style.transitionDelay).not.toBe("");
    expect(shell).toHaveAttribute("data-site-reveal-blank", "true");

    // 构建线还在走：主页面保持空白，文本不能提前出现。
    vi.advanceTimersByTime(schedule.textAtMs - 1);
    expect(sidebar.getAttribute("data-site-reveal-hidden")).toBe("true");
    expect(overlay).not.toHaveAttribute("data-leaving", "true");
    expect(onDone).not.toHaveBeenCalled();

    // 构建线全部离场后才显示文本。
    vi.advanceTimersByTime(1);
    expect(shell).not.toHaveAttribute("data-site-reveal-blank");
    expect(sidebar.getAttribute("data-site-reveal-hidden")).toBeNull();
    expect(overlay).not.toHaveAttribute("data-leaving", "true");

    vi.advanceTimersByTime(schedule.fadeAtMs - schedule.textAtMs);
    expect(overlay).toHaveAttribute("data-leaving", "true");
    expect(onDone).not.toHaveBeenCalled();

    vi.advanceTimersByTime(schedule.totalMs - schedule.fadeAtMs);
    expect(document.querySelector(`[${SITE_REVEAL_OVERLAY_ATTR}]`)).toBeNull();
    expect(sidebar.classList.contains(SITE_REVEAL_BLOCK_CLASS)).toBe(false);
    expect(sidebar.style.transitionDelay).toBe("");
    expect(shell).not.toHaveAttribute("data-site-reveal-blank");
    expect(shell.dataset.siteReveal).toBeUndefined();
    expect(onDone).toHaveBeenCalledTimes(1);

    stop();
  });

  it("matches each edge's real border width and aligns the line on the border", () => {
    vi.useFakeTimers();
    stubReducedMotion(false);
    const { shell, sidebar, routeView } = setupShell();
    sidebar.style.borderTopStyle = "solid";
    sidebar.style.borderTopWidth = "2px";
    sidebar.style.borderLeftStyle = "solid";
    sidebar.style.borderLeftWidth = "3px";
    const onDone = vi.fn();

    playSiteReveal({ shell, routeView, onDone });

    const overlay = document.querySelector<HTMLElement>(`[${SITE_REVEAL_OVERLAY_ATTR}]`)!;
    const guides = Array.from(overlay.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_GUIDE_CLASS}`));
    const traces = Array.from(overlay.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_TRACE_CLASS}`));
    // 上边 2px：线宽 2px，中心线内缩 1px。
    expect(guides[0].style.getPropertyValue("--line-width")).toBe("2px");
    expect(traces[0].style.getPropertyValue("--line-width")).toBe("2px");
    expect(traces[0].getAttribute("d")).toBe("M 0.0 1.0 L 240.0 1.0");
    // 左边 3px：线宽 3px，中心线内缩 1.5px。
    expect(guides[2].style.getPropertyValue("--line-width")).toBe("3px");
    expect(traces[2].style.getPropertyValue("--line-width")).toBe("3px");
    expect(traces[2].getAttribute("d")).toBe("M 1.5 0.0 L 1.5 700.0");

    vi.advanceTimersByTime(siteRevealSchedule(2).totalMs);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("includes blocks below the initial viewport in the document overlay", () => {
    vi.useFakeTimers();
    stubReducedMotion(false);
    const { shell, routeView } = setupShell();
    const trend = document.createElement("article");
    stubRect(trend, rect(300, 2100, 600, 320));
    routeView.appendChild(trend);
    const onDone = vi.fn();

    playSiteReveal({ shell, routeView, onDone });
    const schedule = siteRevealSchedule(3);

    const overlay = document.querySelector<HTMLElement>(`[${SITE_REVEAL_OVERLAY_ATTR}]`)!;
    const traces = Array.from(overlay.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_TRACE_CLASS}`));
    const guides = Array.from(overlay.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_GUIDE_CLASS}`));
    // 趋势区块跨两屏高：纵向边按屏幕高分成两段。
    expect(traces).toHaveLength(16);
    expect(guides).toHaveLength(16);
    // 第二屏（1536~2304）也有自己的纵向构建线，长度仍是一屏。
    expect(
      guides.some((guide) => guide.getAttribute("d")?.includes(" 1496.0 L ")),
    ).toBe(true);
    expect(trend.classList.contains(SITE_REVEAL_BLOCK_CLASS)).toBe(true);
    expect(trend.getAttribute("data-site-reveal-hidden")).toBe("true");
    expect(traces.some((trace) => trace.getAttribute("d")?.includes(" 2100.0 "))).toBe(true);
    const svg = overlay.querySelector("svg");
    expect(svg?.getAttribute("viewBox")).toBe("0 0 1024 2420");
    expect(overlay.style.height).toBe("2420px");

    vi.advanceTimersByTime(schedule.textAtMs);
    expect(trend.getAttribute("data-site-reveal-hidden")).toBeNull();
    vi.advanceTimersByTime(schedule.totalMs - schedule.textAtMs);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("uses a compact first-screen sweep with merged lines on phone and tablet widths", () => {
    vi.useFakeTimers();
    stubReducedMotion(false);
    setViewport(390, 844);
    const { shell, routeView } = setupShell();
    const first = document.createElement("article");
    stubRect(first, rect(12, 100, 351, 50));
    const second = document.createElement("article");
    stubRect(second, rect(12, 200, 351, 50));
    const below = document.createElement("article");
    stubRect(below, rect(12, 2000, 351, 300));
    routeView.append(first, second, below);
    const onDone = vi.fn();

    playSiteReveal({ shell, routeView, onDone });

    const overlay = document.querySelector<HTMLElement>(`[${SITE_REVEAL_OVERLAY_ATTR}]`)!;
    const guides = Array.from(overlay.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_GUIDE_CLASS}`));
    const traces = Array.from(overlay.querySelectorAll<SVGPathElement>(`.${SITE_REVEAL_TRACE_CLASS}`));

    // 共线的边合并：11 条构建线（7 横 + 4 竖），13 段痕迹。
    expect(guides).toHaveLength(11);
    expect(traces).toHaveLength(13);
    // 每根构建线仍然只有一屏长。
    for (const guide of guides) {
      const match = /^M ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+)$/.exec(
        guide.getAttribute("d") ?? "",
      )!;
      const length = Math.hypot(
        Number(match[3]) - Number(match[1]),
        Number(match[4]) - Number(match[2]),
      );
      expect([390 + 80, 844 + 80]).toContain(length);
    }
    // 首屏外（y=2000）的区块不画线；超出屏幕宽的边（x=1240.5）也不画。
    expect(
      [...guides, ...traces].some((path) => path.getAttribute("d")?.includes("2000.0")),
    ).toBe(false);
    expect(
      [...guides, ...traces].some((path) => path.getAttribute("d")?.includes("1239.5")),
    ).toBe(false);
    // 同一条竖线上的两段痕迹保持分离（不把中间空白连成一条）。
    expect(traces.filter((trace) => trace.getAttribute("d")?.startsWith("M 12.5 "))).toHaveLength(2);
    // 首屏外区块仍然先隐藏，等文本阶段一起淡入。
    expect(below.getAttribute("data-site-reveal-hidden")).toBe("true");

    vi.advanceTimersByTime(siteRevealSchedule(11).totalMs);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("skips immediately when reduced motion is requested", () => {
    vi.useFakeTimers();
    stubReducedMotion(true);
    const { shell, sidebar, routeView } = setupShell();
    const onDone = vi.fn();

    playSiteReveal({ shell, routeView, onDone });
    vi.advanceTimersByTime(1);

    expect(onDone).toHaveBeenCalledTimes(1);
    expect(document.querySelector(`[${SITE_REVEAL_OVERLAY_ATTR}]`)).toBeNull();
    expect(sidebar.classList.contains(SITE_REVEAL_BLOCK_CLASS)).toBe(false);
  });

  it("skips gracefully when no block has a measurable rect", () => {
    vi.useFakeTimers();
    stubReducedMotion(false);
    const { shell, routeView } = setupShell();
    // jsdom 下所有未桩的矩形都是 0；清除桩后模拟无布局信息的环境。
    Object.defineProperty(
      shell.querySelector('[data-site-reveal-block="sidebar"]')!,
      "getBoundingClientRect",
      { configurable: true, value: () => rect(0, 0, 0, 0) },
    );
    Object.defineProperty(
      shell.querySelector('[data-site-reveal-block="topbar"]')!,
      "getBoundingClientRect",
      { configurable: true, value: () => rect(0, 0, 0, 0) },
    );
    const onDone = vi.fn();

    playSiteReveal({ shell, routeView, onDone });
    vi.advanceTimersByTime(1);

    expect(onDone).toHaveBeenCalledTimes(1);
    expect(document.querySelector(`[${SITE_REVEAL_OVERLAY_ATTR}]`)).toBeNull();
  });

  it("waits for the initial loading panel to be replaced before tracing", async () => {
    vi.useFakeTimers();
    stubReducedMotion(false);
    const { shell, sidebar, routeView } = setupShell();
    const loading = document.createElement("div");
    loading.setAttribute("data-page-loading", "true");
    stubRect(loading, rect(300, 90, 600, 300));
    routeView.appendChild(loading);
    const onDone = vi.fn();

    playSiteReveal({ shell, routeView, onDone });
    expect(shell.dataset.siteReveal).toBe("pending");
    // 等待加载态替换期间整页就应是空白，否则新内容会先亮相再被清屏。
    expect(shell).toHaveAttribute("data-site-reveal-blank", "true");
    expect(document.querySelector(`[${SITE_REVEAL_OVERLAY_ATTR}]`)).toBeNull();
    expect(sidebar.getAttribute("data-site-reveal-hidden")).toBe("true");

    loading.remove();
    await Promise.resolve();
    await Promise.resolve();

    expect(shell.dataset.siteReveal).toBe("active");
    expect(document.querySelector(`[${SITE_REVEAL_OVERLAY_ATTR}]`)).not.toBeNull();
    vi.advanceTimersByTime(siteRevealSchedule(2).totalMs);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("reveals text when the guide phase reaches 50% and keeps cleanup after the guides finish", () => {
    const boxCount = 2;
    const guidesDone =
      (boxCount - 1) * siteRevealBoxStaggerMs(boxCount) +
      3 * SITE_REVEAL_EDGE_STAGGER_MS +
      SITE_REVEAL_GUIDE_DRAW_MS +
      SITE_REVEAL_GUIDE_HOLD_MS +
      SITE_REVEAL_GUIDE_EXIT_MS;
    const schedule = siteRevealSchedule(boxCount);

    expect(schedule.textAtMs).toBe(Math.round(guidesDone * 0.5));
    expect(schedule.textAtMs).toBeLessThan(guidesDone);
    expect(schedule.fadeAtMs).toBeGreaterThan(guidesDone);
    expect(schedule.totalMs).toBeGreaterThan(schedule.fadeAtMs);
  });
});
