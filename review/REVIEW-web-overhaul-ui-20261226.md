# YunBot Web 控制台改版 UI 与导航专题评审

**评审范围**：`bed3f3d7..workdir`（`refactor/web-overhaul` 未提交工作区；上一轮 [REVIEW-web-overhaul.md](REVIEW-web-overhaul.md) 修复后的 UI/导航/交互复审）
**评审日期**：2026-12-26
**评审方式**：主代理逐条审查（按用户要求未启用子代理/Workflow）+ 隔离浏览器、单测与门禁实证
**工作区状态**：有未提交改动；`main..HEAD` 无新提交，旧版页面实现未删除，未访问生产或生产数据库

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **M**（无新增 H） |
| Push 条件 | **暂不具备**：需先处理 M1、M2；建议同时处理 L1、L2 |
| 新导航可达性 | 6 个专用设置簇被过滤后没有任何 UI 入口（M1） |
| 文档一致性 | README 之外的导航/验收文档仍把“全部设置”当作常驻菜单（M2） |
| 测试与门禁 | 前端 218 passed、34 E2E、lint/typecheck/build/生成产物通过；Python 全量 6423 passed / 125 skipped / 1 xfailed；ruff/format/pyright/依赖审计/文档计数通过 |
| 上一轮问题 | H1、M1–M6 修复仍在工作区，定向与全量回归通过；未发现回退 |

## 1. 已实证的问题

### M1 六个被去重的设置簇失去所有导航入口

**位置**：`web/src/app/AppShell.tsx:25-28`、`web/src/app/navigation.ts:110-118`（`/settings` 常驻菜单也已从 `web/src/app/navigation.ts` 的配置组移除）

```tsx
const clusters = settings.data?.clusters ?? [];
const visibleClusters = clusters.filter(
  (cluster) => !DEDICATED_SETTING_CLUSTERS.has(cluster.id),
);
```

```ts
// 已有独立页面的设置簇不再在“全部设置”子菜单中重复出现。
export const DEDICATED_SETTING_CLUSTERS = new Set([
  "llm",
  "embedding",
  "search",
  "tts",
  "persona",
  "nudge",
]);
```

**影响**：`llm/embedding/search/tts/persona/nudge` 被过滤后不再出现在侧栏，而“全部设置”菜单项也已取消；侧栏没有任何精确 `/settings` 或 `/settings?cluster=...` 的入口。当前实际设置 API 中这 6 个簇共 63 个配置键，而专用页面并不覆盖全部原始键（例如 `AGENT_PERSONA_GROWTH_MAX_CHARS`、`LLM_TEMPERATURE` 在对应专用页没有可编辑入口）。用户只能手工输入 `/agent-beta/settings?cluster=...` 才能到达，形成功能可达性回退。

**复现**：隔离浏览器登录后展开全部 5 个顶级配置分组，菜单里的设置链接只有 4 个专用页面和 14 个可见簇；精确 `/settings` 链接数 = 0，6 个隐藏簇链接数 = 0；直接访问 `/agent-beta/settings?cluster=llm` 时页面正常显示“模型与 LLM”。**结论：已复现【已复现】verified。**

**建议**：取消“全部设置”菜单后，至少保留一种可达全部配置的入口（例如在每个专用页内链接到对应簇，或在侧栏保留“全部配置”入口），并增加测试断言所有后端设置簇都能从某个菜单路径到达。

### M2 导航与验收文档仍声称“全部设置”是常驻业务页

**位置**：`docs/features-interaction.md:327-329`、`docs/plan-web-refactor.md:54-67`、`docs/operations.md:59-62`

```text
桌面端使用左侧分组侧边栏，按“工作台 / 配置 / 自动化 /
数据与维护 / 系统”组织 12 个业务页：总览、模型与检索、语音、MCP、人格、全部设置、
定时任务、主动触发、记忆、群统计、备份、日志。
```

`docs/plan-web-refactor.md` 的信息架构表仍列出“配置 | 全部设置 | `/settings`”；`docs/operations.md` 的 P4 验收步骤仍要求验收 12 个路由中的“全部设置”。实际导航已移除该入口，改为 4 个专用页面 + 动态配置分组，`/settings` 仅保留直达路由；导航也不再是原先的固定 12 项。操作人员按文档验收会找不到入口，属于声称与实现不一致。**结论：静态核对 + 浏览器核对【已复现】verified。**

**建议**：同步三份文档与 `docs/plan-web-refactor.md` 的页面映射、导航描述和验收清单，明确 `/settings` 是直达/筛选路由，以及新增的顶级分组折叠行为。

### L1 折叠分组状态在浏览器前进/后退后不与当前簇同步

**位置**：`web/src/app/AppShell.tsx:39-44`

```tsx
const activeGroup =
  SETTING_CLUSTER_GROUPS.find((group) => group.ids.includes(activeCluster))?.label ??
  (activeCluster ? "其他" : "");
const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() =>
  activeGroup ? { [activeGroup]: true } : {},
);
```

**复现**：从 `/settings?cluster=messaging` 开始，点击折叠“对话与内容”，再展开“记忆与知识”并点击“长期记忆”，然后浏览器后退回 `/settings?cluster=messaging`；此时“对话与内容”仍是 `aria-expanded=false`，激活的“消息与交互”链接不渲染（`count=0`）。状态只在首次挂载初始化，未跟随 `activeCluster` 改变。**结论【已复现】verified。**

**建议**：路由/查询变化时同步展开当前簇所属分组（可用上一次 activeGroup 的派生状态），并补充前进/后退回归用例。

### L2 “设置详情”与页面内标题“全部设置”命名不一致

**位置**：`web/src/app/navigation.ts` 的 `PAGE_META.set("/settings", { title: "设置详情", ... })` 与 `web/src/features/settings/SettingsPage.tsx:102` 的 `title="全部设置"`

**影响**：移除“全部设置”菜单后，顶栏显示“设置详情”而页面大标题仍为“全部设置”，与文档和用户所称入口不一致，容易误导验收。**结论：静态核对【推演】high。**

**建议**：统一为“设置详情”或保留一个明确的统一名称，并同步文档。

### L3 配置分组每次认证页面加载都会请求完整设置响应

**位置**：`web/src/app/AppShell.tsx:18-19`（`ConfigSettingsNav` 始终挂载并调用 `useSettingsQuery()`）

**影响**：即使打开总览/日志，侧栏也会额外请求 `/agent-web/api/settings`；设置接口失败时每个页面都会在侧栏显示“配置分组读取失败”。当前未导致功能错误，但增加了首屏网络耦合。**结论：静态阅读【推演】high（未单独量化网络开销）。**

**建议**：仅在展开分组时查询，或在设置请求失败时保留静态分组占位/重试入口。

## 2. 被证伪与存疑

- **未发现新的 H 级问题**：本轮改动集中在导航、Drawer、日志固定最新与视觉动画，没有新增写接口或改变 API 鉴权契约。
- **Drawer 遮罩关闭**：点击面板内部不会触发关闭；点击 backdrop 关闭；忙碌状态通过 `onCloseRef` 忽略关闭；嵌套 dialog stack 的 inert/focus 测试通过。不是阻断项。
- **日志“固定最新”**：开启后 URL 同时写入 `pin=1&auto=1`，复用现有 3 秒增量游标；隐藏页面暂停；自动滚动仅在 pin 开启且可见时执行。真实浏览器用隔离合成日志验证滚动到底部成功，未访问生产日志。
- **依赖安全**：`web/package.json` 使用 caret 范围，但 `web/package-lock.json` 已纳入工作区、CI 使用 `npm ci`，`npm audit --package-lock-only --ignore-scripts` 为 0 vulnerabilities；不构成未锁定版本问题。
- **构建/忽略规则**：`web/dist`、`web/node_modules`、Playwright 产物均被 `.gitignore` 忽略；`web/package-lock.json` 未被忽略；`web/src/features/logs/` 可被 Git 收录（修复未回退）。
- **旧版兼容修复**：Node 执行旧版实际 MCP/定时任务脚本的回归通过；未发现上一轮修复被 UI 改动破坏。

## 3. 测试与文档状况

### 已验证（本次评审实际运行 / 最近一轮同工作区结果）

- 前端：`npm run lint`、`npm run typecheck`、`npm run build`、`npm run check:generated` 通过；Vitest **27 个文件、218 条通过**；Playwright Chromium + mobile-chrome **34 passed**（包含移动端抽屉位置与遮罩关闭、桌面顶级分组折叠、1280/1440 无横向溢出）。
- Python 静态：`.venv/bin/ruff check`、`ruff format --check agentcore plugins tests bot.py scripts`（461 files）、`pyright agentcore`（0 errors）通过；`git diff --check` 通过。
- 隔离浏览器额外验证：6 个隐藏设置簇无菜单入口（M1 复现）；折叠状态后退不同步（L1 复现）；移动端点击遮罩关闭抽屉；日志固定最新 URL 与自动滚动。
- Python 全量默认套件与 `scripts/check_review_docs.py --check-stats`：通过；`BACKLOG.md` 计数块实测一致（**6423 passed、125 skipped、1 xfailed**）

### 未验证面与门禁结论

- 未访问生产，未对真实生产数据库、真实 QQ/外部 MCP 通道执行写入或恢复演练。
- 上一轮修复阶段的 PostgreSQL 契约临时库 41 passed 属于历史证据；本轮默认套件剥离 `TEST_DATABASE_URL`，PG 契约仍依赖 CI/隔离环境补验。
- 跨标签页 Web Locks 下载时序、备份文件元数据身份、200 MiB 日志下载缓冲、扩展 `pyright agentcore plugins` 既有插件错误仍是已知限制/降级项（与上一轮报告一致）。
- 文档门禁：`review/REVIEW-WORKFLOW.md` 索引、README 文档索引、CHANGELOG 检查通过；`BACKLOG` 计数与全量 pytest 实测一致（`check_review_docs.py --check-stats` 退出 0）。

## 4. 已验证为「无问题」的关键项

- 登录/会话与旧版 `/agent-web/` 兼容路径未被本轮改动触碰；旧版页面源码保持，旧版脚本回归通过。
- 写面门禁、版本绑定、两段确认、secret 不回显、备份票据隔离等上一轮后端加固仍在，未发现回退。
- 前端生成页面为自包含单文件；`web/package-lock.json` 与 CI `npm ci` 一致可复现。
- 1280/1440/1920 桌面宽度及 390 移动端无横向溢出；侧栏 `clamp(256px, 19vw, 300px)` 未挤压主内容。
- 日志固定最新、右侧抽屉遮罩关闭、卡片/表格过渡动画均遵守现有可访问性（焦点栈、aria 状态、reduced-motion 全局规则）。

## 5. 与在库报告的衔接复核

对应 [REVIEW-web-overhaul.md](REVIEW-web-overhaul.md) 与 [FIX-web-overhaul-20261226.md](FIX-web-overhaul-20261226.md)：

| 上轮项 | 当前状态 |
|---|---|
| H1 提醒编辑清空 params | 保留省略保留/显式清空/替换语义，`tests/test_web_cron_api.py` 通过 |
| M1 logs 页面源码被 `.gitignore` 忽略 | 放行规则仍在，Git 收录 9 个日志源码文件，隔离构建一致 |
| M2 旧版 MCP 缺 expected 状态 | 旧版脚本补齐存在性/版本，Node 回归通过 |
| M3 旧版定时任务详情不回填 | 旧版详情请求与 M2/M3 Node 回归通过 |
| M4 并发编辑产生两条提醒 | 内存/PG 原子替换与冲突回归通过（PG 临时库历史 41 passed） |
| M5 改期沿用旧 once_at_ms | 时区与改期回归通过 |
| M6 BACKLOG 计数过期 | `BACKLOG.md` 已更新；本轮 `--check-stats` 待全量命令完成确认 |

## 6. 修复优先级建议

1. **P0（push 前）**：修复 M1（恢复隐藏设置簇的可达入口或明确展示全部簇）并补导航可达性回归。
2. **P0（push 前）**：修复 M2（同步 `docs/features-interaction.md`、`docs/operations.md`、`docs/plan-web-refactor.md` 的导航与验收描述）。
3. **P1（建议同批）**：修复 L1 的路由/折叠状态同步，统一 L2 设置页标题。
4. **P2（可选）**：按需处理 L3 的侧栏额外设置请求/失败降级，避免设置接口异常影响所有页面侧栏。
