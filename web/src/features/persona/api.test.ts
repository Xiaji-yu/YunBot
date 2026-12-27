import { beforeEach, describe, expect, it, vi } from "vitest";
import { getPersonaDetail, mutatePersona, personaErrorMessage } from "./api";
import { ApiError } from "../../lib/api/client";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock("../../lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api/client")>();
  return {
    ...actual,
    api: { ...actual.api, get: mocks.get, post: mocks.post },
  };
});

describe("persona api", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.get.mockResolvedValue({ name: "writer" });
    mocks.post.mockResolvedValue({ ok: true });
  });

  it("encodes the persona name in the detail path and forwards AbortSignal", async () => {
    const controller = new AbortController();
    await getPersonaDetail("a/b c", controller.signal);

    expect(mocks.get).toHaveBeenCalledWith("/personas/detail/a%2Fb%20c", controller.signal);
  });

  it("maps stale revision conflicts to a refresh-and-retry message", () => {
    expect(personaErrorMessage(new ApiError(409, "stale_revision")))
      .toBe("状态已变化，请刷新后重新发起。");
  });

  it("uses the existing save, delete and group endpoints without changing payload semantics", async () => {
    const signal = new AbortController().signal;
    await mutatePersona({ kind: "save", payload: { name: "writer", description: "", body: "x", default: false } }, signal);
    await mutatePersona({ kind: "delete", payload: { name: "writer" } }, signal);
    await mutatePersona({ kind: "group", payload: { action: "save", group_id: "123", persona: "writer" } }, signal);

    expect(mocks.post).toHaveBeenNthCalledWith(1, "/personas/save", {
      name: "writer",
      description: "",
      body: "x",
      default: false,
    }, signal);
    expect(mocks.post).toHaveBeenNthCalledWith(2, "/personas/delete", { name: "writer" }, signal);
    expect(mocks.post).toHaveBeenNthCalledWith(3, "/personas/group", {
      action: "save",
      group_id: "123",
      persona: "writer",
    }, signal);
  });
});
