import type { OverviewPayload } from "../../lib/api/types";

export const overviewFixture: OverviewPayload = {
  generated_at: Date.UTC(2026, 11, 26, 2, 0, 0) / 1000,
  errors: [],
  llm: {
    active: "fallback-engine",
    line: "fallback",
    primary: "primary-engine",
    fallback: "fallback-engine",
    default: "primary-engine",
    source: "providers",
    active_id: "provider-fallback",
    pool: ["primary-engine", "fallback-engine"],
    chain: ["primary-engine", "fallback-engine"],
  },
  bots: [{ self_id: "123456789" }],
  budget: {
    today: {
      date: "2026-12-26",
      prompt: 12_000,
      completion: 6_000,
      embedding_tokens: 2_000,
      chat_requests: 42,
      embedding_requests: 7,
      by_model: {
        "primary-engine": { prompt: 12_000, completion: 6_000, requests: 42 },
      },
      by_route: {
        chat: { prompt: 12_000, completion: 6_000, requests: 42 },
      },
      cache_read_tokens: 1_000,
      cache_write_tokens: 0,
      cache_input_tokens: 0,
      cache_reported_requests: 3,
      total: 18_000,
    },
    cost_today: 0.1234,
    daily_tokens: 100_000,
    enforce: true,
    history: null,
    series: Array.from({ length: 15 }, (_, index) => {
      const total = (index + 1) * 1_000;
      return {
        date: `2026-12-${String(index + 12).padStart(2, "0")}`,
        prompt: total * 0.7,
        completion: total * 0.3,
        total,
        chat_requests: index + 1,
        embedding_tokens: (index + 1) * 10,
        embedding_requests: index + 1,
      };
    }),
  },
  memory_backend: "JsonMemory",
  skills: [
    { name: "web_search", permission: "public" },
    { name: "file_sender", permission: "side_effect" },
  ],
  persona_default: "工程助理",
  kb: {
    stats: { chunks: 128, sources: 6 },
    describe: "知识库已启用，向量检索在线。",
  },
  flags: { group_context: true, vision: false },
  pending: {
    errors: [],
    outbox_uncertain: [
      {
        ts: Date.UTC(2026, 11, 26, 1, 42, 0) / 1000,
        target: "group:123456789",
        outcome: "uncertain",
        ref: "evt-outbox-01",
        detail: "timeout",
      },
    ],
    budget_blocked: {
      limit: 20,
      targets: {
        "group:123456789": { total: 20, reminder: 12, nudge: 8 },
      },
    },
    one_shot_jobs: [
      {
        id: "once-morning-brief",
        name: "晨间摘要",
        to: "private:987654321",
        cron: "0 9 * * *",
        tz: "Asia/Shanghai",
        next_run_at_ms: Date.UTC(2026, 11, 26, 1, 0, 0),
        last_status: "pending",
        overdue: true,
      },
    ],
    one_shot_jobs_total: 1,
    one_shot_jobs_errors: 0,
  },
  recent_events: [
    {
      ts: Date.UTC(2026, 11, 26, 1, 55, 0) / 1000,
      kind: "llm_fallback",
      from: "primary-engine",
      to: "fallback-engine",
    },
    {
      ts: Date.UTC(2026, 11, 26, 1, 50, 0) / 1000,
      kind: "bot_connected",
      self_id: "123456789",
    },
  ],
};

export function createOverviewFixture(
  overrides: Partial<OverviewPayload> = {},
): OverviewPayload {
  return { ...overviewFixture, ...overrides };
}

export const emptyOverviewFixture: OverviewPayload = {
  generated_at: Date.UTC(2026, 11, 26, 2, 0, 0) / 1000,
  errors: [],
  llm: null,
  bots: [],
  budget: null,
  memory_backend: null,
  skills: [],
  persona_default: null,
  kb: null,
  flags: null,
  pending: null,
  recent_events: [],
};
