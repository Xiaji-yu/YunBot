import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../lib/api/client";
import { SESSION_KEY, UNAUTHORIZED_EVENT } from "../../lib/session";
import { buildLogQueryString, downloadLogFile, getLogWindow } from "./api";
import { createLogWindowFixture } from "./fixtures";

function jsonResponse(payload: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(payload),
    blob: async () => new Blob([JSON.stringify(payload)]),
  } as unknown as Response;
}

describe("logs api", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  it("builds encoded query strings and omits empty or zero values", () => {
    const query = buildLogQueryString({
      file: "agent.log",
      bytes: 65536,
      after: 0,
      level: "ERROR",
      module: "agentcore.llm",
      grep: "a+b c&d",
    });
    const parsed = new URLSearchParams(query);
    expect(parsed.get("file")).toBe("agent.log");
    expect(parsed.get("bytes")).toBe("65536");
    expect(parsed.get("after")).toBeNull();
    expect(parsed.get("level")).toBe("ERROR");
    expect(parsed.get("module")).toBe("agentcore.llm");
    expect(parsed.get("grep")).toBe("a+b c&d");

    const minimal = new URLSearchParams(
      buildLogQueryString({ file: "agent.log", bytes: 65536, after: 12 }),
    );
    expect(minimal.get("after")).toBe("12");
    expect(minimal.get("level")).toBeNull();
    expect(minimal.get("module")).toBeNull();
    expect(minimal.get("grep")).toBeNull();
  });

  it("requests a log window with Bearer session and no credential in the URL", async () => {
    sessionStorage.setItem(SESSION_KEY, "fake-session-value");
    const fixture = createLogWindowFixture();
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse(fixture));
    const controller = new AbortController();

    const result = await getLogWindow(
      {
        file: "agent.log.2026-12-25",
        bytes: 131072,
        after: 42,
        level: "WARNING",
        module: "agentcore",
        grep: "timeout",
      },
      controller.signal,
    );

    expect(result).toEqual(fixture);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain("/agent-web/api/logs?");
    expect(url).not.toContain("fake-session-value");
    expect(url).not.toContain("session");
    const parsed = new URL(String(url), "http://localhost");
    expect(parsed.searchParams.get("file")).toBe("agent.log.2026-12-25");
    expect(parsed.searchParams.get("bytes")).toBe("131072");
    expect(parsed.searchParams.get("after")).toBe("42");
    expect(parsed.searchParams.get("level")).toBe("WARNING");
    expect(parsed.searchParams.get("module")).toBe("agentcore");
    expect(parsed.searchParams.get("grep")).toBe("timeout");
    const headers = init?.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer fake-session-value");
    expect(init?.signal).toBe(controller.signal);
  });

  it("downloads logs as a blob with encoded file name and Bearer session", async () => {
    sessionStorage.setItem(SESSION_KEY, "download-session");
    const blob = new Blob(["line one\nline two\n"], { type: "text/plain" });
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      blob: async () => blob,
      text: async () => "",
    } as unknown as Response);
    const controller = new AbortController();

    const result = await downloadLogFile("agent.log.2026-12-25", controller.signal);

    expect(result).toBe(blob);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(
      "/agent-web/api/logs/download?file=agent.log.2026-12-25",
    );
    expect(String(url)).not.toContain("download-session");
    const headers = init?.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer download-session");
    expect(headers.Accept).toContain("text/plain");
    expect(init?.cache).toBe("no-store");
    expect(init?.signal).toBe(controller.signal);
  });

  it("rejects an oversized download from Content-Length before reading the body", async () => {
    const blob = vi.fn(async () => new Blob(["123456"]));
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "Content-Length": "6", "Content-Type": "text/plain" }),
      body: null,
      blob,
    } as unknown as Response);

    await expect(downloadLogFile("agent.log", undefined, 5)).rejects.toMatchObject({
      name: "ApiError",
      status: 413,
    });
    expect(blob).not.toHaveBeenCalled();
  });

  it("enforces the download limit while reading a streamed text response", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode("123456"));
        controller.close();
      },
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "Content-Type": "text/plain; charset=utf-8" }),
      body,
      blob: async () => new Blob(["123456"]),
    } as unknown as Response);

    await expect(downloadLogFile("agent.log", undefined, 5)).rejects.toMatchObject({
      name: "ApiError",
      status: 413,
    });
  });

  it("surfaces download errors and notifies on unauthorized", async () => {
    const unauthorized = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, unauthorized);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ detail: "file not found" }, 404),
    );

    await expect(downloadLogFile("agent.log")).rejects.toMatchObject({
      name: "ApiError",
      status: 404,
      detail: "file not found",
    });

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ detail: "unauthorized" }, 401),
    );
    await expect(downloadLogFile("agent.log")).rejects.toBeInstanceOf(ApiError);
    expect(unauthorized).toHaveBeenCalledTimes(1);
    window.removeEventListener(UNAUTHORIZED_EVENT, unauthorized);
  });
});
