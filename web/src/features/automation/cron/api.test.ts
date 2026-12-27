import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../../lib/api/client";
import { confirmCron, getCronDetail } from "./api";
import type { CronKind } from "./types";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock("../../../lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../lib/api/client")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      get: mocks.get,
      post: mocks.post,
    },
  };
});

describe("cron api", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("fetches detail with a whitelisted kind and encoded id", async () => {
    const signal = new AbortController().signal;
    mocks.get.mockResolvedValueOnce({ kind: "agent_turn" });

    await getCronDetail("agent_turn", "job/with space?", signal);

    expect(mocks.get).toHaveBeenCalledWith(
      "/cron/detail/agent_turn/job%2Fwith%20space%3F",
      signal,
    );
  });

  it("rejects an invalid detail kind before requesting", async () => {
    await expect(getCronDetail("other" as CronKind, "job-1")).rejects.toThrow("任务类型不合法");
    expect(mocks.get).not.toHaveBeenCalled();
  });

  it("sends the frozen revision with run confirmation", async () => {
    mocks.post.mockResolvedValueOnce({ ok: true, message: "started", run_id: "run-1" });

    await confirmCron({
      action: "run",
      id: "job-1",
      confirm_token: "token",
      confirm_nonce: "nonce",
      revision: "rev-1",
    });

    expect(api.post).toHaveBeenCalledWith("/cron/run", {
      id: "job-1",
      confirm_token: "token",
      confirm_nonce: "nonce",
      revision: "rev-1",
    });
  });
});
