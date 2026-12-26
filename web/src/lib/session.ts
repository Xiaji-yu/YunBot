export const SESSION_KEY = "agent_web_token";
export const UNAUTHORIZED_EVENT = "yunbot:unauthorized";

let prefilledToken: string | null = null;

export function readSession(): string {
  try {
    return sessionStorage.getItem(SESSION_KEY) ?? "";
  } catch {
    return "";
  }
}

export function writeSession(session: string): void {
  try {
    sessionStorage.setItem(SESSION_KEY, session);
  } catch {
    // The API still works for this mount; a later reload will require login again.
  }
}

export function clearSession(): void {
  try {
    sessionStorage.removeItem(SESSION_KEY);
  } catch {
    // Storage can be unavailable in hardened/private browser contexts.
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
