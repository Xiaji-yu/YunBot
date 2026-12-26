import type {
  MemoryItemResponse,
  MemoryPoint,
  NebulaCluster,
  NebulaResponse,
} from "./api";

/**
 * 真实 `agentcore.memory.nebula.build_payload` 输出的快照（3 个事实簇、
 * 2 个知识源、3 个会话、3 个用户核心，共 37 个点）。时间轨道点复用所属
 * 会话簇的全局 clusterIndex，并与会话恒星共享 itemId。
 */
const realClusters: NebulaCluster[] = [
  { tier: 0, label: "用户 #92994d68", size: 5, shown: 5, x: 0.0678, y: 0.5491, z: 0.5211 },
  { tier: 0, label: "用户 #7a9b4274", size: 5, shown: 5, x: -0.3406, y: 0.6607, z: -0.1582 },
  { tier: 0, label: "用户 #03e826a9", size: 5, shown: 5, x: -0.3771, y: 0.0733, z: 0.6558 },
  { tier: 1, label: "源 #1", size: 5, shown: 5, x: -0.8173, y: -0.188, z: -0.1903 },
  { tier: 1, label: "源 #2", size: 5, shown: 5, x: -0.2948, y: 0.2049, z: -0.7815 },
  { tier: 2, label: "会话 #42", size: 3, shown: 3, x: 0.6055, y: -0.4082, z: 0.1197, scope: "private" },
  { tier: 2, label: "会话 #43", size: 1, shown: 1, x: 0.2761, y: -0.1088, z: 0.6779, scope: "group" },
  { tier: 2, label: "会话 #44", size: 2, shown: 2, x: 0.1058, y: -0.7318, z: 0.0303, scope: "private" },
  { tier: 3, label: "用户 #92994d68", size: 8, shown: 1, x: 0.0678, y: 0.5491, z: 0.5211 },
  { tier: 3, label: "用户 #7a9b4274", size: 7, shown: 1, x: -0.3406, y: 0.6607, z: -0.1582 },
  { tier: 3, label: "用户 #03e826a9", size: 6, shown: 1, x: -0.3771, y: 0.0733, z: 0.6558 },
];

const realPoints: MemoryPoint[] = [
  [0.11, 0.564, 0.527, 0, 0, 101],
  [0.059, 0.579, 0.523, 0, 0, 102],
  [0.02, 0.553, 0.513, 0, 0, 103],
  [0.047, 0.521, 0.528, 0, 0, 104],
  [0.103, 0.528, 0.521, 0, 0, 105],
  [-0.381, 0.651, -0.156, 0, 1, 106],
  [-0.33, 0.628, -0.152, 0, 1, 107],
  [-0.294, 0.651, -0.167, 0, 1, 108],
  [-0.322, 0.687, -0.155, 0, 1, 109],
  [-0.376, 0.687, -0.153, 0, 1, 110],
  [-0.344, 0.054, 0.658, 0, 2, 111],
  [-0.334, 0.091, 0.647, 0, 2, 112],
  [-0.383, 0.103, 0.662, 0, 2, 113],
  [-0.424, 0.074, 0.657, 0, 2, 114],
  [-0.4, 0.044, 0.648, 0, 2, 115],
  [-0.815, -0.219, -0.182, 1, 3, 201],
  [-0.771, -0.197, -0.197, 1, 3, 202],
  [-0.791, -0.163, -0.191, 1, 3, 203],
  [-0.848, -0.163, -0.182, 1, 3, 204],
  [-0.862, -0.198, -0.198, 1, 3, 205],
  [-0.252, 0.189, -0.786, 1, 4, 206],
  [-0.262, 0.226, -0.785, 1, 4, 207],
  [-0.318, 0.233, -0.773, 1, 4, 208],
  [-0.342, 0.202, -0.787, 1, 4, 209],
  [-0.301, 0.175, -0.784, 1, 4, 210],
  [0.605, -0.408, 0.12, 2, 5, 42],
  [0.579, -0.377, 0.116, 4, 5, 42],
  [0.552, -0.414, 0.115, 4, 5, 42],
  [0.599, -0.443, 0.129, 4, 5, 42],
  [0.276, -0.109, 0.678, 2, 6, 43],
  [0.258, -0.14, 0.687, 4, 6, 43],
  [0.106, -0.732, 0.03, 2, 7, 44],
  [0.099, -0.767, 0.039, 4, 7, 44],
  [0.156, -0.745, 0.026, 4, 7, 44],
  [0.068, 0.549, 0.521, 3, 8, "opaque-user-a"],
  [-0.341, 0.661, -0.158, 3, 9, "opaque-user-b"],
  [-0.377, 0.073, 0.656, 3, 10, "opaque-user-c"],
];

const realNebulaPayload: NebulaResponse = {
  generated_at: 1_764_000_000,
  cache_ttl: 60,
  tiers: [
    { key: "facts", label: "长期事实", count: 15, shown: 15, clusters: 3 },
    { key: "kb", label: "知识库", count: 10, shown: 10, clusters: 2 },
    { key: "session", label: "会话", count: 6, shown: 3, clusters: 3 },
    { key: "user", label: "用户记忆", count: 3, shown: 3, clusters: 3 },
  ],
  clusters: realClusters,
  points: realPoints,
  sampling: {
    per_source_limit: 40,
    max_chunks: 3000,
    shown: 10,
    facts_per_user_limit: 40,
    facts_max: 3000,
    facts_shown: 15,
    user_core_limit: 512,
    user_core_total: 3,
    user_core_shown: 3,
  },
  db: {
    facts: 15,
    kb_chunks: 10,
    kb_sources: 2,
    messages: 6,
    sessions: 3,
    users: 3,
    user_state: 3,
    group_persona: 1,
    dim: 1024,
  },
  errors: [],
};

function cloneNebula(payload: NebulaResponse): NebulaResponse {
  return {
    ...payload,
    tiers: payload.tiers.map((tier) => ({ ...tier })),
    clusters: payload.clusters.map((cluster) => ({ ...cluster })),
    points: payload.points.map((point) => [...point] as unknown as MemoryPoint),
    sampling: { ...payload.sampling },
    db: { ...payload.db },
    ...(payload.errors ? { errors: [...payload.errors] } : {}),
  };
}

export function createNebulaFixture(
  overrides: Partial<NebulaResponse> = {},
): NebulaResponse {
  return { ...cloneNebula(realNebulaPayload), ...overrides };
}

export function emptyNebulaFixture(): NebulaResponse {
  return {
    generated_at: 1_764_000_000,
    cache_ttl: 60,
    tiers: [
      { key: "facts", label: "长期事实", count: 0, shown: 0, clusters: 0 },
      { key: "kb", label: "知识库", count: 0, shown: 0, clusters: 0 },
      { key: "session", label: "会话", count: 0, shown: 0, clusters: 0 },
      { key: "user", label: "用户记忆", count: 0, shown: 0, clusters: 0 },
    ],
    clusters: [],
    points: [],
    sampling: {
      per_source_limit: 40,
      max_chunks: 3000,
      shown: 0,
      facts_per_user_limit: 40,
      facts_max: 3000,
      facts_shown: 0,
      user_core_limit: 512,
      user_core_total: 0,
      user_core_shown: 0,
    },
    db: {
      facts: 0,
      kb_chunks: 0,
      kb_sources: 0,
      messages: 0,
      sessions: 0,
      users: 0,
      user_state: 0,
      group_persona: 0,
      dim: 0,
    },
    errors: [],
  };
}

export function factDetailFixture(
  overrides: Partial<MemoryItemResponse> = {},
): MemoryItemResponse {
  return {
    kind: "fact",
    id: 101,
    content: "部署前检查：确认测试通过，并保留回退路径。",
    source: "session:fixture",
    created_at: 1_764_000_000,
    user_label: "用户 #92994d68",
    ...overrides,
  };
}

export function kbDetailFixture(
  overrides: Partial<MemoryItemResponse> = {},
): MemoryItemResponse {
  return {
    kind: "kb",
    id: 201,
    chunk: "知识库片段：发布前先确认回退路径。",
    source_id: "1",
    created_at: 0,
    ...overrides,
  };
}

export function sessionDetailFixture(
  overrides: Partial<MemoryItemResponse> = {},
): MemoryItemResponse {
  return {
    kind: "session",
    id: "42",
    scope: "private",
    messages: 2,
    summary: "本次会话讨论了发布前检查与回退方案。",
    recent: [
      { role: "user", text: "发布前需要检查什么？", created_at: 1_764_000_000 },
      { role: "assistant", text: "测试、备份与回退路径。", created_at: 1_764_000_010 },
    ],
    ...overrides,
  };
}

export function userDetailFixture(
  overrides: Partial<MemoryItemResponse> = {},
): MemoryItemResponse {
  return {
    kind: "user",
    id: "opaque-user-a",
    persona: "偏好简洁、可验证的技术说明。",
    persona_growth: "关系逐渐亲近",
    facts: 1,
    sessions: 4,
    messages: 12,
    chat_count: 4,
    user_label: "用户 #92994d68",
    ...overrides,
  };
}
