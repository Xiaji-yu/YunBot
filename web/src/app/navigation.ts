export interface NavItem {
  to: string;
  label: string;
  code: string;
  description: string;
  end?: boolean;
  children?: NavItem[];
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "工作台",
    items: [
      {
        to: "/overview",
        label: "工作台",
        code: "01",
        description: "运行状态与关键数据总览",
        end: true,
      },
    ],
  },
  {
    label: "配置",
    items: [
      {
        to: "/settings/models",
        label: "模型与检索",
        code: "02",
        description: "模型协议、嵌入与检索参数",
      },
      {
        to: "/settings/speech",
        label: "语音",
        code: "03",
        description: "语音识别与合成",
      },
      {
        to: "/settings/mcp",
        label: "MCP",
        code: "04",
        description: "外部工具与 MCP 服务",
      },
      {
        to: "/settings/persona",
        label: "人格",
        code: "05",
        description: "机器人身份与行为设定",
      },
      {
        to: "/settings/advanced",
        label: "高级",
        code: "06",
        description: "协议端、数据库、Web 与运维配置",
      },
    ],
  },
  {
    label: "自动化",
    items: [
      {
        to: "/automation/cron",
        label: "定时任务",
        code: "07",
        description: "计划任务与执行记录",
      },
      {
        to: "/automation/nudge",
        label: "主动触发",
        code: "08",
        description: "主动消息规则与触发条件",
      },
    ],
  },
  {
    label: "数据与维护",
    items: [
      {
        to: "/data/memory",
        label: "记忆",
        code: "09",
        description: "记忆星云与单条详情",
      },
      {
        to: "/data/groups",
        label: "群统计",
        code: "10",
        description: "群活跃度与成本统计",
      },
      {
        to: "/data/backup",
        label: "备份",
        code: "11",
        description: "备份、校验与恢复入口",
      },
    ],
  },
  {
    label: "系统",
    items: [
      {
        to: "/system/logs",
        label: "日志",
        code: "12",
        description: "运行、诊断与审计事件",
      },
    ],
  },
];

// 已有独立页面的设置簇不再在“全部设置”子菜单中重复出现。
export const DEDICATED_SETTING_CLUSTERS = new Set([
  "llm",
  "embedding",
  "search",
  "tts",
  "persona",
  "nudge",
  "advanced",
]);

// 其余设置簇按业务域归纳，避免侧栏成为平铺长列表。
export const SETTING_CLUSTER_GROUPS: Array<{ label: string; ids: string[] }> = [
  { label: "对话与内容", ids: ["messaging", "vision", "docs", "music"] },
  { label: "记忆与知识", ids: ["memory", "history", "kb"] },
  { label: "数据与归档", ids: ["stats", "archive", "backup", "group_archive"] },
  { label: "推送与出站", ids: ["outbound", "push"] },
];

// 独立设置页与设置簇的导航路径（用于搜索结果展示选项所在位置）。
const DEDICATED_SETTING_PATHS: Record<string, string[]> = {
  llm: ["配置", "模型与检索"],
  embedding: ["配置", "模型与检索"],
  search: ["配置", "模型与检索"],
  tts: ["配置", "语音"],
  persona: ["配置", "人格"],
  nudge: ["自动化", "主动触发"],
  advanced: ["配置", "高级"],
};

export function settingClusterPath(clusterId: string, clusterTitle: string): string {
  const dedicated = DEDICATED_SETTING_PATHS[clusterId];
  if (dedicated) return dedicated.join(" / ");
  const group = SETTING_CLUSTER_GROUPS.find((entry) => entry.ids.includes(clusterId));
  return ["配置", group?.label, clusterTitle].filter(Boolean).join(" / ");
}

export function navPagePath(groupLabel: string, itemLabel: string): string {
  return groupLabel === itemLabel ? itemLabel : `${groupLabel} / ${itemLabel}`;
}

export const PAGE_META = new Map(
  NAV_GROUPS.flatMap((group) =>
    group.items.flatMap((item) => [
      [
        item.to,
        { title: item.label, description: item.description, code: item.code },
      ] as const,
      ...(item.children ?? []).map(
        (child) =>
          [
            child.to,
            {
              title: child.label,
              description: child.description,
              code: child.code,
            },
          ] as const,
      ),
    ]),
  ),
);

PAGE_META.set("/settings", {
  title: "设置详情",
  description: "按功能簇筛选并编辑配置项",
  code: "13",
});

export const MOBILE_PRIMARY = [
  NAV_GROUPS[0].items[0],
  NAV_GROUPS[1].items[0],
  NAV_GROUPS[2].items[0],
  NAV_GROUPS[3].items[0],
];
