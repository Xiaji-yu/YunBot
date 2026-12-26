import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import styles from "./Toast.module.css";

type ToastTone = "success" | "error" | "info";

interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
}

interface ToastContextValue {
  toast: (message: string, tone?: ToastTone) => void;
  dismiss: (id: number) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);
const MAX_TOASTS = 3;
const TOAST_DURATIONS: Record<ToastTone, number> = {
  success: 2000,
  info: 2000,
  error: 6000,
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const itemsRef = useRef<ToastItem[]>([]);
  const nextId = useRef(1);
  const timers = useRef(new Map<number, number>());

  const clearTimer = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer !== undefined) window.clearTimeout(timer);
    timers.current.delete(id);
  }, []);

  const dismiss = useCallback((id: number) => {
    clearTimer(id);
    const next = itemsRef.current.filter((item) => item.id !== id);
    itemsRef.current = next;
    setItems(next);
  }, [clearTimer]);

  const toast = useCallback(
    (message: string, tone: ToastTone = "info") => {
      const id = nextId.current++;
      const next = [...itemsRef.current, { id, message, tone }];
      while (next.length > MAX_TOASTS) {
        const evicted = next.shift();
        if (evicted) clearTimer(evicted.id);
      }
      itemsRef.current = next;
      setItems(next);
      const timeout = TOAST_DURATIONS[tone];
      timers.current.set(
        id,
        window.setTimeout(() => dismiss(id), timeout),
      );
    },
    [clearTimer, dismiss],
  );

  useEffect(() => {
    const activeTimers = timers.current;
    return () => {
      for (const timer of activeTimers.values()) window.clearTimeout(timer);
      activeTimers.clear();
    };
  }, []);

  const value = useMemo(() => ({ toast, dismiss }), [toast, dismiss]);

  const viewport = createPortal(
    <div
      className={styles.viewport}
      data-toast-viewport="true"
      aria-live="polite"
      aria-relevant="additions"
      aria-atomic="false"
    >
      {items.map((item) => (
        <div
          key={item.id}
          className={`${styles.toast} ${styles[item.tone]}`}
          role={item.tone === "error" ? "alert" : "status"}
        >
          <span className={styles.marker} aria-hidden="true" />
          <span>{item.message}</span>
          <button
            type="button"
            className={styles.close}
            aria-label="关闭提示"
            onClick={() => dismiss(item.id)}
          >
            ×
          </button>
        </div>
      ))}
    </div>,
    document.body,
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      {typeof document !== "undefined" ? viewport : null}
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const value = useContext(ToastContext);
  if (!value) throw new Error("useToast must be used inside ToastProvider");
  return value;
}
