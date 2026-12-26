import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_KEY } from "../../lib/session";
import { getMemoryItem, getMemoryNebula } from "./api";
import { createNebulaFixture, factDetailFixture } from "./fixtures";

const fetchMock = vi.fn();

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("memory api", () => {
  beforeEach(() => {
    sessionStorage.setItem(SESSION_KEY, "unit-session");
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("uses the agent-web prefix, Bearer session and AbortSignal", async () => {
    const payload = createNebulaFixture();
    const controller = new AbortController();
    fetchMock.mockResolvedValue(jsonResponse(payload));

    await expect(getMemoryNebula(false, controller.signal)).resolves.toEqual(payload);

    expect(fetchMock).toHaveBeenCalledWith(
      "/agent-web/api/memory/nebula?refresh=0",
      expect.objectContaining({
        method: "GET",
        signal: expect.any(AbortSignal),
        credentials: "same-origin",
        cache: "no-store",
      }),
    );
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer unit-session");
    expect(String(fetchMock.mock.calls[0][0])).not.toContain("unit-session");
  });

  it("requests a fresh index with refresh=1", async () => {
    fetchMock.mockResolvedValue(jsonResponse(createNebulaFixture()));

    await getMemoryNebula(true);

    expect(fetchMock.mock.calls[0][0]).toBe(
      "/agent-web/api/memory/nebula?refresh=1",
    );
  });

  it("encodes opaque item ids instead of interpolating them", async () => {
    fetchMock.mockResolvedValue(jsonResponse(factDetailFixture()));

    await getMemoryItem("user", "opaque/token?x=1&y=2");

    expect(fetchMock.mock.calls[0][0]).toBe(
      "/agent-web/api/memory/nebula/item?kind=user&id=opaque%2Ftoken%3Fx%3D1%26y%3D2",
    );
  });

  it("preserves AbortError for query cancellation", async () => {
    fetchMock.mockRejectedValue(new DOMException("Aborted", "AbortError"));

    await expect(getMemoryNebula(false, new AbortController().signal)).rejects.toMatchObject({
      name: "AbortError",
    });
  });
});
