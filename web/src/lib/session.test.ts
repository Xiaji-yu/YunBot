import { describe, expect, it, vi } from "vitest";
import {
  clearPrefilledToken,
  clearSession,
  consumeTokenFragment,
  readSession,
  takePrefilledToken,
  UNAUTHORIZED_EVENT,
  writeSession,
} from "./session";

describe("web session", () => {
  it("stores only the server-issued session token", () => {
    writeSession("session-value");
    expect(readSession()).toBe("session-value");
    clearSession();
    expect(readSession()).toBe("");
  });

  it("consumes the one-time token fragment before it can remain in history", () => {
    window.history.replaceState(null, "", "/#token=one-time");
    consumeTokenFragment();
    expect(window.location.hash).toBe("");
    expect(takePrefilledToken()).toBe("one-time");
    expect(takePrefilledToken()).toBe("one-time");
    clearPrefilledToken();
    expect(takePrefilledToken()).toBe("");
  });

  it("dispatches the unauthorized event for the auth boundary", () => {
    const listener = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, listener);
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    window.removeEventListener(UNAUTHORIZED_EVENT, listener);
    expect(listener).toHaveBeenCalledOnce();
  });
});
