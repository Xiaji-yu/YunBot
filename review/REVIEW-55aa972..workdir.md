# YunBot 近期 Commit 评审报告

**评审范围**：55aa972..workdir（HEAD 仍为 `55aa972`，本次改动全部未提交：10 个已跟踪修改 + 13 个未跟踪新文件）
**评审日期**：2026-12-31
**评审方式**：5 条只读审查线（主代理自查；按用户确认的偏好不派评审子代理）+ 主代理逐条实证（实跑 web 全量测试 / typecheck / lint / build / e2e / 仓库守卫、生产构建复现、证伪）
**工作区状态**：未提交、未 push；`git status` 仅含本任务相关文件；评审阶段未修改任何受版本控制文件，只新增本报告并更新 `REVIEW-WORKFLOW.md` §9 索引

## 0. 结论摘要

| 项 | 结论 |
|---|---|
| 最高风险 | 无 H；M×1（e2e 关键容器宽度白名单窄于已批准设计文档 §75） |
| 主题结论 | 组件正确性与无障碍：无 H/M；CSS 与响应式：无 H/M；主题一致性与 e2e 门禁：M1 + 有意弱化（L2）；字体与资源：无 H/M；文档与生成产物：M1 关联，无漂移 |
| 测试 | web vitest 43 文件 / 411 用例通过；typecheck / lint / build exit 0；e2e 44 passed；`tests/test_repo_guards.py` 39 passed；ruff（生成文件）通过；`check:generated` 通过 |
| 声称核对 | 设计文档与实施计划中「已实施」项逐条核对一致；设计文档 §75 白名单与实现不符（M1）；「布局不变」成立（仅 ≤560px 指标卡改单列，设计文档已声明为例外） |

## 1. 已实证的问题

### M1 e2e 关键容器宽度白名单窄于已批准设计文档

- **位置**：`web/e2e/beta.spec.ts:70-76`（`CONTAINER_SELECTORS`）对比 `docs/superpowers/specs/2026-12-31-overview-redesign-design.md:75`
- **证据**（关键引用）：

  ```ts
  // web/e2e/beta.spec.ts:70
  const CONTAINER_SELECTORS = [
    "header",
    "aside",
    "#main-content",
    '[data-testid="overview-page"]',
    '[data-testid="overview-page"] > section',
  ];
  ```

  设计文档 §75 要求比较 `.shell`、侧栏 `aside`、顶栏 `header`、`#main-content`、总览 `.page`、各栅格容器（`statusGrid`/`metricGrid`/`breakdownGrid`/`componentGrid`/`historySummary`/`pendingSummary`/`trendSummary`）的宽度。
- **影响**：跨主题「布局不漂移」门禁弱于已批准规格。栅格容器若在经典墨绿下被改成不同像素宽度（例如主题覆盖 `grid-template-columns` 的取值）不会被拦住——轨道「数量」仍被比较，但宽度不再比较。
- **建议（二选一，需用户定）**：
  - **A（推荐，文档侧）**：把设计文档 §75 改成实际白名单，并写明原因——栅格容器是 CSS Modules 哈希类名，选择器不稳定，故改用 `> section` 与 `data-testid` 稳定钩子；
  - **B（测试侧）**：给栅格容器加稳定 `data-*` 钩子后纳入宽度比较。
- **证据分级**：【已复现】（两侧源码逐项对照）。

### L 级（压缩列出）

- **L1** `web/src/lib/theme.test.tsx:82-84`：classic 禁列未覆盖 `--space-*`，将来在经典墨绿覆盖间距刻度不会被测试拦住；建议把 `space-` 加进正则。
- **L2** `web/e2e/beta.spec.ts`：按用户批准把「两主题坐标/尺寸一致」改为「结构样式一致」，因此不再比较 x/y/width/height 与跨主题 `scrollWidth`/`scrollHeight` 相等（改为两侧 `scrollWidth ≤ clientWidth` + `clientWidth` 相等 + 5 个容器宽度）。属有意弱化，文档已同步（`docs/plan-web-refactor.md`、`docs/features-interaction.md`）。
- **L3** `web/src/components/CountUp.tsx`：递增只在进入视口时播一次；登录后首次进入主页时页面处于构建线空白阶段，递增可能在空白里播完（用户看不到）。不返工，交付说明告知。
- **L4** 右下角 `QuickSearch` 固定浮层在 390/320 视口压住页面底部内容（既有，未改）。
- **L5** 共享组件 `ThemeToggle` 桌面按钮 28px，未达 44px 触控目标（既有，未改；本轮明确不改共享组件）。
- **L6** 既有重 e2e 用例 `initial-beta and classic themes keep identical shell and config page structure` 在机器高负载下 30s 超时（单独跑 19.7–21.4s 通过；`--workers=1` 全量 44 passed）。建议另开任务放宽超时或拆分用例。
- **L7** `web/src/features/overview/OverviewPage.tsx:562-563`：`article.metricTray > article.metric` 嵌套 `<article>` 无语义命名（landmark 噪声）。
- **L8** `web/src/features/overview/MetricSlot.tsx:7-8` 与 `:68-76`：注释称上下留白避免柱底被裁，但细柱 `y + height` 正好等于 viewBox 底边（无底部留白）；因无描边不产生裁切，仅注释与实现不一致。
- **L9** `web/src/features/overview/OverviewPage.tsx:432-440` 与 `web/src/features/overview/ShareBar.tsx:33-37`：非有限值/非正数归一化与求和逻辑重复两处；当前口径一致（洞察与最宽段 `title` 百分比相同），后续改动需同步两处。

**收敛说明**：L2–L5 为「有意保留 / 既有」，L1/L8/L9 为可低成本修的小项，L6/L7 建议另开任务；本轮为首轮记录，无「连续两轮遗留」项。

## 2. 被证伪的发现

- **「构建线在登录后会播不止一轮」→ 证伪为 dev-only**：用生产构建实测（`web/dist` 单文件 + 本地静态服务 + 全 mock API），覆盖层只创建 1 次、整页空白只置 1 次、`pageerror` 0。dev 下的重复来自 `web/src/main.tsx` 的 `<StrictMode>` 双跑 layout effect；`web/src/lib/siteReveal.ts` 的 `MutationObserver` 回调先 `disconnect()` 再 `playNow()`、兜底定时器首行 `if (!observer) return;`、`disposed` 守卫均在。无需改代码。
- **「CountUp 会在 jsdom 里因中间值打破既有文本断言」→ 证伪**：首帧渲染终值，无 IO/rAF 或 reduced-motion 时不递增；全量 411 用例通过。
- **「`article.metricTray` 会改变构建线采样区块数」→ 证伪**：实测 30 区块 / 4 底托 / 0 内卡，对照实验 28 vs 28；未改 `siteReveal.ts`。
- **「经典墨绿换字体后 e2e 主题一致性会失效」→ 已决策项**：按用户批准改为结构一致性并同步文档，不记为缺陷（见 L2）。

## 3. 测试与文档状况

- **实跑（主代理，2026-12-31）**：
  - `cd web && npm run test` → 43 文件 / 411 用例通过（86.6s）。
  - `npm run typecheck` / `npm run lint` → exit 0。
  - `npm run build` → dist 1,949.44 kB（gzip 1,058.82 kB）；随后 `npm run check:generated` → 「beta 页面生成文件是最新的。」（重新构建后仍同步，无漂移）。
  - `VITE_API_PROXY_TARGET=http://127.0.0.1:9 npx playwright test --workers=1` → 44 passed（3.1m）；未连接生产 8080。
  - `.venv/bin/python -m pytest tests/test_repo_guards.py -q` → 39 passed；`.venv/bin/python -m ruff check plugins/qq_agent_adapter/web_page_beta_generated.py` → All checks passed。
  - 生产构建构建线复现：临时 Playwright 用例 + `MutationObserver`（已删除）→ overlay 1 次、blank 1 次、`pageerror` 0。
- **CI 盲区**：e2e 默认 workers 在高负载下可能触发 L6 超时；本轮用 `--workers=1` 全绿。
- **文档一致性**：`docs/plan-web-refactor.md`（4 处）与 `docs/features-interaction.md`（1 处）已同步「两主题结构一致 + 经典墨绿换字体」；设计文档 §75 与实现不符即 M1；实施计划 `docs/superpowers/plans/2026-12-31-overview-redesign.md` 保持未跟踪（按裁决 R10）。
- **未验证面（unknown）**：真实触屏设备的提示框与 hover 行为（仅 Chromium `hasTouch` 仿真）、跨机器/跨系统中文字体回退观感、18080 测试实例人工目视验收、真实后端数据形态（极值、超长模型名、空 `by_model`）只由 fixture 与单测覆盖。
- **门禁结论（§8.3）**：本轮无 H；M1 可本地复现、可本地修（文档或测试），不涉及无法复现环境，**不阻断**，但需处置（推荐方案 A）；未验证面均为观测/体验项，降级为记录项。

## 4 已验证为「无问题」的关键项

- **安全面**：本轮无后端、权限、注入、路径穿越、SSRF、备份面改动；仅前端源码、e2e、文档与生成的单文件页面。
- **依赖与资源**：未新增/升级任何 npm 依赖（`web/package.json`、`package-lock.json` 无 diff）；字体为内嵌 woff2（`web/src/assets/fonts/jetbrains-mono-latin-{400,700}-normal.woff2`）+ `OFL-JetBrainsMono.txt`（SIL OFL 1.1）；dist 内 3 条 `@font-face` 全为 `data:font/woff2;base64`，无外部字体请求；字体文件未被 gitignore。
- **生成产物**：重新构建后 `check:generated` 通过。
- **布局与响应式**：五视口（1280×900 / 1024×768 / 820×1180 / 390×844 / 320×640）× 两主题无横向溢出；`.metricGrid` 列数符合断点；表格在 `.tableWrap` 内可横向滚动；趋势范围按钮与 `.routeDetails summary` ≥44px；间距全部走 `--space-1..6`（无裸 px `gap`）；过渡时长全部走 `--motion-fast` / `--motion-normal` + `--ease`（无 0.18/0.22/0.28/0.32s）。
- **无障碍**：`TrendChart` 整块 `aria-hidden`，明细仍由每日表承担；限额进度条保留 `role=progressbar` + `aria-label` + `aria-valuenow`；`ShareBar` 用 `role="img"` + `aria-label`；空/零数据不渲染洞察，「今日暂无调用」仍每面板一次。
- **动效**：reduced-motion 下 `document.getAnimations()` 为空、Count Up 直接终值、构建线跳过；悬停上浮只在 `@media (hover: hover) and (pointer: fine)`，触屏位移 0；经典墨绿被采样面板在构建线期间外观无跳变（外观规则与 `transition` 规则拆分）。
- **数据正确性**：洞察百分比分母与堆叠条最宽段一致；限额百分比钳制 0–100；`Math.max(1, ...)` 防除零；`value` 变化不重播递增；`TrendChart` 数据变短时丢弃越界选中项。

## 5 与在库报告的衔接复核

- 本轮起点 `55aa972` 是设计文档提交，其前序报告（如 `REVIEW-pr180-c6ef6103.md`）针对后端/调度改动，与本次前端改动无交集；本轮**未复核**它们的 H/M 修复状态（范围外，未读其正文）。
- 本轮新增的 `web/src/features/overview/{MetricSlot,TrendChart,ShareBar}.tsx`、`web/src/components/CountUp.tsx` 等均为新文件，无历史遗留项。

## 6 修复优先级建议

1. **M1**：先定 A/B（推荐 A：改设计文档 §75 说明实际白名单与原因），再落地。
2. **L1 / L8 / L9**：可合并成一个小任务（`--space-*` 进 classic 禁列、注释与实现对齐、抽公共归一化）。
3. **L6 / L7**：建议另开任务（重 e2e 用例超时或拆分、嵌套 `article` 语义）。
4. **L2–L5**：保持「有意保留 / 既有」，在交付说明中告知用户。
