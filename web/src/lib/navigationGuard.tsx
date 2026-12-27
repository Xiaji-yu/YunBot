import { useEffect, useSyncExternalStore } from "react";
import { useBlocker } from "react-router-dom";
import { ConfirmDialog } from "../components/ConfirmDialog";

const dirtySources = new Set<symbol>();
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function getSnapshot() {
  return dirtySources.size > 0;
}

/**
 * Register an editor's unsaved-changes state with the global SPA navigation
 * guard and the browser's beforeunload protection.
 */
export function useUnsavedChangesGuard(dirty: boolean): void {
  useEffect(() => {
    if (!dirty) return;
    const id = Symbol("dirty-form");
    dirtySources.add(id);
    emit();
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => {
      dirtySources.delete(id);
      emit();
      window.removeEventListener("beforeunload", onBeforeUnload);
    };
  }, [dirty]);
}

export const useDirtyNavigationGuard = useUnsavedChangesGuard;

export function NavigationGuard() {
  const dirty = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty &&
      (currentLocation.pathname !== nextLocation.pathname ||
        currentLocation.search !== nextLocation.search),
  );

  return (
    <ConfirmDialog
      open={blocker.state === "blocked"}
      title="放弃未保存修改？"
      summary="当前页面有尚未保存的修改。离开后这些修改将丢失。"
      confirmLabel="放弃并离开"
      tone="danger"
      onCancel={() => blocker.reset?.()}
      onConfirm={() => blocker.proceed?.()}
    />
  );
}
