# Web 控制台 UI 与导航专题修复记录（2026-12-26）

对应 [REVIEW-web-overhaul-ui-20261226.md](REVIEW-web-overhaul-ui-20261226.md)，范围 `refactor/web-overhaul` 工作区。

## 处置

- **M1 隐藏设置簇不可达**：新增 `web/src/components/ConfigLinks.tsx` 与样式文件，作为专用页的“原始配置项”入口。模型与检索页链接 `llm / embedding / search`，语音页链接 `tts`，人格页链接 `persona`，主动联系页链接 `nudge`；所有此前被导航去重的设置簇现在都有明确 UI 入口。四个页面测试补充链接与 `href` 断言。
- **M2 导航/验收文档失配**：同步 `docs/features-interaction.md`、`docs/operations.md`、`docs/plan-web-refactor.md`，说明“全部设置”不再是常驻菜单、`/settings` 为设置详情直达路由、配置区四个专用页与五个折叠配置分组，以及从专用页进入原始配置的路径。
- **L1 分组状态与前进/后退不同步**：`ConfigSettingsNav` 以当前路径和查询作为 key 重新挂载，在浏览器前进/后退或直达簇路由时按当前激活簇初始化展开分组；新增 Playwright 回归覆盖折叠后访问另一簇再后退恢复展开。为避免快速连续历史操作造成未提交竞态，回归用例等待目标簇真正激活后再后退。
- **L2 命名不一致**：`SettingsPage` 页面标题统一为“设置详情”，与 `PAGE_META` 一致；设置页测试补充标题断言。
- **L3 侧栏无条件请求设置接口**：`useSettingsQuery` 增加可选 `enabled` 参数；`ConfigSettingsNav` 仅在存在激活分组或用户展开分组时启用查询，未展开时只渲染静态分组名称，查询失败时在展开分组内显示读取失败提示。`App.test` 增加懒加载调用参数断言。

## 验证

verified：

- 前端 `npm run lint`、`npm run typecheck` 通过。
- 前端单测：**27 个文件、219 条通过**。
- Playwright Chromium + mobile-chrome：**36 passed**（包含新增分组历史导航回归及重复 5 轮稳定性验证）。
- `npm run build` 通过；生成 `web/dist/index.html` 后执行 `scripts/sync_web_page.py`，`npm run check:generated` 通过。
- Python 定向回归（Web/文档/评审脚本）：**143 passed**。
- 评审阶段全量默认 Python 套件：**6423 passed、125 skipped、1 xfailed**；本轮仅改动前端、文档与生成页面，未改 Python 业务逻辑。
- `ruff check`、`ruff format --check agentcore plugins tests bot.py scripts`、`pyright agentcore`、`git diff --check`、评审文档归档检查通过。
- 未访问生产环境或生产数据库；未合并分支。

遗留：真实生产数据/外部 MCP/备份恢复演练未在本轮重复执行；与评审报告一致的 PG 隔离库、跨标签页下载时序等既有降级项不变。
