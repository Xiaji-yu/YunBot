import { createContext } from "react";

const DialogStackContext = createContext<string | null>(null);

export { DialogStackContext };

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface DialogEntry {
  id: string;
  parentId: string | null;
  layer: HTMLElement;
  baseZIndex: number;
  panel: HTMLElement;
  initialFocus: HTMLElement | null;
  previousFocus: HTMLElement | null;
  onClose: () => void;
}

const dialogs: DialogEntry[] = [];
let previousOverflow = "";

function topDialog(): DialogEntry | undefined {
  return dialogs[dialogs.length - 1];
}

function focusDialog(entry: DialogEntry): void {
  if (
    entry.initialFocus?.isConnected &&
    !entry.initialFocus.matches(":disabled") &&
    entry.panel.contains(entry.initialFocus)
  ) {
    entry.initialFocus.focus();
    return;
  }
  entry.panel.focus();
}

function capturePreviousFocus(id: string): HTMLElement | null {
  const activeElement = document.activeElement as HTMLElement | null;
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

function restoreLock(): void {
  document.removeEventListener("keydown", onKeyDown, true);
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
    entry.panel.querySelectorAll<HTMLElement>(FOCUSABLE),
  ).filter((element) => element.getClientRects().length > 0);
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
  }

  const entry: DialogEntry = {
    id,
    parentId,
    layer,
    baseZIndex: Number.parseInt(window.getComputedStyle(layer).zIndex, 10) || 0,
    panel,
    initialFocus,
    previousFocus: capturePreviousFocus(id),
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
    if (
      entry.previousFocus?.isConnected &&
      (!next || next.layer.contains(entry.previousFocus))
    ) {
      entry.previousFocus.focus();
    } else if (next) {
      focusDialog(next);
    }
  };
}
