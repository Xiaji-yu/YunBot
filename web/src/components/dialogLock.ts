import { createContext } from "react";

const DialogStackContext = createContext<string | null>(null);

export { DialogStackContext };

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button",
  "input:not([type='hidden'])",
  "select",
  "textarea",
  "summary",
  "[contenteditable='true']",
  "[contenteditable='']",
  "audio[controls]",
  "video[controls]",
  "iframe",
  "object",
  "embed",
  "[tabindex]",
].join(",");

interface DialogEntry {
  id: string;
  parentId: string | null;
  parent: DialogEntry | undefined;
  layer: HTMLElement;
  baseZIndex: number;
  panel: HTMLElement;
  initialFocus: HTMLElement | null;
  previousFocus: HTMLElement | null;
  rootOpener: HTMLElement | null;
  onClose: () => void;
}

const dialogs: DialogEntry[] = [];
let previousOverflow = "";

function topDialog(): DialogEntry | undefined {
  return dialogs[dialogs.length - 1];
}

function isInDisabledFieldset(element: HTMLElement): boolean {
  const fieldset = element.closest("fieldset[disabled]");
  if (!fieldset) return false;
  const firstLegend = Array.from(fieldset.children).find(
    (child) => child.tagName === "LEGEND",
  );
  return !(firstLegend && firstLegend.contains(element));
}

function isReallyDisabled(element: HTMLElement): boolean {
  if (element.hasAttribute("disabled")) return true;
  if (element.closest("[inert]")) return true;
  if (isInDisabledFieldset(element)) return true;
  try {
    if (element.matches(":disabled")) return true;
  } catch {
    // Some elements such as <summary> do not support :disabled universally.
  }
  return false;
}

function isVisible(element: HTMLElement): boolean {
  if (!element.isConnected || element.hidden) return false;
  if (element.getAttribute("tabindex") === "-1") return false;
  if (element.closest("details:not([open])")) {
    const summary = element.closest("summary");
    const details = element.closest("details");
    if (!summary || summary.parentElement !== details) return false;
  }
  const style = window.getComputedStyle(element);
  if (
    style.display === "none" ||
    style.visibility === "hidden" ||
    style.visibility === "collapse"
  ) {
    return false;
  }
  return true;
}

function isFocusableElement(element: HTMLElement | null): element is HTMLElement {
  if (!element || !element.isConnected) return false;
  if (!element.matches(FOCUSABLE_SELECTOR)) return false;
  if (isReallyDisabled(element)) return false;
  if (!isVisible(element)) return false;
  return element.getClientRects().length > 0;
}

function canReceiveInitialFocus(element: HTMLElement | null): element is HTMLElement {
  if (!element || !element.isConnected) return false;
  if (isReallyDisabled(element)) return false;
  if (element.hidden) return false;
  const style = window.getComputedStyle(element);
  if (style.display === "none" || style.visibility === "hidden") return false;
  return true;
}

function focusDialog(entry: DialogEntry): void {
  if (
    canReceiveInitialFocus(entry.initialFocus) &&
    entry.panel.contains(entry.initialFocus)
  ) {
    entry.initialFocus.focus();
    return;
  }
  entry.panel.focus();
}

function capturePreviousFocus(id: string): HTMLElement | null {
  const activeElement = document.activeElement as HTMLElement | null;
  if (!activeElement || activeElement === document.body) return null;
  const focusedEntry = [...dialogs]
    .reverse()
    .find((entry) => entry.panel.contains(activeElement));
  if (!focusedEntry) return activeElement;

  const byId = new Map(dialogs.map((entry) => [entry.id, entry]));
  let parentId = focusedEntry.parentId;
  while (parentId) {
    if (parentId === id) return focusedEntry.previousFocus;
    parentId = byId.get(parentId)?.parentId ?? null;
  }
  return activeElement;
}

function compareLayers(left: DialogEntry, right: DialogEntry): number {
  return left.layer.compareDocumentPosition(right.layer) &
    Node.DOCUMENT_POSITION_FOLLOWING
    ? -1
    : 1;
}

function orderDialogs(): void {
  const byId = new Map(dialogs.map((entry) => [entry.id, entry]));
  const children = new Map<string | null, DialogEntry[]>();
  for (const entry of dialogs) {
    const parent = entry.parentId ? byId.get(entry.parentId) : undefined;
    entry.parent = parent;
    const siblings = children.get(parent?.id ?? null) ?? [];
    siblings.push(entry);
    children.set(parent?.id ?? null, siblings);
  }
  for (const siblings of children.values()) siblings.sort(compareLayers);

  const ordered: DialogEntry[] = [];
  const visit = (entry: DialogEntry) => {
    ordered.push(entry);
    for (const child of children.get(entry.id) ?? []) visit(child);
  };
  for (const root of children.get(null) ?? []) visit(root);
  dialogs.splice(0, dialogs.length, ...ordered);
}

function syncDialogLayers(): void {
  let previousZIndex = Number.NEGATIVE_INFINITY;
  dialogs.forEach((entry, index) => {
    const active = index === dialogs.length - 1;
    const zIndex = Math.max(entry.baseZIndex, previousZIndex + 1);
    entry.layer.style.zIndex = String(zIndex);
    previousZIndex = zIndex;
    entry.layer.toggleAttribute("inert", !active);
    if (active) {
      entry.layer.removeAttribute("aria-hidden");
    } else {
      entry.layer.setAttribute("aria-hidden", "true");
    }
  });
}

function onFocusIn(event: FocusEvent): void {
  const entry = topDialog();
  if (!entry) return;
  const target = event.target as HTMLElement | null;
  if (!target || target === entry.panel || entry.panel.contains(target)) return;
  // Toast notifications intentionally live outside #root and stay interactive
  // while a modal drawer is open.
  if (target.closest("[data-toast-viewport]")) return;
  const insideDialog = target.closest("[role='dialog']");
  if (insideDialog && !target.closest("[inert]")) {
    // A dialog outside the current top layer should not receive focus.
    if (insideDialog !== entry.panel) focusDialog(entry);
    return;
  }
  focusDialog(entry);
}

function restoreLock(): void {
  document.removeEventListener("keydown", onKeyDown, true);
  document.removeEventListener("focusin", onFocusIn, true);
  document.body.style.overflow = previousOverflow;
  document.getElementById("root")?.removeAttribute("inert");
}

function onKeyDown(event: KeyboardEvent): void {
  const entry = topDialog();
  if (!entry) return;

  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    entry.onClose();
    return;
  }
  if (event.key !== "Tab") return;

  const focusable = Array.from(
    entry.panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  ).filter(isFocusableElement);
  if (focusable.length === 0) {
    event.preventDefault();
    entry.panel.focus();
    return;
  }

  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const activeElement = document.activeElement;
  if (!entry.panel.contains(activeElement)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  } else if (event.shiftKey && activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function restoreTargets(entry: DialogEntry): HTMLElement[] {
  const targets: HTMLElement[] = [];
  let current: DialogEntry | undefined = entry;
  while (current) {
    if (current.previousFocus) targets.push(current.previousFocus);
    current = current.parent;
  }
  if (entry.rootOpener) targets.push(entry.rootOpener);
  return targets;
}

/**
 * Register a dialog portal. React context preserves nesting even though passive
 * effects for nested portals run child-first; DOM order breaks sibling ties.
 */
export function acquireDialogLock({
  id,
  parentId,
  layer,
  panel,
  onClose,
  initialFocus,
}: {
  id: string;
  parentId: string | null;
  layer: HTMLElement;
  panel: HTMLElement;
  onClose: () => void;
  initialFocus: HTMLElement | null;
}): () => void {
  if (dialogs.length === 0) {
    previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    document.getElementById("root")?.setAttribute("inert", "");
    document.addEventListener("keydown", onKeyDown, true);
    document.addEventListener("focusin", onFocusIn, true);
  }

  // 锁定后页面仍保留滚动条槽，弹层和遮罩需要覆盖这段空白。
  const root = document.documentElement;
  const gutter = root.clientWidth - root.offsetWidth;
  const previousRight = layer.style.right;
  if (gutter > 0) layer.style.right = `-${gutter}px`;

  const parent = parentId
    ? dialogs.find((candidate) => candidate.id === parentId)
    : undefined;
  const previousFocus = capturePreviousFocus(id);
  const rootOpener = parent
    ? (parent.rootOpener ?? parent.previousFocus)
    : previousFocus;

  const entry: DialogEntry = {
    id,
    parentId,
    parent,
    layer,
    baseZIndex: Number.parseInt(window.getComputedStyle(layer).zIndex, 10) || 0,
    panel,
    initialFocus,
    previousFocus,
    rootOpener,
    onClose,
  };
  dialogs.push(entry);
  orderDialogs();

  if (topDialog() === entry) focusDialog(entry);
  syncDialogLayers();

  let released = false;
  return () => {
    if (released) return;
    released = true;
    if (gutter > 0) layer.style.right = previousRight;

    const index = dialogs.indexOf(entry);
    if (index === -1) return;
    const wasTop = index === dialogs.length - 1;
    dialogs.splice(index, 1);

    if (!wasTop) {
      syncDialogLayers();
      return;
    }

    if (dialogs.length === 0) {
      restoreLock();
    } else {
      syncDialogLayers();
    }

    const next = topDialog();
    const targets = restoreTargets(entry);
    const target = targets.find((candidate) => {
      if (!candidate.isConnected) return false;
      if (next) return next.layer.contains(candidate);
      return true;
    });
    if (target) {
      target.focus();
    } else if (next) {
      focusDialog(next);
    }
  };
}
