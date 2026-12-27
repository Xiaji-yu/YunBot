export const SESSION_KEY = "agent_web_token";
export const UNAUTHORIZED_EVENT = "yunbot:unauthorized";

let prefilledToken: string | null = null;
let memorySession: string | null = null;
let storageWriteFailed = false;

export function readSession(): string {
  if (storageWriteFailed && memorySession !== null) {
    return memorySession;
  }
  try {
    const stored = sessionStorage.getItem(SESSION_KEY);
    if (stored !== null) {
      memorySession = stored;
      return stored;
    }
    memorySession = null;
    return "";
  } catch {
    return memorySession ?? "";
  }
}

export function writeSession(session: string): void {
  memorySession = session;
  try {
    sessionStorage.setItem(SESSION_KEY, session);
    storageWriteFailed = false;
  } catch {
    // Keep the in-memory fallback so this tab can keep making authenticated
    // requests even when sessionStorage is unavailable or over quota.
    storageWriteFailed = true;
  }
}

export function clearSession(): void {
  memorySession = "";
  try {
    sessionStorage.removeItem(SESSION_KEY);
    storageWriteFailed = false;
  } catch {
    storageWriteFailed = true;
  }
}

/**
 * `#token=` is a one-time prefill shortcut, never a data-plane credential.
 * Consume it before rendering so it cannot remain in browser history/screenshots.
 */
export function consumeTokenFragment(): void {
  if (prefilledToken !== null) return;
  const match = window.location.hash.match(/(?:^#|&)token=([^&]+)/);
  if (!match) return;
  try {
    prefilledToken = decodeURIComponent(match[1]);
  } catch {
    prefilledToken = "";
  }
  window.history.replaceState(
    null,
    "",
    `${window.location.pathname}${window.location.search}`,
  );
}

export function takePrefilledToken(): string {
  consumeTokenFragment();
  return prefilledToken ?? "";
}

export function clearPrefilledToken(): void {
  prefilledToken = null;
}

export function notifyUnauthorized(): void {
  window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
}
