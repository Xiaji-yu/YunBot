import type { GroupStatsGroup, GroupStatsPayload } from "./types";

export function createGroup(
  overrides: Partial<GroupStatsGroup> & Pick<GroupStatsGroup, "group_id">,
): GroupStatsGroup {
  return {
    msgs: 120,
    users: 18,
    window_total: 120,
    top: [
      {
        user_id: "10001",
        nickname: "阿青",
        msgs: 42,
        pct: 35,
      },
      {
        user_id: "10002",
        nickname: "",
        msgs: 21,
        pct: 17.5,
      },
    ],
    words: [
      { word: "部署", count: 9 },
      { word: "日志", count: 5 },
    ],
    hours: { "0": 1, "9": 20, "14": 12, "21": 3 },
    ...overrides,
  };
}

const lastGroups = [
  createGroup({ group_id: "100001", window_total: 120, users: 18 }),
  createGroup({
    group_id: "100002",
    msgs: 64,
    window_total: 64,
    users: 9,
    top: [
      { user_id: "20001", nickname: "小满", msgs: 30, pct: 46.9 },
      { user_id: "20002", nickname: "老周", msgs: 12, pct: 18.8 },
    ],
    words: [{ word: "测试", count: 7 }],
    hours: { "10": 8, "11": 4 },
  }),
];

const currentGroups = [
  createGroup({
    group_id: "100001",
    msgs: 48,
    window_total: 48,
    users: 11,
    top: [{ user_id: "10001", nickname: "阿青", msgs: 18, pct: 37.5 }],
    words: [{ word: "发布", count: 4 }],
    hours: { "8": 6, "15": 9 },
  }),
  createGroup({
    group_id: "100003",
    msgs: 22,
    window_total: 22,
    users: 5,
    top: [{ user_id: "30001", nickname: "新成员", msgs: 9, pct: 40.9 }],
    words: [{ word: "欢迎", count: 3 }],
    hours: { "19": 5 },
  }),
];

export const groupStatsFixture: GroupStatsPayload = {
  enabled: true,
  window: { start: "2026-12-14", end: "2026-12-20" },
  groups: lastGroups,
  windows: [
    {
      key: "last",
      label: "上周",
      start: "2026-12-14",
      end: "2026-12-20",
      groups: lastGroups,
    },
    {
      key: "current",
      label: "本周（进行中）",
      start: "2026-12-21",
      end: "2026-12-27",
      groups: currentGroups,
    },
  ],
  generated_at: Date.UTC(2026, 11, 26, 2, 0, 0) / 1000,
};

export function createGroupStatsFixture(
  overrides: Partial<GroupStatsPayload> = {},
): GroupStatsPayload {
  return { ...groupStatsFixture, ...overrides };
}

export const disabledGroupStatsFixture: GroupStatsPayload = {
  enabled: false,
  window: null,
  groups: [],
  windows: [],
  generated_at: Date.UTC(2026, 11, 26, 2, 0, 0) / 1000,
};

export const emptyGroupStatsFixture: GroupStatsPayload = {
  enabled: true,
  window: { start: "2026-12-14", end: "2026-12-20" },
  groups: [],
  windows: [
    {
      key: "last",
      label: "上周",
      start: "2026-12-14",
      end: "2026-12-20",
      groups: [],
    },
    {
      key: "current",
      label: "本周（进行中）",
      start: "2026-12-21",
      end: "2026-12-27",
      groups: [],
    },
  ],
  generated_at: Date.UTC(2026, 11, 26, 2, 0, 0) / 1000,
};

export function createManyGroupsFixture(count = 6): GroupStatsPayload {
  const groups = Array.from({ length: count }, (_, index) =>
    createGroup({
      group_id: String(700001 + index),
      window_total: 20 + index,
      users: 4 + index,
      top: [{ user_id: String(800001 + index), nickname: `成员${index + 1}`, msgs: 10, pct: 50 }],
      words: [{ word: `词${index + 1}`, count: 2 }],
      hours: { "9": index + 1 },
    }),
  );
  return createGroupStatsFixture({
    window: { start: "2026-12-14", end: "2026-12-20" },
    groups,
    windows: [
      {
        key: "last",
        label: "上周",
        start: "2026-12-14",
        end: "2026-12-20",
        groups,
      },
      {
        key: "current",
        label: "本周（进行中）",
        start: "2026-12-21",
        end: "2026-12-27",
        groups: [],
      },
    ],
  });
}
