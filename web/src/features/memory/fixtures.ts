import type {
  MemoryItemResponse,
  MemoryPoint,
  NebulaResponse,
} from "./api";

export function createNebulaFixture(
  overrides: Partial<NebulaResponse> = {},
): NebulaResponse {
  const facts: MemoryPoint[] = Array.from({ length: 26 }, (_, index): MemoryPoint => [
    (index % 7) / 7,
    (index % 5) / 5,
    (index % 3) / 3,
    0,
    index % 2,
    `fact-${String(index + 1).padStart(2, "0")}`,
  ]);
  const sessions: MemoryPoint[] = [
    [0.2, 0.3, 0.4, 2, 0, "session-01"],
    [0.4, 0.3, 0.5, 2, 0, "session-02"],
    [0.6, 0.3, 0.6, 2, 0, "session-03"],
  ];
  const users: MemoryPoint[] = [
    [0.3, 0.7, 0.2, 3, 0, "opaque-user-a"],
    [0.5, 0.7, 0.4, 3, 0, "opaque-user-b"],
  ];
  const knowledge: MemoryPoint[] = [[0.8, 0.2, 0.7, 1, 0, "kb-01"]];
  const timeline: MemoryPoint[] = [[0.9, 0.9, 0.1, 4, 0, 0]];

  return {
    generated_at: 1_764_000_000,
    cache_ttl: 60,
    tiers: [
      { key: "fact", label: "事实" },
      { key: "kb", label: "知识" },
      { key: "session", label: "会话摘要" },
      { key: "user", label: "用户" },
      { key: "timeline", label: "时间轨道" },
    ],
    clusters: [
      { tier: 0, label: "项目事实", size: 80, shown: 13, x: 0.1, y: 0.2, z: 0.3 },
      { tier: 0, label: "偏好事实", size: 40, shown: 13, x: 0.2, y: 0.3, z: 0.4 },
      { tier: 1, label: "知识库", size: 12, shown: 1, x: 0.8, y: 0.2, z: 0.7 },
      { tier: 2, label: "会话摘要", size: 30, shown: 3, x: 0.4, y: 0.3, z: 0.5 },
      { tier: 3, label: "用户画像", size: 8, shown: 2, x: 0.4, y: 0.7, z: 0.3 },
      { tier: 4, label: "时间轨道", size: 50, shown: 1, x: 0.9, y: 0.9, z: 0.1 },
    ],
    points: [...facts, ...knowledge, ...sessions, ...users, ...timeline],
    sampling: { total: 120, shown: 33 },
    db: { facts: 120, kb: 12, sessions: 30, users: 8 },
    errors: [],
    ...overrides,
  };
}

export function emptyNebulaFixture(): NebulaResponse {
  return createNebulaFixture({
    points: [],
    clusters: [],
    sampling: { total: 0, shown: 0 },
    db: {},
  });
}

export function factDetailFixture(
  overrides: Partial<MemoryItemResponse> = {},
): MemoryItemResponse {
  return {
    content: "部署前检查：确认测试通过，并保留回退路径。",
    source: "session:fixture",
    created_at: 1_764_000_000,
    user_label: "fixture-user",
    ...overrides,
  };
}

export function sessionDetailFixture(): MemoryItemResponse {
  return {
    summary: "本次会话讨论了发布前检查与回退方案。",
    scope: { channel: "fixture-group" },
    messages: [
      { role: "user", content: "发布前需要检查什么？" },
      { role: "assistant", content: "测试、备份与回退路径。" },
    ],
    recent: ["测试通过", "等待确认"],
  };
}

export function userDetailFixture(): MemoryItemResponse {
  return {
    persona: "偏好简洁、可验证的技术说明。",
    persona_growth: { fixtures: 2 },
    facts: ["偏好中文回复"],
    sessions: 4,
    messages: 12,
    chat_count: 4,
    user_label: "fixture-hash",
  };
}
