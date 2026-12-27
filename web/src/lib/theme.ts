import { useSyncExternalStore } from "react";

export type ThemeId = "blueprint" | "classic";

export const THEME_STORAGE_KEY = "yunbot_ui_theme";
export const DEFAULT_THEME: ThemeId = "blueprint";
export const THEME_LABELS: Record<ThemeId, string> = {
  blueprint: "工程图纸",
  classic: "经典墨绿",
};

export function parseTheme(value: string | null | undefined): ThemeId | null {
  return value === "blueprint" || value === "classic" ? value : null;
}

function readStoredTheme(): ThemeId | null {
  try {
    return parseTheme(window.localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return null;
  }
}

let currentTheme: ThemeId = DEFAULT_THEME;
let initialized = false;
const listeners = new Set<() => void>();

function applyTheme(theme: ThemeId) {
  const changed = currentTheme !== theme;
  currentTheme = theme;
  if (typeof document !== "undefined") {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = "light";
  }
  if (changed) {
    listeners.forEach((listener) => listener());
  }
}

function handleStorage(event: StorageEvent) {
  if (event.key !== THEME_STORAGE_KEY) return;
  applyTheme(parseTheme(event.newValue) ?? DEFAULT_THEME);
}

export function initTheme(): ThemeId {
  const next = readStoredTheme() ?? DEFAULT_THEME;
  applyTheme(next);
  if (typeof window !== "undefined" && !initialized) {
    initialized = true;
    window.addEventListener("storage", handleStorage);
  }
  return next;
}

export function getTheme(): ThemeId {
  return currentTheme;
}

export function setTheme(theme: ThemeId): void {
  if (theme !== "blueprint" && theme !== "classic") return;
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // 隐私模式或存储受限时，本次会话仍切换主题
  }
  applyTheme(theme);
}

export function subscribeTheme(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useTheme(): { theme: ThemeId; setTheme: (theme: ThemeId) => void } {
  const theme = useSyncExternalStore(subscribeTheme, getTheme, () => DEFAULT_THEME);
  return { theme, setTheme };
}
