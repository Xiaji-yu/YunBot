# 总览页改版实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不改动总览页布局的前提下，按项目知识库的 UI 动效与设计规范改版总览页内部形态（间距刻度、指标卡底托与插槽、双序列趋势图、收入构成堆叠条、轻量动效），并让经典墨绿主题换用无衬线 + 内嵌等宽字体，同时改善手机与平板适配。

**Architecture:** 纯前端改动，集中在 `web/src/features/overview/`、`web/src/styles/`、`web/src/components/CountUp.tsx` 与 `web/e2e/beta.spec.ts`。新图形全部用内联 SVG（无图表库），新组件都是无状态或只有一个 `activeIndex` 状态的小组件，由 `OverviewPage.tsx` 现有子组件组合。字体通过复制 woff2 到 `web/src/assets/fonts/` + `tokens.css` 的 `@font-face` 内嵌，不新增 npm 依赖。

**Tech Stack:** Vite 8 + React 19 + TypeScript 5.9 + CSS Modules + vitest 5（jsdom，`css: true`）+ Playwright 1.66；单文件构建（vite-plugin-singlefile），产物同步到 `plugins/qq_agent_adapter/web_page_beta_generated.py`。

**Spec:** `docs/superpowers/specs/2026-12-31-overview-redesign-design.md`

## Global Constraints

- **布局不变**：区块顺序、栅格列数结构、页面骨架不动。唯一例外：≤560px 指标卡改单列。
- 不改 API、不改数据口径、不新增后端字段；不改共享组件 `PageHeader`、`AppShell`、侧边栏。
- 工程图纸主题字体不动（`--font-sans`/`--font-mono` 仍首选屏显臻宋）。
- 间距只用 `--space-1..6` = 4/8/12/16/24/32px（`tokens.css` 的 `:root`，两主题共用）。
- 动效只用 `--motion-fast`(160ms)、`--motion-normal`(240ms) 与 `--ease`；Count Up 300ms；优先 `transform`/`opacity`；必须尊重 `prefers-reduced-motion`。
- 触控目标 ≥44px；任何视口 `document.documentElement.scrollWidth ≤ clientWidth`。
- 现有单测断言必须继续成立：`getByText("0.1234")` 唯一匹配、`getByRole("progressbar", { name: "今日 Token 限额使用" })` 且 `aria-valuenow=18`、`getByRole("table", { name: "今日按模型用量" })`、`getByLabelText("历史累计用量")` 内的 `180,000`/`120,000`/`60,000`/`20,000`/`420`、`getByRole("group", { name: "趋势范围" })` 恰好两个按钮且带 `styles.segmented`、7/15 天表格行数 8/16、`styles.statusGrid`/`metricGrid`/`componentGrid` 类名存在、空数据时「今日暂无调用」恰好两次、无限额时页面无 `progressbar`。
- 跑 Playwright 必须 mock 全部 API（dev server 代理默认指向生产 8080）；禁止连接生产 8080 与生产库（`agent-demo-db-1` / 127.0.0.1:5432）；不打印凭据。
- **不自动 commit / push**。需要存档点时由用户明确要求；每个任务的最后一步因此写作「存档点（仅用户要求时）」。

## Review Focus

规范没有逐条覆盖、但最可能伤到使用者的五类输入，测试必须钉在对应任务里：

1. **空数据 / 部分数据**（`budget` 为 null、`series` 为空、`by_model`/`by_route` 为空、`history` 为 null、无限额）→ 插槽、堆叠条、洞察都不渲染；页面无 `progressbar`；「今日暂无调用」仍恰好两次。**Task 4 / Task 6**。
2. **超长文本与大数值**（模型名、路由名、Token 数值极大）→ 320px 下无横向溢出，数值列等宽不挤坏表格。**Task 2（e2e scrollbar 用例）+ Task 8（320×640 实测）**。
3. **触屏设备**（`hover: none` / `pointer: coarse`）→ 悬停上浮不生效、提示框可点按、表格靠 `.tableWrap` 横向滚动。**Task 5 / Task 7**。
4. **减少动态效果**（`prefers-reduced-motion: reduce`）→ Count Up 直接终值、无动画、构建线跳过。**Task 3 / Task 8**。
5. **无 IO / 无 rAF 环境**（jsdom、旧浏览器）→ Count Up 永远渲染终值，不得让现有文本断言读到中间值。**Task 3**。

---

### Task 1: 间距刻度与响应式

**Files:**
- Modify: `web/src/styles/tokens.css`
- Modify: `web/src/features/overview/OverviewPage.module.css`
- Create: `web/src/styles/tokens.test.ts`
- Test: `web/src/features/overview/OverviewPage.test.tsx`

**Interfaces:**
- Consumes: 无。
- Produces: `--space-1..--space-6`（4/8/12/16/24/32px，`:root`，classic 不覆盖）；总览页所有 gap/padding 只用这六个值。

- [ ] **Step 1: 写失败测试**

`web/src/styles/tokens.test.ts`（用 `?raw` 读源码，参照 `web/src/lib/theme.test.tsx` 的写法）：

```ts
import tokensCss from "./tokens.css?raw";
import { describe, expect, it } from "vitest";

describe("间距刻度", () => {
  it("在 :root 提供六个共用间距 token 且经典墨绿不覆盖", () => {
    const root = tokensCss.match(/:root,\s*html\[data-theme="blueprint"\]\s*\{([\s\S]*?)\n\}/)?.[1];
    expect(root).toBeDefined();
    for (const [name, value] of [
      ["--space-1", "4px"], ["--space-2", "8px"], ["--space-3", "12px"],
      ["--space-4", "16px"], ["--space-5", "24px"], ["--space-6", "32px"],
    ]) {
      expect(root).toContain(`${name}: ${value}`);
    }
    const classic = tokensCss.match(/html\[data-theme="classic"\]\s*\{([\s\S]*?)\n\}/)?.[1];
    expect(classic).not.toMatch(/--space-\d/);
  });
});
```

`OverviewPage.test.tsx` 新增用例（同样用 `?raw` 读模块 CSS，避免 jsdom 对 `var()` 简写的解析差异）：

```ts
import overviewCss from "./OverviewPage.module.css?raw";

it("keeps page spacing on the shared scale and stacks metric cards below 560px", () => {
  expect(overviewCss).toMatch(/\.page\s*\{[^}]*gap:\s*var\(--space-6\)/);
  expect(overviewCss).toMatch(/\.section\s*\{[^}]*gap:\s*var\(--space-4\)/);
  expect(overviewCss).toMatch(/\.metricGrid\s*\{[^}]*gap:\s*var\(--space-5\)/);
  expect(overviewCss).toMatch(/@media \(max-width: 560px\)[\s\S]*?\.metricGrid\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
  expect(overviewCss).not.toContain("max-width: 359px");
});

it("aligns every section heading on one 32px index column", () => {
  expect(overviewCss).toMatch(/\.sectionHeading\s*\{[^}]*grid-template-columns:\s*32px minmax\(0, 1fr\) auto/);
  expect(overviewCss).toMatch(/\.sectionIndex\s*\{[^}]*width:\s*32px/);
  expect(overviewCss).toMatch(/\.sectionIndex\s*\{[^}]*height:\s*32px/);
  expect(overviewCss).not.toMatch(/\.sectionIndex\s*\{[^}]*width:\s*34px/);
});
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd web && npx vitest run src/styles/tokens.test.ts src/features/overview/OverviewPage.test.tsx`
Expected: FAIL（`--space-*` 不存在；`.page` gap 仍是 `26px`；`.sectionIndex` 仍是 30px/34px）

- [ ] **Step 3: 实现 token 与间距/断点改造**

- `tokens.css` 的 `:root, html[data-theme="blueprint"]` 块内新增六个 `--space-*`（放在 `--motion-normal` 之后）。
- `OverviewPage.module.css` 按规格 §5.1 表格替换：`.page` gap 32px（≤720px 24px、≤420px 16px）；`.section` gap 16px；`.panel, .metric` padding 24px（≤900px 16px）；`.metricGrid` gap 24px（≤1100px 16px、≤560px 12px）；`.statusGrid`/`.breakdownGrid`/`.componentGrid` gap 24px（≤720px 16px）；`.pendingSummary` gap 12px；`.historySummary > div`/`.trendSummary > div` padding 12px 16px（首项左 0、末项右 0 的既有对齐保持）。
- 规格 §5.4 共用对齐边：`.sectionHeading` 的索引列统一 32px（现状 30px，≤720px 覆盖成 36px 列 + 34px 方块），`.sectionIndex` 宽高统一 32px（含 ≤720px 覆盖），使各区块标题左边线一致。
- 按规格 §7.2 调整断点：≤560px 指标卡改单列；删除 `@media (max-width: 359px)` 块；≤420px 表格字号保持 12px（删掉压到 11px 的声明，靠 `.tableWrap` 的 `overflow-x: auto` 兜底）；`.routeDetails summary` 补 `min-height: 44px` 并垂直居中。
- 改完确认 `.page`/`.section`/各栅格里不再出现裸 px 的 gap/padding（刻度值除外）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd web && npx vitest run src/styles/tokens.test.ts src/features/overview/OverviewPage.test.tsx`
Expected: PASS

- [ ] **Step 5: 跑全量单测确认无回归**

Run: `cd web && npm run test`
Expected: 全绿（当前基线 38 文件 375 用例）

- [ ] **Step 6: 存档点（仅用户要求时）**

---

### Task 2: 经典墨绿字体 + 断言与文档同步

**Files:**
- Create: `web/src/assets/fonts/jetbrains-mono-latin-400-normal.woff2`、`web/src/assets/fonts/jetbrains-mono-latin-700-normal.woff2`、`web/src/assets/fonts/OFL-JetBrainsMono.txt`
- Modify: `web/src/styles/tokens.css`、`web/src/styles/global.css`、`web/src/lib/theme.test.tsx`、`web/e2e/beta.spec.ts`、`docs/plan-web-refactor.md`、`docs/features-interaction.md`

**Interfaces:**
- Consumes: Task 1 的 `tokens.css`（在同一个 classic 块里追加字体覆盖）。
- Produces: classic 主题的 `--font-sans`（系统无衬线栈）与 `--font-mono`（以 `"JetBrains Mono"` 开头）；e2e 助手 `readStructuralSnapshot(page)` 与 `expectThemeStructureParity(page)`（替换 `readVisibleGeometry` / `expectThemeGeometryParity`）。

- [ ] **Step 1: 取字体文件与许可**

```bash
mkdir -p /tmp/opencode/jbm && cd /tmp/opencode/jbm
npm pack @fontsource/jetbrains-mono@6.0.2
tar -xzf fontsource-jetbrains-mono-6.0.2.tgz
cp package/files/jetbrains-mono-latin-400-normal.woff2 package/files/jetbrains-mono-latin-700-normal.woff2 \
  /home/xiaji/code/yunbot/web/src/assets/fonts/
cp package/LICENSE /home/xiaji/code/yunbot/web/src/assets/fonts/OFL-JetBrainsMono.txt
```

不写入 `web/package.json` 依赖（字体是随仓资源，与 `pingxian-song.woff2` 一致）。

- [ ] **Step 2: 写失败测试（改写 `theme.test.tsx` 两条用例）**

- 用例 `keeps classic on the shared layout dimensions while allowing palette and rounded skin tokens`：禁列正则去掉 `font-`，改为 `/--(?:sidebar-width|topbar-height|bottom-nav-height|content-max|ease|motion-)/`；追加正向断言 `expect(classicBlock).not.toContain("屏显臻宋")` 与 `expect(classicBlock).toMatch(/--font-mono:\s*"JetBrains Mono"/)`。
- 用例 `embeds the project PingXian font for both shared themes with system fallbacks` 改名为 `embeds the project PingXian font for the blueprint theme with system fallbacks`；保留 `@font-face` 与 `:root` 的屏显臻宋断言；把 `expect(classicBlock).not.toMatch(/--font-(?:sans|mono)/)` 改为「classic 块的 `--font-sans`/`--font-mono` 不得包含屏显臻宋」。

- [ ] **Step 3: 运行测试确认失败**

Run: `cd web && npx vitest run src/lib/theme.test.tsx`
Expected: FAIL（classic 块尚无 `--font-mono: "JetBrains Mono"`）

- [ ] **Step 4: 实现字体**

- `tokens.css`：与屏显臻宋并列新增两个 `@font-face`（`font-family: "JetBrains Mono"`、`font-weight: 400` / `700`、`font-display: swap`、`src: url("../assets/fonts/jetbrains-mono-latin-400-normal.woff2") format("woff2")` 与 700 对应文件）。
- `tokens.css` 的 `html[data-theme="classic"]` 块新增：

```css
--font-sans: system-ui, -apple-system, "Segoe UI", "PingFang SC",
  "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
--font-mono: "JetBrains Mono", ui-monospace, "SFMono-Regular", Menlo,
  Consolas, "Liberation Mono", monospace;
```

  classic 字体栈里**不出现**屏显臻宋。
- `global.css`：新增 `:global` 无关的普通规则——在 `@media (prefers-reduced-motion: reduce)` 之前加：

```css
html[data-theme="classic"] code,
html[data-theme="classic"] pre,
html[data-theme="classic"] .mono {
  font-variant-ligatures: none;
}
```

- [ ] **Step 5: 运行测试确认通过**

Run: `cd web && npx vitest run src/lib/theme.test.tsx`
Expected: PASS

- [ ] **Step 6: 改写 e2e 跨主题断言（结构样式一致）**

在 `web/e2e/beta.spec.ts`：
- 把 `readVisibleGeometry` 换成 `readStructuralSnapshot(page)`：返回 `{ keys: string[]; styles: Array<Record<string, string>>; containerWidths: Record<string, number>; scrollWidth: number; clientWidth: number; visibleCad: number }`。`keys` 沿用现有 `${index}:${element.tagName}` 序列（跳过 `[data-cad]`、`display:none`、`visibility:hidden`、零尺寸元素）。`styles` 逐元素取 computed：`display`、`position`、`box-sizing`、`padding-top/right/bottom/left`、`border-top-width/right-width/bottom-width/left-width`、`row-gap`、`column-gap`、`flex-direction`、`align-items`、`justify-content`、`text-align`、`white-space`、`visibility`，以及 `grid-template-columns`/`grid-template-rows` 的**轨道数**（按空白切分后计数）。`containerWidths` 只取白名单选择器：`header`、`aside`、`#main-content`、`[data-testid="overview-page"]`、`[data-testid="overview-page"] > section`。
- `expectThemeGeometryParity` 改名 `expectThemeStructureParity`：保留切主题、经典主题断言可见 `[data-cad]` 为 0、`clientWidth` 一致、`keys` 序列一致；新增逐元素 `styles` 一致、`containerWidths` 一致、`scrollWidth ≤ clientWidth`（两侧都断言）；**删除** `scrollHeight` 比较与 x/y/width/height 比较。
- 第 902 行 `login verification loader keeps identical coordinates in both themes` 用例：把内联 `collect()` 换成同一套结构快照逻辑（保持它直接改 `root.dataset.theme` 的做法），用例名改为 `login verification loader keeps identical structure in both themes`。
- 第 886 行用例名改为 `initial-beta and classic themes keep identical login structure at …px`；第 977 行改为 `initial-beta and classic themes keep identical shell and config page structure`。
- 第 828 行字体用例：改名 `new console loads the bundled PingXian font for the blueprint theme without external requests`；蓝图部分全部保留；经典墨绿部分改为断言 `body` 的 `font-family` 不含「屏显臻宋」且与蓝图不同、`document.fonts` 含 `{ family: "JetBrains Mono", status: "loaded" }`、仍无外部字体请求。
- `scrollbar keeps shell edges stable at …px`（第 667 行）逻辑不动；若因换字体出现横向溢出，修 CSS 而不是放宽断言。

- [ ] **Step 7: 运行 e2e 确认通过**

Run: `cd web && npx playwright test`（`beforeEach` 已 mock 全部 API；`playwright.config.ts` 会起 4173 dev server）
Expected: 全绿，含三处结构一致性用例、字体用例、scrollbar 用例

- [ ] **Step 8: 同步文档决策**

- `docs/plan-web-refactor.md`：第 21、48、49、331 行「两套主题共用同一字体」「共用元素坐标」的表述改为「两套主题共用布局与尺寸体系（结构样式一致），经典墨绿使用系统无衬线 + 内嵌 JetBrains Mono 等宽字体，工程图纸保留屏显臻宋；文字度量与元素坐标允许随字体不同」。
- `docs/features-interaction.md` 第 341 行同源描述同步改写。

- [ ] **Step 9: 确认文档守卫未红**

Run: `cd /home/xiaji/code/yunbot && python3 -m pytest tests/test_repo_guards.py -q`
Expected: PASS（该文件只断言 `docs/features-messaging.md` 的「默认屏显臻宋」与 `.env` 键数，不涉及本次改动）

- [ ] **Step 10: 存档点（仅用户要求时）**

---

### Task 3: CountUp 组件

**Files:**
- Create: `web/src/components/CountUp.tsx`
- Test: `web/src/components/CountUp.test.tsx`

**Interfaces:**
- Consumes: 无。
- Produces: `export function CountUp({ value, format }: { value: number; format: (value: number) => string }): JSX.Element` —— 渲染单个 `<span data-count-up="true">`；首帧渲染终值；仅当 `IntersectionObserver` 与 `requestAnimationFrame` 都存在、未开启减少动态效果、且元素进入视口时，用 300ms 从 0 递增到终值（Ease Out：进度 `p = 1 - (1 - t) ** 3`，`current = Math.round(value * p)`）；`value` 变化时只替换文本，不重播。

- [ ] **Step 1: 写失败测试**

`web/src/components/CountUp.test.tsx` 四个用例（用 `vi.useFakeTimers()` + stub `IntersectionObserver` / `requestAnimationFrame` / `matchMedia`）：

```ts
it("renders the final value when IntersectionObserver is unavailable", () => {
  render(<CountUp value={18000} format={(v) => v.toLocaleString("zh-CN")} />);
  expect(screen.getByText("18,000")).toBeInTheDocument();
});

it("counts up once when the element enters the viewport", () => { /* stub IO 立即回调 isIntersecting=true，stub rAF 用 fake timers 推进 300ms；断言中途值 < 终值、300ms 后为 "18,000" */ });

it("renders the final value under reduced motion", () => { /* matchMedia 返回 matches: true */ });

it("does not replay when the value changes", () => { /* rerender 换 value，断言直接是新终值且未再进入 rAF */ });
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd web && npx vitest run src/components/CountUp.test.tsx`
Expected: FAIL（`CountUp` 不存在）

- [ ] **Step 3: 实现 `CountUp`**

要点：`useState` 保存 `display`（初值即 `value`）；根元素为 `<span data-count-up="true">{format(display)}</span>`；`useEffect` 中先判断 `typeof IntersectionObserver !== "function" || typeof requestAnimationFrame !== "function" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches` → 直接返回（保持终值）；否则 `new IntersectionObserver` 观察 `ref`，首次 `isIntersecting` 时启动 rAF 循环，300ms 后写入终值并 `observer.disconnect()`；`value` 变化时 `setDisplay(value)`（不重播）；卸载时取消 rAF 与 observer。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd web && npx vitest run src/components/CountUp.test.tsx`
Expected: PASS（4 用例）

- [ ] **Step 5: 存档点（仅用户要求时）**

---

### Task 4: 指标卡底托与插槽

**Files:**
- Create: `web/src/features/overview/MetricSlot.tsx`
- Test: `web/src/features/overview/MetricSlot.test.tsx`
- Modify: `web/src/features/overview/OverviewPage.tsx`（`UsageMetrics`、`MetricCard`）、`web/src/features/overview/OverviewPage.module.css`、`web/src/features/overview/OverviewPage.test.tsx`

**Interfaces:**
- Consumes: Task 1 的 `--space-*`；Task 3 的 `CountUp`。
- Produces:
  - `export function MetricSparkline({ values }: { values: number[] }): JSX.Element` —— 内联 SVG 折线，强调色，线宽 1.5，无填充，`aria-hidden="true"`，`viewBox` + `width: 100%`；`values.length < 2` 时只渲染空 `<svg>` 占位。
  - `export function MetricBars({ values }: { values: number[] }): JSX.Element` —— 内联 SVG 细柱，灰阶为主、最新一根强调色，`aria-hidden="true"`；空数组渲染空 `<svg>` 占位。
  - DOM 结构：`article.metricTray`（灰色底托，padding `var(--space-2)`）> `article.metric`（白卡 + 1px 边框）> `.metricHeading` / `strong.metricValue` / `.metricSlot`（固定高度 32px）/ `p` / `small`。
  - `MetricCard` 新增可选 `slot?: ReactNode` 与 `countUp?: { value: number; format: (value: number) => string }`；`value` 为字符串时原样渲染（成本卡、LIMIT 的「不限」）。

- [ ] **Step 1: 写失败测试**

`MetricSlot.test.tsx`：
- 折线：给定 7 个递增值，渲染的 `<polyline>`/`<path>` 存在、`aria-hidden="true"`、容器无横向溢出（`viewBox` 存在）。
- 柱形：7 根柱，最后一根带强调色 class（或 `stroke`/`fill` 用 `var(--accent)`），其余用灰阶 token。
- `values` 为空或长度 1 时不抛错、仍渲染占位 `<svg>`。

`OverviewPage.test.tsx` 新增用例：
- `it("wraps each metric card in a tray with a fixed slot")`：四张卡都在 `.${styles.metricTray}` 内，各有一个 `.${styles.metricSlot}`；成本卡插槽为空占位但存在。
- `it("keeps the limit progress bar semantics inside the slot")`：`getByRole("progressbar", { name: "今日 Token 限额使用" })` 仍在 `.${styles.metricSlot}` 内，`aria-valuenow=18`。
- `it("wraps integer metrics in CountUp and keeps final text in tests")`：`screen.getByLabelText("历史累计用量").querySelectorAll('[data-count-up="true"]')` 长度为 5；`within(historyList).getByText("180,000")` 仍命中；`screen.getByText("0.1234").closest('[data-count-up="true"]')` 为 `null`（成本不做递增）。
- 无限额（`daily_tokens: 0`）时页面无 `progressbar`（现有用例已覆盖，确认仍通过）。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd web && npx vitest run src/features/overview/MetricSlot.test.tsx src/features/overview/OverviewPage.test.tsx`
Expected: FAIL（`MetricSlot` 不存在；无 `metricTray`）

- [ ] **Step 3: 实现插槽与底托**

- `MetricSlot.tsx` 按上面的接口实现两个纯组件，SVG 用 `viewBox="0 0 W 32"`（W 取 `values.length * 8` 之类固定步长）+ `preserveAspectRatio="none"` 之外的自适应写法，保证不撑出横向滚动条。
- `OverviewPage.tsx`：`MetricCard` 改为 `article.metricTray > article.metric`；插槽内容按卡分配——今日 Token 卡 `MetricSparkline`（`budget.series.slice(-7).map(p => p.total)`）、今日请求卡 `MetricBars`（`series.slice(-7).map(p => p.chat_requests + p.embedding_requests)`）、成本卡空占位、限额卡保留现有 `.progress` 条形并移入插槽；主数值在传入 `countUp` 时渲染 `<CountUp value={countUp.value} format={countUp.format} />`，否则原样渲染 `value` 字符串（成本卡 4 位小数与 LIMIT 的「不限」不做递增）。
- 同一文件里把其余整数指标接入 `CountUp`（规格 §7.1 范围）：`HistorySummary` 的 5 个 `dd`、`RuntimeStatus` 的 Bot 连接数 `strong`、`PendingContent` 的 3 个 `strong`（仅当值为数字时；`budget_blocked` 缺失时的「—」保持字符串）。趋势摘要 3 项在 Task 5 接入。
- `OverviewPage.module.css`：新增 `.metricTray`（`background: var(--paper-sunken)`、`padding: var(--space-2)`、`border-radius: calc(var(--metric-inner-radius) + var(--tray-pad))`）、`.metricSlot`（`height: 32px`、`margin-top: var(--space-2)`）、局部变量 `--tray-pad: var(--space-2)`、`--card-pad: calc(var(--panel-pad) - var(--tray-pad))`、`--metric-inner-radius`（蓝图 `var(--radius-sm)`，classic `var(--radius-md)`）；`.metric` 内边距改用 `--card-pad`；圆角只用变量，**不改任何尺寸**。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd web && npx vitest run src/features/overview/MetricSlot.test.tsx src/features/overview/OverviewPage.test.tsx`
Expected: PASS

- [ ] **Step 5: 跑全量单测**

Run: `cd web && npm run test`
Expected: 全绿

- [ ] **Step 6: 存档点（仅用户要求时）**

---

### Task 5: 趋势图双序列折线

**Files:**
- Create: `web/src/features/overview/TrendChart.tsx`
- Test: `web/src/features/overview/TrendChart.test.tsx`
- Modify: `web/src/features/overview/OverviewPage.tsx`（`TrendPanel`）、`web/src/features/overview/OverviewPage.module.css`、`web/src/features/overview/OverviewPage.test.tsx`

**Interfaces:**
- Consumes: `UsagePoint`（`web/src/lib/api/types.ts`：`date`、`prompt`、`completion`、`total`、`chat_requests`、`embedding_requests`）。
- Produces: `export function TrendChart({ points }: { points: UsagePoint[] }): JSX.Element` —— 整块 `aria-hidden="true"`；两条折线（prompt 用 `var(--ink)`、completion 用 `var(--accent)`，`vector-effect: non-scaling-stroke`）；4 条水平虚线网格（`var(--line-soft)` + `stroke-dasharray`）；内部 `activeIndex` 状态控制提示框，提示框文本为「日期 · Prompt N · Completion N · 合计 N」，默认不渲染。

- [ ] **Step 1: 写失败测试**

`TrendChart.test.tsx`：
- 两条折线存在，`stroke` 分别为 `var(--ink)` 与 `var(--accent)`。
- 网格恰好 4 条水平线且带 `stroke-dasharray`。
- 默认无提示框；`fireEvent.mouseEnter`（或 `pointerEnter`）某日列后出现含日期、Prompt、Completion、合计的提示框；移开后消失。
- `points` 为空数组时不抛错。

`OverviewPage.test.tsx` 新增用例：
- `it("renders a legend beside the range control and keeps the daily table")`：图例两项（Prompt / Completion）与 `getByRole("group", { name: "趋势范围" })` 同在 `.${styles.chartHead}` 内；`getByRole("table", { name: "近 7 天每日 Token 与请求数" })` 仍存在且行数 8。
- 切到 15 天后折线点数与表格行数同步变化（现有切换用例仍通过）。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd web && npx vitest run src/features/overview/TrendChart.test.tsx src/features/overview/OverviewPage.test.tsx`
Expected: FAIL

- [ ] **Step 3: 实现折线图与图例**

- `TrendChart.tsx`：按 `points` 计算最大值（`Math.max(1, ...prompt, ...completion)`），生成两条 `polyline`/`path`；x 按索引均分；每个点上方叠一个透明命中列（`<rect>` 或 `<div>`）绑定 `onMouseEnter`/`onPointerDown` 设置 `activeIndex`；提示框用绝对定位在 `.chartWrap` 内。
- `OverviewPage.tsx` 的 `TrendPanel`：把现有 `.chart`/`.chartBars`/`.barFill` 换成 `<TrendChart points={points} />`；在 `panelHeader` 里把图例（两项，`ul.chartLegend`）与现有 `.segmented` 放进同一个 `.chartHead` 容器，`align-items: center`；三项摘要、每日明细表、7/15 天切换保持不动；摘要 `dd` 用 `CountUp`。
- `OverviewPage.module.css`：删除 `.chart`/`.chartBars`/`.chartBar`/`.barFill` 及其蓝图/classic 覆盖（含 `.chartBar:hover .barFill`）；新增 `.chartWrap`（`position: relative`）、`.chartHead`、`.chartLegend`、`.chartTooltip`、`.chartGrid`；图表高度桌面 180px、≤420px 132px。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd web && npx vitest run src/features/overview/TrendChart.test.tsx src/features/overview/OverviewPage.test.tsx`
Expected: PASS

- [ ] **Step 5: 跑全量单测**

Run: `cd web && npm run test`
Expected: 全绿

- [ ] **Step 6: 存档点（仅用户要求时）**

---

### Task 6: 收入构成堆叠条与洞察

**Files:**
- Create: `web/src/features/overview/ShareBar.tsx`
- Test: `web/src/features/overview/ShareBar.test.tsx`
- Modify: `web/src/features/overview/OverviewPage.tsx`（`TodayBreakdown`）、`web/src/features/overview/OverviewPage.module.css`、`web/src/features/overview/OverviewPage.test.tsx`

**Interfaces:**
- Consumes: `UsageBucket`（`prompt`/`completion`/`requests`）与现有 `bucketTotal`。
- Produces:
  - `export interface ShareBarItem { label: string; value: number }`
  - `export function ShareBar({ items, ariaLabel }: { items: ShareBarItem[]; ariaLabel: string }): JSX.Element | null` —— 水平堆叠条，高 8px；最大项 `var(--accent)`，其余依次 `var(--ink-soft)`、`var(--line)`、`var(--line-soft)`（超出部分循环最后一档）；每段带 `title`（如「primary-engine 66.7%」）；`items` 为空或全 0 时返回 `null`。
  - 洞察文案：`「${name} 占今日 Token 的 ${percent}%」`（一位小数），无数据时不渲染。

- [ ] **Step 1: 写失败测试**

`ShareBar.test.tsx`：
- 三项输入 → 渲染三段，宽度百分比之和约等于 100，最宽一段用 `var(--accent)`。
- `title` 含标签与百分比（一位小数）。
- 空数组与全 0 → 不渲染任何内容（`container.firstChild` 为 null）。

`OverviewPage.test.tsx` 新增用例：
- `it("shows a share bar and one insight per breakdown panel")`：两个面板各有 `.${styles.shareBar}` 与 `.${styles.insight}`；洞察文本形如「primary-engine 占今日 Token 的 100.0%」，且不与现有断言文本重复。
- 现有空态用例仍通过：`getAllByText("今日暂无调用")` 恰好两次，且此时无 `.${styles.shareBar}`、无 `.${styles.insight}`。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd web && npx vitest run src/features/overview/ShareBar.test.tsx src/features/overview/OverviewPage.test.tsx`
Expected: FAIL

- [ ] **Step 3: 实现堆叠条与洞察**

- `ShareBar.tsx` 按接口实现（纯函数计算百分比，样式用 CSS Module class + inline `width`/`flex-basis`）。
- `OverviewPage.tsx` 的 `TodayBreakdown`：在每个面板的 `.tableWrap` 之前插入 `<ShareBar items={...} ariaLabel="今日按模型 Token 占比" />`（路由面板同理），在面板末尾追加 `<p className={styles.insight}>`（仅在有数据时渲染）；表格、数字右对齐、空态文案保持不变。
- `OverviewPage.module.css`：新增 `.shareBar`（`height: 8px`、`display: flex`、`margin-top: var(--space-3)`、`overflow: hidden`、`border-radius: var(--radius-sm)`）、`.shareBar > span` 变体 class、`.insight`（`margin-top: var(--space-3)`、`color: var(--muted)`、`font-size: 12px`）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd web && npx vitest run src/features/overview/ShareBar.test.tsx src/features/overview/OverviewPage.test.tsx`
Expected: PASS

- [ ] **Step 5: 跑全量单测**

Run: `cd web && npm run test`
Expected: 全绿

- [ ] **Step 6: 存档点（仅用户要求时）**

---

### Task 7: 灰阶强调、悬停上浮与统一缓动

**Files:**
- Modify: `web/src/features/overview/OverviewPage.module.css`
- Test: `web/src/features/overview/OverviewPage.test.tsx`（`?raw` 断言）

**Interfaces:**
- Consumes: Task 1 的 `--space-*`、Task 4 的 `.metricTray`/`.metric`、Task 5 的图表 class。
- Produces: 悬停上浮只在 `@media (hover: hover) and (pointer: fine)` 内生效；全页过渡时长只用 `--motion-fast`/`--motion-normal` + `--ease`。

- [ ] **Step 1: 写失败测试**

`OverviewPage.test.tsx` 新增用例（`?raw` 断言，确定性）：

```ts
it("keeps hover lift behind a fine pointer query and unifies motion tokens", () => {
  expect(overviewCss).toMatch(/@media \(hover: hover\) and \(pointer: fine\)/);
  expect(overviewCss).not.toMatch(/(?:transition|animation)[^;]*\b0\.(?:18|22|28|32)s/);
  expect(overviewCss).toMatch(/\.activeModel\s*\{[^}]*color:\s*var\(--ink\)/);
});
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd web && npx vitest run src/features/overview/OverviewPage.test.tsx`
Expected: FAIL（`.activeModel` 仍是 `--accent`；仍有 0.18s/0.22s/0.28s/0.32s；无 hover 媒体查询）

- [ ] **Step 3: 实现**

- `.activeModel`：`color: var(--accent)` → `color: var(--ink)`，加 `font-weight: 700`。
- 悬停上浮：把 classic 的 `.panel:hover, .metric:hover` 与新增的蓝图规则都放进 `@media (hover: hover) and (pointer: fine)`；经典 `-2px` + 阴影加深，蓝图 `-1px` + 边框加深；只移动内卡 `.metric`（`.metricTray` 不动），`.panel` 同样处理；时长 `--motion-fast`。
- 统一缓动：把 `0.18s`/`0.22s`/`0.28s`/`0.32s` 全部替换为 `var(--motion-fast)` 或 `var(--motion-normal)`（折线、柱形、进度条出现用 `--motion-normal`），缓动统一 `var(--ease)`。
- 不新增任何绿色涨幅标记（总览页无涨幅数据）；状态徽标颜色不动。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd web && npx vitest run src/features/overview/OverviewPage.test.tsx`
Expected: PASS

- [ ] **Step 5: 跑全量单测 + lint + typecheck**

Run: `cd web && npm run test && npm run typecheck && npm run lint`
Expected: 全绿

- [ ] **Step 6: 存档点（仅用户要求时）**

---

### Task 8: 收尾验证与产物同步

**Files:**
- Modify: `plugins/qq_agent_adapter/web_page_beta_generated.py`（由 `scripts/sync_web_page.py` 生成，不手写）

**Interfaces:**
- Consumes: Task 1–7 的全部改动。
- Produces: 通过门禁的构建产物与同步后的生成文件。

- [ ] **Step 1: 全量门禁**

Run: `cd web && npm run test && npm run typecheck && npm run lint && npm run build`
Expected: 全部通过

- [ ] **Step 2: 同步生成文件并校验**

Run: `cd /home/xiaji/code/yunbot && python3 scripts/sync_web_page.py && cd web && npm run check:generated`
Expected: 「beta 页面生成文件是最新的。」；`web/src/assets/fonts/OFL-JetBrainsMono.txt` 存在；构建产物无外部字体请求（Task 2 的 e2e 字体用例已断言）。

- [ ] **Step 3: 全量 e2e**

Run: `cd web && npx playwright test`
Expected: 全绿（含 Task 2 改写的三处结构一致性用例、字体用例、scrollbar 用例）

- [ ] **Step 4: 多视口两主题实测**

用 Playwright 临时脚本（跑完删除，或用 `npx playwright test --grep` 加一次性用例）在 1280×900、1024×768、820×1180、390×844、320×640 下分别切 blueprint / classic，逐个断言：`scrollWidth ≤ clientWidth`、`.metricGrid` 列数符合断点（≤560px 单列）、`.trendTable` 可见且可横向滚动、`.segmented button` 与 `.routeDetails summary` 高度 ≥44px、无 `pageerror`。截图存 `/tmp/opencode/`。

- [ ] **Step 5: reduced-motion 与构建线回归**

- `page.emulateMedia({ reducedMotion: "reduce" })` 下：无运行中的动画（`document.getAnimations()` 长度为 0 或全部 `finished`）、Count Up 直接终值。
- 登录后构建线动效（`web/src/lib/siteReveal.ts`）在桌面（1280×900）与紧凑（390×844）两种模式仍正常：overlay 出现后移除、无 `pageerror`。**必须实测确认 `article.metricTray` 没有改变被采样区块数量**；若改变了，调整 `siteReveal.ts` 的采样选择器而不是放宽动效。

- [ ] **Step 6: 交付说明**

摊开 diff、验证输出与剩余风险（规格 §10 的已知限制），**不 commit / 不 push**；人工验收可用 18080 测试实例（`http://192.168.1.111:18080/agent-beta/`），不得连接生产 8080 或生产库。
