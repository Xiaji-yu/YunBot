/**
 * 新版控制台页面进入过渡：按 DOM 顺序为页面主要内容区块分配递增的进入延迟。
 *
 * 选择策略刻意只落在语义/布局块（header/section/article/form/列表/表格/卡片等），
 * 逐层展开纯布局容器，跳过 inline 元素、隐藏元素、固定/粘性浮层与 dialog/menu/tooltip，
 * 避免给每个 span/input/button/svg 单独加动画造成长队列和嵌套 transform。
 */

export const PAGE_REVEAL_CLASS = "page-reveal-item";
export const PAGE_REVEAL_INDEX_VAR = "--page-reveal-index";
export const PAGE_REVEAL_DELAY_VAR = "--page-reveal-delay";
// 页面可显式声明把卡片容器展开为多个进入单元，避免整个设置簇作为一个整体播放。
export const PAGE_REVEAL_EXPAND_ATTR = "data-page-reveal-expand";
export const PAGE_REVEAL_LEAF_ATTR = "data-page-reveal-leaf";

export const PAGE_REVEAL_STEP_MS = 50;
export const PAGE_REVEAL_MAX_DELAY_MS = 400;

// 单个页面最多标记的区块数量，防止极端页面产生过多并发动画。
const DEFAULT_MAX_ITEMS = 64;

const XHTML_NS = "http://www.w3.org/1999/xhtml";

// 仅整页加载占位面板会标记该属性；Alert、刷新 Spinner 等行内 role=status 不应阻塞进入动画。
const PAGE_LOADING_SELECTOR = "[data-page-loading]";

// 本身就是独立视觉区块、选到后不再向内部展开的标签。
const UNIT_TAGS = new Set([
  "HEADER",
  "ARTICLE",
  "FORM",
  "FIELDSET",
  "TABLE",
  "UL",
  "OL",
  "DL",
  "DETAILS",
  "FIGURE",
  "BLOCKQUOTE",
  "PRE",
  "NAV",
]);

// 可能只是排版容器、需要按子区块数量决定展开或整体选中的标签。
const CONTAINER_TAGS = new Set(["DIV", "SECTION", "MAIN", "ASIDE"]);

const UNIT_ROLES = new Set(["alert", "status"]);

const EXCLUDED_SELECTOR = [
  '[aria-hidden="true"]',
  "[hidden]",
  "dialog",
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="tooltip"]',
  '[role="menu"]',
  '[role="listbox"]',
  '[aria-modal="true"]',
  "[popover]",
  "[data-page-reveal-ignore]",
].join(",");

export interface StaggerRevealOptions {
  /** 相邻区块的延迟间隔（毫秒）。 */
  stepMs?: number;
  /** 最大延迟上限（毫秒），配合 CSS 动画时长把总时长压到约 0.8s 内。 */
  maxDelayMs?: number;
  /** 最多标记的区块数。 */
  maxItems?: number;
}

function safeComputedStyle(
  element: Element,
  view: Window,
): CSSStyleDeclaration | null {
  try {
    return view.getComputedStyle(element);
  } catch {
    return null;
  }
}

function prefersReducedMotion(view: Window): boolean {
  if (typeof view.matchMedia !== "function") return false;
  try {
    return view.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

function hasFixedOrStickyAncestor(
  element: Element,
  root: Element,
  view: Window,
): boolean {
  let current: Element | null = element;
  while (current) {
    const inlinePosition = (current as HTMLElement).style?.position;
    if (inlinePosition === "fixed" || inlinePosition === "sticky") return true;
    const style = safeComputedStyle(current, view);
    if (style && (style.position === "fixed" || style.position === "sticky")) {
      return true;
    }
    if (current === root) break;
    current = current.parentElement;
  }
  return false;
}

function isExcluded(
  element: Element,
  root: Element,
  view: Window,
  style?: CSSStyleDeclaration | null,
): boolean {
  if (element.hasAttribute("hidden")) return true;
  if (element.closest(EXCLUDED_SELECTOR)) return true;
  const computed = style ?? safeComputedStyle(element, view);
  if (computed) {
    if (
      computed.display === "none" ||
      computed.visibility === "hidden" ||
      computed.visibility === "collapse"
    ) {
      return true;
    }
  }
  return hasFixedOrStickyAncestor(element, root, view);
}

function isUnitElement(element: Element): boolean {
  if (UNIT_TAGS.has(element.tagName)) return true;
  const role = element.getAttribute("role");
  return role !== null && UNIT_ROLES.has(role);
}

function isExpandElement(element: Element): boolean {
  return element.hasAttribute(PAGE_REVEAL_EXPAND_ATTR);
}

function isLeafElement(element: Element): boolean {
  return element.hasAttribute(PAGE_REVEAL_LEAF_ATTR);
}

function isEligibleElement(element: Element): boolean {
  return (
    isLeafElement(element) ||
    isUnitElement(element) ||
    CONTAINER_TAGS.has(element.tagName)
  );
}

function looksLikeCard(
  element: Element,
  style: CSSStyleDeclaration | null,
): boolean {
  if (!style) return false;
  const background = style.backgroundColor;
  if (
    background &&
    background !== "transparent" &&
    background !== "rgba(0, 0, 0, 0)"
  ) {
    return true;
  }
  if (
    style.boxShadow &&
    style.boxShadow !== "none" &&
    !style.boxShadow.endsWith(" none")
  ) {
    return true;
  }
  return ["top", "right", "bottom", "left"].some((side) => {
    const width = Number.parseFloat(
      style.getPropertyValue(`border-${side}-width`) || "0",
    );
    const borderStyle = style.getPropertyValue(`border-${side}-style`);
    return (
      Number.isFinite(width) &&
      width > 0 &&
      borderStyle !== "none" &&
      borderStyle !== "hidden"
    );
  });
}

function countRevealCandidates(
  parent: Element,
  root: Element,
  view: Window,
  limit: number,
): number {
  let count = 0;
  for (const child of Array.from(parent.children)) {
    if (!(child instanceof HTMLElement)) continue;
    if (child.namespaceURI !== XHTML_NS) continue;
    const style = safeComputedStyle(child, view);
    if (isExcluded(child, root, view, style)) continue;
    const display = style?.display ?? "";
    if (display === "contents") {
      count += countRevealCandidates(child, root, view, limit - count);
    } else if (
      (!display.startsWith("inline") || isLeafElement(child)) &&
      isEligibleElement(child)
    ) {
      count += 1;
    }
    if (count >= limit) break;
  }
  return count;
}

function collectRevealItems(
  parent: Element,
  root: Element,
  view: Window,
  out: HTMLElement[],
  maxItems: number,
): void {
  for (const child of Array.from(parent.children)) {
    if (out.length >= maxItems) return;
    if (!(child instanceof HTMLElement)) continue;
    if (child.namespaceURI !== XHTML_NS) continue;
    const style = safeComputedStyle(child, view);
    if (isExcluded(child, root, view, style)) continue;
    const display = style?.display ?? "";
    if (display.startsWith("inline") && !isLeafElement(child)) continue;
    if (display === "contents") {
      collectRevealItems(child, root, view, out, maxItems);
      continue;
    }
    if (!isEligibleElement(child)) continue;
    if (isExpandElement(child)) {
      collectRevealItems(child, root, view, out, maxItems);
      continue;
    }
    if (isLeafElement(child)) {
      out.push(child);
      continue;
    }
    if (isUnitElement(child) || looksLikeCard(child, style)) {
      out.push(child);
      continue;
    }
    if (countRevealCandidates(child, root, view, 2) >= 2) {
      collectRevealItems(child, root, view, out, maxItems);
    } else {
      out.push(child);
    }
  }
}

/** 清理 root 内所有页面进入过渡标记与延迟变量。 */
export function resetPageReveal(root: Element | null | undefined): void {
  if (!root) return;
  const marked: Element[] = [];
  if (root.classList.contains(PAGE_REVEAL_CLASS)) marked.push(root);
  root.querySelectorAll(`.${PAGE_REVEAL_CLASS}`).forEach((node) => {
    marked.push(node);
  });
  for (const node of marked) {
    node.classList.remove(PAGE_REVEAL_CLASS);
    const html = node as HTMLElement;
    html.style.removeProperty(PAGE_REVEAL_INDEX_VAR);
    html.style.removeProperty(PAGE_REVEAL_DELAY_VAR);
  }
}

/**
 * 按页面进入过渡的同一套规则收集 root 内的主要区块（只读，不写标记）。
 * 供页面进入动画与登录后的线条构建动画共用，保证两者选中的区块一致。
 */
export function collectPageRevealTargets(
  root: Element | null | undefined,
  maxItems = DEFAULT_MAX_ITEMS,
): HTMLElement[] {
  if (!root) return [];
  const view =
    root.ownerDocument?.defaultView ??
    (typeof window !== "undefined" ? window : null);
  if (!view) return [];
  const items: HTMLElement[] = [];
  collectRevealItems(root, root, view, items, Math.max(1, maxItems));
  return items;
}

/**
 * 为 root 内的主要区块按 DOM 顺序添加进入动画类与递增延迟。
 * 返回被标记的元素列表；prefers-reduced-motion: reduce 时不做任何标记。
 */
export function staggerReveal(
  root: Element | null | undefined,
  options: StaggerRevealOptions = {},
): HTMLElement[] {
  if (!root) return [];
  resetPageReveal(root);
  const view =
    root.ownerDocument?.defaultView ??
    (typeof window !== "undefined" ? window : null);
  if (!view || prefersReducedMotion(view)) return [];

  // 清理后强制一次样式刷新，保证重复调用能重新触发同名 CSS 动画。
  void root.getBoundingClientRect();

  const stepMs = Math.max(0, options.stepMs ?? PAGE_REVEAL_STEP_MS);
  const maxDelayMs = Math.max(
    0,
    options.maxDelayMs ?? PAGE_REVEAL_MAX_DELAY_MS,
  );
  const maxItems = Math.max(1, options.maxItems ?? DEFAULT_MAX_ITEMS);

  const items = collectPageRevealTargets(root, maxItems);
  if (items.length === 0 && root instanceof HTMLElement) {
    items.push(root);
  }

  items.forEach((item, index) => {
    item.classList.add(PAGE_REVEAL_CLASS);
    item.style.setProperty(PAGE_REVEAL_INDEX_VAR, String(index));
    item.style.setProperty(
      PAGE_REVEAL_DELAY_VAR,
      `${Math.min(index * stepMs, maxDelayMs)}ms`,
    );
  });
  return items;
}

export interface BindPageRevealOptions extends StaggerRevealOptions {
  /** 加载态迟迟不结束时，最终仍给可见内容播放一次动画的兜底时间。 */
  loadingTimeoutMs?: number;
}

/**
 * 绑定当前页面的进入动画，等待查询数据替换加载态后再对最终页面区块播放一次。
 * 返回清理函数；路由切换或卸载时调用。
 */
export function bindPageReveal(
  root: Element | null | undefined,
  options: BindPageRevealOptions = {},
): () => void {
  if (!root) return () => {};
  const view =
    root.ownerDocument?.defaultView ??
    (typeof window !== "undefined" ? window : null);
  if (!view) return () => {};

  const loadingTimeoutMs = Math.max(0, options.loadingTimeoutMs ?? 8000);
  const MutationObserverCtor = view.MutationObserver;
  let disposed = false;
  let stopTimer: number | undefined;
  let observer: MutationObserver | undefined;

  const hasLoading = () => Boolean(root.querySelector(PAGE_LOADING_SELECTOR));
  const stopObserving = () => {
    observer?.disconnect();
    observer = undefined;
    if (stopTimer !== undefined) {
      view.clearTimeout(stopTimer);
      stopTimer = undefined;
    }
  };

  const initialLoading = hasLoading();
  if (initialLoading) {
    // 加载态阶段先不播放；加载态被最终内容替换时，在 MutationObserver
    // 微任务中同步标记（绘制前），避免内容先完整显示再重播一次动画。
    if (MutationObserverCtor) {
      observer = new MutationObserverCtor(() => {
        if (disposed || hasLoading()) return;
        staggerReveal(root, options);
        stopObserving();
      });
      observer.observe(root, { childList: true, subtree: true });
    }
    stopTimer = view.setTimeout(() => {
      stopTimer = undefined;
      if (disposed) return;
      if (hasLoading()) staggerReveal(root, options);
      stopObserving();
    }, loadingTimeoutMs);
  } else {
    // 首帧已有最终内容时只播放一次，后续异步局部更新不重放整页动画。
    staggerReveal(root, options);
  }

  return () => {
    disposed = true;
    stopObserving();
  };
}
