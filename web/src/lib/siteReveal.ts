/**
 * 登录成功后的主页「CAD 描线落墨」进入动效。
 *
 * 主页先整片隐去；每个 UI 区块由 4 条边构成，每条边都由一根贯穿整屏的「构建线」
 * 画出来：横向构建线从屏幕最左侧同一高度走进来，纵向构建线从屏幕最上方同一位置
 * 走进来；构建线经过 UI 边所在的那一段时，在轨迹上留下永久的 UI 线条（痕迹）。
 * 构建线贯穿屏幕后继续前进，从最右侧 / 最下方离场，只留下 UI 线条；等所有构建线
 * 离场后，文本与区块才依次淡入，最后线条消散并完全交还普通页面。
 * 仅由 AppShell 在登录后的首次挂载触发一次，不影响后续路由切换的 pageReveal。
 */

import { collectPageRevealTargets } from "./pageReveal";

export const SITE_REVEAL_BLOCK_CLASS = "site-reveal-block";
export const SITE_REVEAL_OVERLAY_ATTR = "data-site-reveal-overlay";
export const SITE_REVEAL_GUIDE_CLASS = "site-reveal-guide";
export const SITE_REVEAL_TRACE_CLASS = "site-reveal-trace";

/** 单根构建线从进入、贯穿到离场的时长参数（毫秒）。 */
export const SITE_REVEAL_GUIDE_DRAW_MS = 496;
export const SITE_REVEAL_GUIDE_HOLD_MS = 96;
export const SITE_REVEAL_GUIDE_EXIT_MS = 336;
/** 相邻区块的起笔间隔，以及同一区块内 4 条边的起笔间隔。 */
export const SITE_REVEAL_BOX_STAGGER_MS = 48;
export const SITE_REVEAL_EDGE_STAGGER_MS = 32;
/** 构建线阶段的总时长上限：区块很多时压缩起笔间隔，避免整体过长。 */
export const SITE_REVEAL_GUIDES_BUDGET_MS = 2080;
/** 构建线全部离场后：文本淡入（310ms，不再错峰）→ 线条消散（300ms）→ 清理完成。 */
export const SITE_REVEAL_TEXT_FADE_MS = 250;
export const SITE_REVEAL_TOTAL_TAIL_MS = 550;
/** 文本在构建线阶段走到该比例时开始显现（其余 40% 构建线在已显现的 UI 上继续走完）。 */
export const SITE_REVEAL_TEXT_AT_RATIO = 0.5;

const SITE_REVEAL_HIDDEN_ATTR = "data-site-reveal-hidden";
const SITE_REVEAL_BLANK_ATTR = "data-site-reveal-blank";
const REVEAL_STAGGER_MS = 0;
const REVEAL_STAGGER_MAX_MS = 0;
const LOADING_TIMEOUT_MS = 1500;
const LOADING_SELECTOR = "[data-page-loading]";
const MAX_ROUTE_BLOCKS = 64;
/** 视口宽度不超过该值（手机/平板断点，与 AppShell 侧栏隐藏断点一致）走紧凑模式。 */
const COMPACT_MAX_WIDTH = 900;
/** 紧凑模式只给首屏内前 N 个区块画构建线，避免小屏上线条互相淹没。 */
const COMPACT_MAX_BLOCKS = 12;
/** 紧凑模式合并共线边时允许的位置误差（相邻区块贴边时两条边框中心线相差约 1px）。 */
const MERGE_TOLERANCE_PX = 1.5;
const GUIDE_PAD = 40;
const SVG_NS = "http://www.w3.org/2000/svg";

type Side = "top" | "bottom" | "left" | "right";

/** 元素没有可读边框宽度时的兜底线宽，与主页常规 1px UI 线一致。 */
const DEFAULT_LINE_WIDTH = 1;

interface Box {
  element: HTMLElement;
  x: number;
  y: number;
  width: number;
  height: number;
  /** 各边真实 UI 线宽（border-width），构建线与痕迹都按它描。 */
  lineWidth: Record<Side, number>;
}

interface Edge {
  orientation: "h" | "v";
  side: Side;
  /** 横向边为 y，纵向边为 x；已按线宽内缩到真实边框的中心线。 */
  fixed: number;
  from: number;
  to: number;
  strokeWidth: number;
}

interface Sweep {
  orientation: "h" | "v";
  fixed: number;
  guideFrom: number;
  guideTo: number;
  guideLength: number;
  strokeWidth: number;
  delay: number;
  /** 构建线扫过时需要落墨的区间（紧凑模式下同一条线可能有多段）。 */
  segments: Array<{ from: number; to: number }>;
}

export interface SiteRevealSchedule {
  /** 构建线阶段走到 SITE_REVEAL_TEXT_AT_RATIO 时，文本开始淡入的时刻。 */
  textAtMs: number;
  /** 线条开始消散的时刻。 */
  fadeAtMs: number;
  /** 覆盖层移除、动效结束的时刻。 */
  totalMs: number;
}

export interface SiteRevealOptions {
  shell: HTMLElement;
  routeView: HTMLElement;
  /** 动效开始（或跳过）后调用一次，用于清理一次性登录标记。 */
  onDone?: () => void;
}

/** 实际使用的区块起笔间隔：区块多时按总预算压缩，保证构建线阶段不超时。 */
export function siteRevealBoxStaggerMs(boxCount: number): number {
  const gaps = Math.max(0, boxCount - 1);
  if (gaps === 0) return SITE_REVEAL_BOX_STAGGER_MS;
  const fixed =
    3 * SITE_REVEAL_EDGE_STAGGER_MS +
    SITE_REVEAL_GUIDE_DRAW_MS +
    SITE_REVEAL_GUIDE_HOLD_MS +
    SITE_REVEAL_GUIDE_EXIT_MS;
  const budget = Math.max(0, SITE_REVEAL_GUIDES_BUDGET_MS - fixed);
  return Math.min(SITE_REVEAL_BOX_STAGGER_MS, budget / gaps);
}

/** 区块数决定的总时长：区块越多，构建线依次起笔的时间越长（有上限）。 */
export function siteRevealSchedule(boxCount: number): SiteRevealSchedule {
  const guidesDone = Math.round(
    Math.max(0, boxCount - 1) * siteRevealBoxStaggerMs(boxCount) +
      3 * SITE_REVEAL_EDGE_STAGGER_MS +
      SITE_REVEAL_GUIDE_DRAW_MS +
      SITE_REVEAL_GUIDE_HOLD_MS +
      SITE_REVEAL_GUIDE_EXIT_MS,
  );
  return {
    textAtMs: Math.round(guidesDone * SITE_REVEAL_TEXT_AT_RATIO),
    fadeAtMs: guidesDone + SITE_REVEAL_TEXT_FADE_MS,
    totalMs: guidesDone + SITE_REVEAL_TOTAL_TAIL_MS,
  };
}

function prefersReducedMotion(view: Window): boolean {
  if (typeof view.matchMedia !== "function") return false;
  try {
    return view.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

function collectCandidates(shell: HTMLElement, routeView: HTMLElement): HTMLElement[] {
  const shellBlocks: HTMLElement[] = [];
  let bottomNav: HTMLElement | null = null;
  shell.querySelectorAll<HTMLElement>("[data-site-reveal-block]").forEach((element) => {
    if (routeView.contains(element)) return;
    if (element.getAttribute("data-site-reveal-block") === "bottom-nav") {
      bottomNav = element;
      return;
    }
    shellBlocks.push(element);
  });
  const routeBlocks = collectPageRevealTargets(routeView, MAX_ROUTE_BLOCKS);
  return bottomNav ? [...shellBlocks, ...routeBlocks, bottomNav] : [...shellBlocks, ...routeBlocks];
}

function readLineWidth(element: HTMLElement, side: Side, view: Window): number {
  try {
    const style = view.getComputedStyle(element);
    const value = Number.parseFloat(style?.getPropertyValue(`border-${side}-width`) || "");
    if (Number.isFinite(value) && value > 0) return value;
  } catch {
    // 取不到计算样式时走兜底线宽。
  }
  return DEFAULT_LINE_WIDTH;
}

function measureBlocks(
  shell: HTMLElement,
  routeView: HTMLElement,
  view: Window,
): Box[] {
  const vw = view.innerWidth || shell.ownerDocument.documentElement.clientWidth;
  const vh = view.innerHeight || shell.ownerDocument.documentElement.clientHeight;
  if (!vw || !vh) return [];
  const scrollX = view.scrollX || shell.ownerDocument.documentElement.scrollLeft || 0;
  const scrollY = view.scrollY || shell.ownerDocument.documentElement.scrollTop || 0;
  const boxes: Box[] = [];
  for (const element of collectCandidates(shell, routeView)) {
    if (boxes.some((box) => box.element === element)) continue;
    const rect = element.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 8) continue;
    // 使用文档坐标而不是视口坐标：首屏之外（如用量趋势）的区块也要构建线条。
    boxes.push({
      element,
      x: Math.max(0, rect.left + scrollX),
      y: Math.max(0, rect.top + scrollY),
      width: rect.width,
      height: rect.height,
      lineWidth: {
        top: readLineWidth(element, "top", view),
        bottom: readLineWidth(element, "bottom", view),
        left: readLineWidth(element, "left", view),
        right: readLineWidth(element, "right", view),
      },
    });
  }
  return boxes;
}

/**
 * 顺序固定：上边、下边（横向，从左进入），左边、右边（纵向，从上进入）。
 * 线宽取元素该边真实 border-width，并把线条中心内缩半个线宽，
 * 让构建线与痕迹正好压在真实 UI 边框上，粗细与位置都一致。
 */
function boxEdges(box: Box): Edge[] {
  const top = box.lineWidth.top;
  const bottom = box.lineWidth.bottom;
  const left = box.lineWidth.left;
  const right = box.lineWidth.right;
  return [
    {
      orientation: "h",
      side: "top",
      fixed: box.y + top / 2,
      from: box.x,
      to: box.x + box.width,
      strokeWidth: top,
    },
    {
      orientation: "h",
      side: "bottom",
      fixed: box.y + box.height - bottom / 2,
      from: box.x,
      to: box.x + box.width,
      strokeWidth: bottom,
    },
    {
      orientation: "v",
      side: "left",
      fixed: box.x + left / 2,
      from: box.y,
      to: box.y + box.height,
      strokeWidth: left,
    },
    {
      orientation: "v",
      side: "right",
      fixed: box.x + box.width - right / 2,
      from: box.y,
      to: box.y + box.height,
      strokeWidth: right,
    },
  ];
}

function segmentPath(
  orientation: "h" | "v",
  fixed: number,
  from: number,
  to: number,
): string {
  const n = (value: number) => value.toFixed(1);
  return orientation === "h"
    ? `M ${n(from)} ${n(fixed)} L ${n(to)} ${n(fixed)}`
    : `M ${n(fixed)} ${n(from)} L ${n(fixed)} ${n(to)}`;
}

/**
 * 把区块的边展开成构建线扫掠：桌面端覆盖整页（按屏幕分段），
 * 紧凑模式（手机/平板）只保留首屏内的边。
 */
function buildSweeps(
  boxes: Box[],
  screenWidth: number,
  screenHeight: number,
  compact: boolean,
): Sweep[] {
  const sweeps: Sweep[] = [];
  const boxStagger = siteRevealBoxStaggerMs(boxes.length);
  boxes.forEach((box, boxIndex) => {
    boxEdges(box).forEach((edge, edgeIndex) => {
      const delay = Math.round(
        boxIndex * boxStagger + edgeIndex * SITE_REVEAL_EDGE_STAGGER_MS,
      );
      const bandLength = edge.orientation === "h" ? screenWidth : screenHeight;
      const otherLength = edge.orientation === "h" ? screenHeight : screenWidth;

      if (compact) {
        // 紧凑模式：只在首屏范围内画线，首屏外的边交给文本淡入。
        if (edge.fixed < 0 || edge.fixed > otherLength) return;
        const from = Math.max(edge.from, 0);
        const to = Math.min(edge.to, bandLength);
        if (to - from <= 0) return;
        sweeps.push({
          orientation: edge.orientation,
          fixed: edge.fixed,
          guideFrom: -GUIDE_PAD,
          guideTo: bandLength + GUIDE_PAD,
          guideLength: bandLength + GUIDE_PAD * 2,
          strokeWidth: edge.strokeWidth,
          delay,
          segments: [{ from, to }],
        });
        return;
      }

      const firstBand = Math.max(0, Math.floor(edge.from / bandLength));
      const lastBand = Math.max(
        firstBand,
        Math.floor(Math.max(edge.from, edge.to - 0.001) / bandLength),
      );
      for (let band = firstBand; band <= lastBand; band += 1) {
        const bandStart = band * bandLength;
        const bandEnd = bandStart + bandLength;
        const segFrom = Math.max(edge.from, bandStart);
        const segTo = Math.min(edge.to, bandEnd);
        if (segTo - segFrom <= 0) continue;
        sweeps.push({
          orientation: edge.orientation,
          fixed: edge.fixed,
          guideFrom: bandStart - GUIDE_PAD,
          guideTo: bandEnd + GUIDE_PAD,
          guideLength: bandLength + GUIDE_PAD * 2,
          strokeWidth: edge.strokeWidth,
          delay,
          segments: [{ from: segFrom, to: segTo }],
        });
      }
    });
  });
  return sweeps;
}

function unionSegments(
  segments: Array<{ from: number; to: number }>,
): Array<{ from: number; to: number }> {
  const sorted = [...segments].sort((a, b) => a.from - b.from);
  const merged: Array<{ from: number; to: number }> = [];
  for (const segment of sorted) {
    const last = merged[merged.length - 1];
    if (last && segment.from <= last.to + 1) {
      last.to = Math.max(last.to, segment.to);
      continue;
    }
    merged.push({ ...segment });
  }
  return merged;
}

/**
 * 紧凑模式去重：小屏上大量区块共用同一 x / y，并排的边会画出一堆重叠的线。
 * 同方向同位置的边合并成一根构建线，落墨区间取并集，并按顺序重新分配起笔间隔。
 */
function mergeSweeps(sweeps: Sweep[]): Sweep[] {
  const merged: Sweep[] = [];
  for (const sweep of sweeps) {
    // 相邻区块贴在一起的边（位置相差 1px 左右）也算同一条线，避免画出重影。
    const existing = merged.find(
      (group) =>
        group.orientation === sweep.orientation &&
        Math.abs(group.fixed - sweep.fixed) <= MERGE_TOLERANCE_PX,
    );
    if (!existing) {
      merged.push({ ...sweep, segments: [...sweep.segments] });
      continue;
    }
    existing.strokeWidth = Math.max(existing.strokeWidth, sweep.strokeWidth);
    existing.segments.push(...sweep.segments);
  }
  const stagger = siteRevealBoxStaggerMs(merged.length);
  merged.forEach((group, index) => {
    group.segments = unionSegments(group.segments);
    group.delay = Math.round(index * stagger);
  });
  return merged;
}

/**
 * 在 root 首次渲染后播放登录进入动效。返回清理函数；组件卸载或路由变化时调用。
 */
export function playSiteReveal({ shell, routeView, onDone }: SiteRevealOptions): () => void {
  const doc = shell.ownerDocument;
  const view = doc.defaultView;
  if (!view || typeof doc.createElement !== "function") return () => {};

  const touched = new Set<HTMLElement>();
  const timers = new Set<number>();
  let overlay: HTMLDivElement | null = null;
  let observer: MutationObserver | null = null;
  let disposed = false;
  let finished = false;

  const later = (callback: () => void, ms: number) => {
    const timer = view.setTimeout(() => {
      timers.delete(timer);
      if (!disposed) callback();
    }, ms);
    timers.add(timer);
    return timer;
  };

  const hideBlock = (element: HTMLElement) => {
    touched.add(element);
    element.classList.add(SITE_REVEAL_BLOCK_CLASS);
    element.setAttribute(SITE_REVEAL_HIDDEN_ATTR, "true");
  };

  const restoreBlocks = () => {
    touched.forEach((element) => {
      element.classList.remove(SITE_REVEAL_BLOCK_CLASS);
      element.removeAttribute(SITE_REVEAL_HIDDEN_ATTR);
      element.style.removeProperty("transition-delay");
    });
    touched.clear();
  };

  const cleanup = () => {
    disposed = true;
    observer?.disconnect();
    observer = null;
    timers.forEach((timer) => view.clearTimeout(timer));
    timers.clear();
    restoreBlocks();
    overlay?.remove();
    overlay = null;
    shell.removeAttribute(SITE_REVEAL_BLANK_ATTR);
    delete shell.dataset.siteReveal;
  };

  const finish = () => {
    if (finished) return;
    finished = true;
    cleanup();
    onDone?.();
  };

  const skip = () => {
    // 跳过时也异步收尾，兼容 StrictMode 的 effect 重放。
    later(finish, 0);
  };

  const startAnimation = (boxes: Box[]) => {
    if (disposed) return;
    shell.dataset.siteReveal = "active";
    // 构建阶段整页（含装饰标尺与未被选中的浮层）保持空白，只留构建线与落墨痕迹。
    shell.setAttribute(SITE_REVEAL_BLANK_ATTR, "true");
    boxes.forEach((box) => hideBlock(box.element));

    // 屏幕尺寸取 clientWidth/clientHeight（不含滚动条），避免覆盖层把页面撑出横向滚动条。
    const vw = doc.documentElement.clientWidth || view.innerWidth;
    const vh = doc.documentElement.clientHeight || view.innerHeight;
    const docHeight = Math.max(
      doc.documentElement.scrollHeight || 0,
      vh,
      ...boxes.map((box) => box.y + box.height),
    );

    overlay = doc.createElement("div");
    overlay.className = "site-reveal-overlay";
    overlay.setAttribute(SITE_REVEAL_OVERLAY_ATTR, "true");
    overlay.setAttribute("aria-hidden", "true");
    overlay.style.width = `${vw}px`;
    overlay.style.height = `${docHeight}px`;
    const svg = doc.createElementNS(SVG_NS, "svg");
    svg.setAttribute("width", "100%");
    svg.setAttribute("height", "100%");
    svg.setAttribute("viewBox", `0 0 ${vw} ${docHeight}`);
    svg.setAttribute("focusable", "false");

    // 构建线长度固定为屏幕（视口）宽高：横向 = 屏幕宽，纵向 = 屏幕高。
    // 桌面端页面比屏幕长时按屏幕分段扫过；手机/平板走紧凑模式，只画首屏并合并共线边。
    const screenWidth = vw;
    const screenHeight = vh;
    const compact = vw <= COMPACT_MAX_WIDTH;
    const sweepBoxes = compact
      ? boxes
          .filter((box) => box.y < screenHeight && box.y + box.height > 0)
          .slice(0, COMPACT_MAX_BLOCKS)
      : boxes;
    const groups = compact
      ? mergeSweeps(buildSweeps(sweepBoxes, screenWidth, screenHeight, true))
      : buildSweeps(sweepBoxes, screenWidth, screenHeight, false);
    const schedule = siteRevealSchedule(compact ? groups.length : boxes.length);

    groups.forEach((group) => {
      // 构建线：进入 → 停留 → 离场，长度恒为一屏。
      const guide = doc.createElementNS(SVG_NS, "path");
      guide.setAttribute(
        "d",
        segmentPath(group.orientation, group.fixed, group.guideFrom, group.guideTo),
      );
      guide.setAttribute("class", `site-reveal-path ${SITE_REVEAL_GUIDE_CLASS}`);
      guide.style.setProperty("--line-width", `${group.strokeWidth}px`);
      guide.style.setProperty("--guide-len", `${group.guideLength}px`);
      guide.style.setProperty("--guide-out-offset", `${-group.guideLength}px`);
      guide.style.setProperty("--guide-in", `${SITE_REVEAL_GUIDE_DRAW_MS}ms`);
      guide.style.setProperty("--guide-out", `${SITE_REVEAL_GUIDE_EXIT_MS}ms`);
      guide.style.setProperty("--guide-delay", `${group.delay}ms`);
      guide.style.setProperty(
        "--guide-out-delay",
        `${group.delay + SITE_REVEAL_GUIDE_DRAW_MS + SITE_REVEAL_GUIDE_HOLD_MS}ms`,
      );
      svg.appendChild(guide);

      // 痕迹：构建线扫过 UI 边所在区间时才落墨，之后一直保留。
      for (const segment of group.segments) {
        const traceLength = segment.to - segment.from;
        const headStartRatio = Math.min(
          1,
          Math.max(0, (segment.from - group.guideFrom) / group.guideLength),
        );
        const traceDelay = Math.round(
          group.delay + headStartRatio * SITE_REVEAL_GUIDE_DRAW_MS,
        );
        const traceDuration = Math.max(
          1,
          Math.round((traceLength / group.guideLength) * SITE_REVEAL_GUIDE_DRAW_MS),
        );
        const trace = doc.createElementNS(SVG_NS, "path");
        trace.setAttribute(
          "d",
          segmentPath(group.orientation, group.fixed, segment.from, segment.to),
        );
        trace.setAttribute("class", `site-reveal-path ${SITE_REVEAL_TRACE_CLASS}`);
        trace.style.setProperty("--line-width", `${group.strokeWidth}px`);
        trace.style.setProperty("--trace-len", `${traceLength}px`);
        trace.style.setProperty("--trace-in", `${traceDuration}ms`);
        trace.style.setProperty("--trace-delay", `${traceDelay}ms`);
        svg.appendChild(trace);
      }
    });

    overlay.appendChild(svg);
    doc.body.appendChild(overlay);

    // 先让隐藏态在样式里落定；构建阶段整页空白，只留构建线与落墨痕迹。
    boxes.forEach((box, index) => {
      box.element.style.transitionDelay = `${Math.min(index * REVEAL_STAGGER_MS, REVEAL_STAGGER_MAX_MS)}ms`;
    });
    void shell.offsetWidth;

    later(() => {
      shell.removeAttribute(SITE_REVEAL_BLANK_ATTR);
      boxes.forEach((box) => {
        box.element.removeAttribute(SITE_REVEAL_HIDDEN_ATTR);
      });
    }, schedule.textAtMs);
    later(() => {
      overlay?.setAttribute("data-leaving", "true");
    }, schedule.fadeAtMs);
    later(finish, schedule.totalMs);
  };

  const playNow = () => {
    if (disposed) return;
    const boxes = measureBlocks(shell, routeView, view);
    if (boxes.length === 0) {
      skip();
      return;
    }
    startAnimation(boxes);
  };

  if (prefersReducedMotion(view)) {
    skip();
    return cleanup;
  }

  const hasLoading = () => Boolean(routeView.querySelector(LOADING_SELECTOR));
  if (hasLoading()) {
    shell.dataset.siteReveal = "pending";
    // 等待首屏查询替换加载态；等待期间整页就保持空白（含背景与装饰），
    // 否则加载完成后新内容会先露出一帧，再被清屏重播构建动画。
    shell.setAttribute(SITE_REVEAL_BLANK_ATTR, "true");
    const initialBoxes = measureBlocks(shell, routeView, view);
    initialBoxes.forEach((box) => hideBlock(box.element));
    const MutationObserverCtor = view.MutationObserver;
    if (MutationObserverCtor) {
      observer = new MutationObserverCtor(() => {
        if (disposed || hasLoading()) return;
        observer?.disconnect();
        observer = null;
        playNow();
      });
      observer.observe(routeView, { childList: true, subtree: true });
    }
    later(() => {
      if (!observer) return;
      observer.disconnect();
      observer = null;
      playNow();
    }, LOADING_TIMEOUT_MS);
  } else {
    playNow();
  }

  return cleanup;
}
