# 总览页改版设计（UI 动效与设计规范落地）

日期：2026-12-31
范围：`web/src/features/overview/`（总览页 `/overview`）+ 经典墨绿主题字体 + 相关 e2e 断言与文档
状态：已批准（2026-12-31，用户批准并要求限额卡保留条形进度条）；未写任何产品代码

## 1. 意图

把项目知识库里的两份规范落到总览页：

- 《UI 设计规范：四条规则、四个组件、页面拼接与检查》
- 《UI 动效指南》（Count Up / Hover Lift / Easing 及其三条原则）

要求：**布局不变**（区块顺序、栅格结构、页面骨架不动），同时**优化移动端与不同分辨率的适配**。

## 2. 目标 / 非目标

### 目标

1. 四条规则在总览页可核对：统一间距刻度、文字无衬线 + 数字等宽（经典墨绿主题）、灰阶为主一色强调、共用对齐边。
2. 组件 2/3/4 的内部形态落地：指标卡（底托 + 白卡 + 底部辅助信息 + 插槽变体）、趋势图（双序列折线）、收入构成（堆叠条 + 明细 + 一条洞察）。
3. 动效 A 档：数字递增、面板悬停上浮、统一 Ease Out 缓动；严守「100–200ms 微交互 / 200–300ms 稍大动效」「优先 transform/opacity」「尊重减少动态效果」。
4. 手机（320–430px）、平板（768–1180px）、桌面（≥1100px）都无横向溢出、无挤压、触控目标 ≥44px。
5. 两套主题仍共用同一套布局与尺寸体系（圆角/阴影/颜色可不同）。

### 非目标（本次明确不做）

- 不改区块顺序、不改栅格列数结构（移动端指标卡改单列除外，见 §7）、不改页面骨架。
- 不改 API、不改数据口径、不新增后端字段。
- 不改共享组件 `PageHeader`、`AppShell`、侧边栏（侧边栏「20px 图标 + 12px 间隔」、顶栏「控件统一 40px 高」、页面拼接「图表 2/3 + 构成 1/3」都不适用本次，另开任务）。
- 不动工程图纸主题的字体（保留屏显臻宋）。
- 不做 B/C 档动效（滚动显现、弹性分段、聚光灯、流光、打字机、3D 倾斜等）。
- 不新增图表库；不内嵌中文无衬线字体（新增字体仅限 §5.2 的一个 OFL 等宽字体）。

## 3. 约束

- `AGENTS.md`：先读代码与测试再动手；AC 先行；最小改动；结论标注 verified/high/low；不自动 commit/push；生产库与生产 Web（8080）绝对隔离。
- 现有单测断言必须继续成立（`OverviewPage.test.tsx`）：`getByText("0.1234")` 唯一匹配、`getByRole("progressbar", { name: "今日 Token 限额使用" })` 且 `aria-valuenow=18`、`getByRole("table", { name: "今日按模型用量" })`、历史累计 `aria-label="历史累计用量"` 内的 `180,000` 等、`getByRole("group", { name: "趋势范围" })` 恰好两个按钮且带 `styles.segmented`、7/15 天表格行数 8/16、`styles.statusGrid/metricGrid/componentGrid` 类名存在、空数据时「今日暂无调用」恰好出现两次、无限额时页面无 `progressbar`。
- **另有三处既有断言与「经典墨绿换字体」直接冲突，必须一并改写**（评审发现，已核实）：
  - `web/src/lib/theme.test.tsx:73-85`：断言 classic 块不得出现 `--sidebar-width|--topbar-height|--bottom-nav-height|--content-max|--font-|--ease|--motion-`。
  - `web/src/lib/theme.test.tsx:87-99`：断言 classic 块不得出现 `--font-sans|--font-mono`（用例名「embeds the project PingXian font for both shared themes」）。
  - `web/e2e/beta.spec.ts:828-880`：断言切到经典墨绿后 `body` 的 `font-family` 与工程图纸**完全相同**。
  - 改写口径见 §8.3。
- 登录后构建线动效（`web/src/lib/siteReveal.ts`）会采样总览页区块，DOM 结构变化后必须回归桌面与紧凑（≤900px）两种模式。
- 跑 Playwright 必须 mock 全部 API（dev server 代理默认指向生产 8080）。
- 经典墨绿主题整体换字体会改变所有页面的文字度量（登录页、设置页、改密页同样受影响）——这是用户已确认接受的代价，见 §6.2 与 §8。

## 4. 方案对比与选择

### 4.1 字体与「两主题坐标一致」冲突的处理（用户已选）

现状：4 处 e2e 断言逐元素比较两套主题的 `getBoundingClientRect`（登录页多视口、登录验证 loader、1280×900 的 `/overview` 与设置页/改密页、390×844 总览 + 抽屉），`docs/plan-web-refactor.md` 与 `docs/features-interaction.md` 把「两套主题共用同一字体与元素坐标」记为既有决策。

| 方案 | 做法 | 代价 |
|---|---|---|
| A（**已选**） | 经典墨绿换无衬线 + 数字等宽；同步把跨主题几何断言改为「结构样式一致」，并更新两处文档决策 | 失去「逐元素坐标一致」这道防线，需要用更强的结构断言补回（§8） |
| B | 不换字体，只统一 `tabular-nums` | 规则二的「文字无衬线」无法落地 |
| C | 只换总览页字体 | 同一主题内字体不一致，视觉更乱；仍需放宽 `/overview` 断言 |

### 4.2 跨主题断言的替代方案（我的判断）

| 方案 | 做法 | 评价 |
|---|---|---|
| S1（**选**） | 结构样式快照：元素序列（数量/顺序/标签）一致 + 逐元素比较与文字无关的盒模型属性 + 栅格轨道数一致 + 关键容器宽度一致 + 无横向溢出 + 经典主题可见 `[data-cad]` 为 0 | 仍能守住「两主题共用布局与尺寸体系」，只放弃必然随字体变化的文字度量 |
| S2 | 只比元素序列与溢出 | 太弱：经典主题偷偷改 padding/边框/列数也发现不了 |
| S3 | 删除跨主题校验 | 等于放弃既有的双主题一致性保障 |

S1 的具体比较项：

- 保留：元素 key 序列、`clientWidth`、经典主题可见 `[data-cad]` 为 0。
- 逐元素比较（computed）：`display`、`position`、`box-sizing`、`padding-*`、`border-*-width`、`gap`/`row-gap`/`column-gap`、`grid-template-columns`/`grid-template-rows` 的**轨道数**、`flex-direction`、`align-items`、`justify-content`、`text-align`、`white-space`、`visibility`。
- 逐元素**不**比较：`x`/`y`/`width`/`height`（文字驱动）、任何字体相关属性、颜色、圆角、阴影，以及 `overflow-x`/`overflow-y`。
  - `overflow` 不比较的理由（评审发现、已核实）：`web/src/features/auth/ChangePasswordPage.module.css` 的基础 `.card` 未声明 `overflow`（computed `visible`），而 `:global(html[data-theme="classic"]) .card` 设了 `overflow: hidden`——现状就存在跨主题差异，且该差异属于「皮肤裁剪圆角内容」，与尺寸/布局无关。把它留在比较项里会让断言在未改任何产品代码时就红；修 `ChangePasswordPage` 又超出本次范围。
  - 评审扫描了全部 116 处 `html[data-theme="classic"]` 作用域规则，除 `overflow` 外未发现上述比较项的跨主题差异（评审结论，我未逐条复核）。
- 关键容器宽度一致（白名单，不受文字影响）：`.shell`、侧栏 `aside`、顶栏 `header`、`#main-content`、总览 `.page`、各栅格容器（`statusGrid`/`metricGrid`/`breakdownGrid`/`componentGrid`/`historySummary`/`pendingSummary`/`trendSummary`）。
- 视口级：`scrollWidth ≤ clientWidth`（无横向溢出）；`scrollHeight` 允许不同。

### 4.3 指标卡插槽图形的实现方式（我的判断）

| 方案 | 评价 |
|---|---|
| 内联 SVG 迷你图（**选**） | 无依赖、单文件构建友好、可主题化（CSS 变量）、可精确控制线宽与 reduced-motion |
| 引入图表库 | 单文件产物体积暴涨、与既有构建约束冲突 |
| 纯 CSS 伪元素 | 折线无法表达 |

### 4.4 数字递增的触发时机（我的判断）

| 方案 | 评价 |
|---|---|
| 首次进入视口播放一次（**选**） | 符合「数据看板核心指标」的观感；自动刷新不会反复跳动 |
| 每次数据变化都重播 | 总览会自动刷新，容易显得吵闹 |
| 不做 | 放弃规范要求的 Count Up |

## 5. 四条规则的落地

### 5.1 规则一：统一间距刻度

在 `web/src/styles/tokens.css` 的 `:root` 新增（两主题共用，不改几何）：

```
--space-1: 4px; --space-2: 8px; --space-3: 12px;
--space-4: 16px; --space-5: 24px; --space-6: 32px;
```

总览页所有 gap/padding 只用这六个值（响应式换档也取自刻度）：

| 位置 | 现状 | 改后 |
|---|---|---|
| `.page` gap | 26px（≤720px 18px） | 32px；≤720px 24px；≤420px 16px |
| `.section` gap | 12px | 16px |
| 面板/指标卡内边距 | `clamp(14px,1.5vw,22px)`（≤420px 16px） | 24px；≤900px 16px |
| `.metricGrid` gap | 12px | 24px（规范要求）；≤1100px 16px；≤560px 12px |
| `.statusGrid` / `.breakdownGrid` / `.componentGrid` gap | 14 / 14 / 10px | 24px；≤720px 16px |
| `.pendingSummary` gap | 8px | 12px |
| `.historySummary` / `.trendSummary` 内边距 | 10px 12px | 12px 16px（首项左 0、末项右 0 的既有对齐保持） |

### 5.2 规则二：两种字体（仅经典墨绿主题）

**用户决策**：经典墨绿**内嵌一个等宽字体**，正文用系统无衬线（不内嵌中文无衬线字体）。

在 `tokens.css` 的 `html[data-theme="classic"]` 块新增覆盖：

```
--font-sans: system-ui, -apple-system, "Segoe UI", "PingFang SC",
  "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
--font-mono: "JetBrains Mono", ui-monospace, "SFMono-Regular", Menlo,
  Consolas, "Liberation Mono", monospace;
```

新增内嵌等宽字体（我的判断：选 **JetBrains Mono**，OFL-1.1；备选 IBM Plex Mono，同为 OFL-1.1）：

- 文件：`web/src/assets/fonts/jetbrains-mono-latin-400-normal.woff2` 与 `jetbrains-mono-latin-700-normal.woff2`（latin 子集；等宽字体在现有样式里实际用到的字重只有 400 与 700）。
- 来源：`@fontsource/jetbrains-mono`（npm，版本号写进文档）。**复制**进 `src/assets/fonts/`，不让构建去解析 `node_modules`——与现有 `pingxian-song.woff2` 的做法一致，零构建期依赖风险。
- 许可：随附 OFL-1.1 文本（`web/src/assets/fonts/OFL-JetBrainsMono.txt`），并在文档记录来源、版本与许可。仓库 `review/` 记过「屏显臻宋无许可文件」的问题，新增字体必须带许可。
- `@font-face` 写在 `tokens.css`，与屏显臻宋并列、`font-display: swap`；两主题都能加载，但只有经典墨绿的 `--font-mono` 会用到它。
- 连字：JetBrains Mono 有连字，经典墨绿下对 `code`、`pre`、`.mono` 加 `font-variant-ligatures: none`，避免代码里意外连字。
- 中文回落：等宽字体不含 CJK，`<code>` / `.mono` 里的中文自然回落到栈里后面的系统无衬线。
- 体积：两个 latin woff2 约 60KB，内联进单文件后 `plugins/qq_agent_adapter/web_page_beta_generated.py` 约增大 80KB。

其余要点：

- 工程图纸主题不动（`--font-sans`/`--font-mono` 仍首选屏显臻宋）。
- 数字等宽：数值处已有 `font-variant-numeric: tabular-nums`；经典墨绿下 `--font-mono` 换成内嵌真等宽字体，数值列天然等宽且**跨设备一致**。
- **为什么必须换字体**：`tabular-nums` 只能让「同一个字体」的数字等宽，解决不了「文字无衬线」；现在两套主题的 `--font-sans` 与 `--font-mono` 首选都是屏显臻宋（衬线宋体），所以规则二的两半都必须换掉首选字体才能落地。
- 经典墨绿下 `--font-mono` 也被 `<code>`、`.mono` 小标、模型名等使用，这些一并变成等宽无衬线——这是「整体换」的预期结果。
- **不保留屏显臻宋作为回退**：经典墨绿的字体栈里不再出现「屏显臻宋」。因此经典墨绿下 `document.fonts` 不会再命中屏显臻宋，e2e 字体用例按 §8.3 改写。

### 5.3 规则三：灰阶为主、一色强调

| 元素 | 现状 | 改后 |
|---|---|---|
| 指标卡主数值 | 继承 `--ink` | 不变（主数值用墨色，强调色不参与） |
| `.activeModel`（当前生效模型） | `--accent` | `--ink` + 字重；强调色让给状态徽标 |
| 趋势图序列 | 单色柱（绿渐变） | 黑线（`--ink`）= Prompt；强调色（`--accent`）= Completion |
| 收入构成堆叠条 | 无 | 最大项 `--accent`，其余按占比用灰阶（`--ink-soft` → `--line` → `--line-soft`） |
| 状态徽标 | success/warning/danger/info/neutral | 不变（状态语义不属于「非语义彩色」） |

**明确偏离**：规范说「绿色只标涨幅」。总览页没有涨幅数据，因此不新增任何绿色涨幅标记；现有 success 徽标（在线/启用/主线路）属于状态语义，保留不动——不为字面一致破坏状态语义。

### 5.4 规则四：共用对齐边

- `.sectionHeading` 索引列统一 32px（现状 30px / ≤720px 34px），各区块标题左边线一致。
- 面板与指标卡的内容左边线一致：面板内边距 24px；指标卡 = 底托 8px + 内卡 16px = 24px（≤900px 时面板 16px = 底托 8px + 内卡 8px）。用两个局部变量保证：`--tray-pad: var(--space-2)`，`--card-pad: calc(var(--panel-pad) - var(--tray-pad))`。
- 同一 `.section` 内，指标卡栅格与下方图表/表格面板同宽同左边线（现状已满足，改版不得破坏）。
- 「图标成列」在总览页不适用（无图标列；侧边栏本次不改）。

## 6. 组件落地

### 6.1 组件 1（侧边栏）

不适用本次范围，见 §2 非目标。

### 6.2 组件 2：指标卡片

结构（每张卡，栅格位置不变）：

```
article.metricTray            ← 灰色底托（--paper-sunken），padding 8px，
  └ article.metric            ← 白卡（--paper-raised）+ 1px 边框
      ├ .metricHeading        ← code 小标 + h3 标签（保留，测试依赖 h3 文案）
      ├ strong.metricValue    ← 主数值（墨色、等宽、tabular-nums）
      ├ .metricSlot           ← 插槽，固定高度 32px
      ├ p                     ← 辅助说明
      └ small                 ← 底部辅助信息（--muted）
```

- 圆角：外圆角 = 内圆角 + 底托内边距。局部变量 `--metric-inner-radius`（蓝图 `var(--radius-sm)`，经典 `var(--radius-md)`），底托 `border-radius: calc(var(--metric-inner-radius) + var(--tray-pad))`。**只改圆角，不改任何尺寸**，两主题几何一致。
- 插槽变体（按数据可用性选，三种；「头像组」无对应数据，不做）：
  - **折线**（今日 Token 卡）：近 7 天 `budget.series[].total` 的内联 SVG 折线，强调色，线宽 1.5，无填充。
  - **柱形**（今日请求卡）：近 7 天 `chat_requests + embedding_requests` 的 7 根细柱，灰阶为主，最新一根用强调色。
  - **条形进度条**（限额卡，**用户决定保留条形、不改进度环**）：沿用现有 `.progress` / `.progressDanger` 条形（现有 DOM 与样式尽量不动），只是放进插槽并受插槽固定高度约束。**必须保留** `role="progressbar"`、`aria-label="今日 Token 限额使用"`、`aria-valuemin/max/now`、`aria-valuetext`；超限仍用 `--danger`。无限额时不渲染条形（页面不得出现 `progressbar`）。
  - 成本卡（`COST`）没有序列数据：插槽渲染等高空占位，保证四卡等高。
- 悬停上浮只作用于内卡（底托不动），避免双层位移。

### 6.3 组件 3：趋势图（`TrendPanel`）

- 卡片沿用底托语言（面板本身即白卡；如需与指标卡一致的「底托 + 白卡」，仅在视觉需要时加，本次**不加**，保持面板形态不变以守住「布局不变」）。
- 双序列折线 SVG 替代现有柱状图：
  - 黑线（`--ink`）= Prompt，强调色（`--accent`）= Completion；`vector-effect: non-scaling-stroke` 保证缩放后线宽不变。
  - 网格：4 条水平浅色虚线（`--line-soft`，`stroke-dasharray`），替代现有实线渐变网格。
  - 图例两项，与「7 天 / 15 天」控件同一行、垂直居中对齐（`align-items: center`），即规范里的「图例与控件对齐主数值中心线」。
  - 提示框：鼠标悬停/触摸某日竖线时显示该日 Prompt、Completion 与合计。图保持 `aria-hidden="true"`（装饰），键盘与读屏用户用下方明细表。
- 底部三项摘要保留（Token 合计 / 请求合计 / 单日峰值）。
- 每日明细表、7/15 天切换（含 `role="group" aria-label="趋势范围"` 与两个按钮）保留不动。
- 图表高度：桌面 180px；≤420px 132px（沿用现有窄屏高度）。

### 6.4 组件 4：收入构成（今日按模型 / 今日按路由）

- 表格上方加一条水平堆叠条（高 8px）看占比：最大项强调色，其余灰阶；带 `title`/`aria-label` 文本（如「primary-engine 66.7%」）。
- 表格保留作明细：数字列右对齐（`.numeric`）且等宽。
- 底部只留一条洞察，例如「primary-engine 占今日 Token 的 66.7%」；无数据时不渲染洞察，空态文案「今日暂无调用」保持每面板一次（共两次）。
- 洞察文案不得与现有单测断言的文本重复。

## 7. 动效（A 档）与响应式

### 7.1 动效

| 动效 | 规格 |
|---|---|
| 数字递增（Count Up） | 300ms、`--ease`（Ease Out）；仅首次进入视口播放一次；范围：4 张指标卡主数值、历史累计 5 项、趋势摘要 3 项、Bot 连接数、待处理 3 项计数。**成本（4 位小数）不做递增**（300ms 内小数闪动），直接显示终值 |
| 悬停上浮（Hover Lift） | `@media (hover: hover) and (pointer: fine)` 内生效；160ms（`--motion-fast`）；经典 `-2px` + 阴影加深，蓝图 `-1px` + 边框加深（保持硬朗） |
| 统一缓动 | 把 0.18s/0.22s/0.28s/0.32s 等零散时长统一为 `--motion-fast`(160ms) / `--motion-normal`(240ms) + `--ease`；折线、柱形与进度条出现用 `--motion-normal` |
| 减少动态效果 | 全局 reduced-motion 块已禁用动画；Count Up 组件自身再判断一次，直接渲染终值 |

Count Up 实现要点（`web/src/components/CountUp.tsx`，跨页可复用）：

- 首帧渲染**终值**；只有在「`IntersectionObserver` 与 `requestAnimationFrame` 都存在、且未开启减少动态效果、且元素进入视口」时才从 0 递增到终值。
- 环境不满足（jsdom、无 IO、无 rAF、reduced-motion）→ 永远渲染终值，现有文本断言不受影响。
- 后续数据更新只替换文本，不重播。
- 已知限制：300ms 递增期间读屏可能读到中间值（未做 `aria-hidden` + 终值副本，避免与现有 `getByText` 唯一匹配断言冲突）。

### 7.2 响应式

断点沿用现有体系，只做以下调整：

| 断点 | 调整 |
|---|---|
| ≤1100px | 指标卡 2 列，gap 16px（保持列数） |
| ≤900px | 面板内边距 16px；历史累计 2 列、明细栅格单列（保持） |
| ≤820px | 运行链路单列（保持） |
| ≤720px | 页面 gap 24px；索引列 32px；组件栅格单列；事件列表单列（保持） |
| ≤560px | **指标卡改单列**（现状 390px 仍两列、过窄）；待处理摘要单列、任务事实单列（保持） |
| ≤420px | 面板内边距 16px；**表格字号保持 12px**（现状压到 11px），靠 `.tableWrap` 横向滚动兜底；图表高 132px |
| ≤359px | 删除该断点（原只有「指标卡单列」，已被 ≤560px 覆盖） |

其他：

- 交互控件最小 44px：`segmented` 按钮已 44px；`线路详情` summary 补 `min-height: 44px` 并垂直居中。
- 悬停效果只在 `(hover: hover) and (pointer: fine)` 生效，触屏不残留位移。
- 窄屏表格允许横向滚动（已有 `overflow-x: auto`），首列宽 34% 保持。
- 任何视口不得出现横向溢出（SVG 用 `viewBox` + `width: 100%`）。

## 8. e2e 断言与文档改动（用户已批准）

### 8.1 `web/e2e/beta.spec.ts`

- `readVisibleGeometry()` → 改为结构样式快照（§4.2 的 S1 清单），`expectThemeGeometryParity()` 改为按 S1 比较。
- 受影响用例（用例名与描述同步改为「结构样式一致」语义）：
  - `initial-beta and classic themes keep identical login coordinates at …px`
  - `login verification loader keeps identical coordinates in both themes`
  - `initial-beta and classic themes keep identical shell and config page coordinates`
- `scrollbar keeps shell edges stable at 1280/390/320px`：单主题内校验，逻辑不动；但经典墨绿换字体后必须仍无横向溢出，若失败修 CSS 而不是放宽断言。

### 8.2 文档

- `docs/plan-web-refactor.md`：更新「两套主题共用同一字体」「共用元素坐标」的决策段落。
- `docs/features-interaction.md`（约 341 行的同源描述）：同步更新。

### 8.3 字体相关的既有断言改写（评审发现，已核实）

`web/src/lib/theme.test.tsx`：

- 用例 `keeps classic on the shared layout dimensions while allowing palette and rounded skin tokens`：禁列去掉 `font-`，改为「classic 块**允许** `--font-sans`/`--font-mono`，仍**禁止** `--sidebar-width|--topbar-height|--bottom-nav-height|--content-max|--ease|--motion-`」，并加正向断言：classic 块的 `--font-sans` 不含「屏显臻宋」，`--font-mono` 以 `"JetBrains Mono"` 开头。
- 用例 `embeds the project PingXian font for both shared themes with system fallbacks`：改名为「…for the blueprint theme with system fallbacks」；保留 `@font-face` 与 `:root` 的屏显臻宋断言（蓝图不变）；把「classic 块不得出现 `--font-sans|--font-mono`」改为「classic 块的 `--font-sans`/`--font-mono` 不得包含屏显臻宋」。
- 契约边界不变：classic 仍只覆盖调色板、圆角与字体；四个尺寸 token 与 `--ease`/`--motion-*` 仍不允许在 classic 覆盖（本次统一缓动只改总览页 CSS，不动 tokens）。

`web/e2e/beta.spec.ts:828-880`（字体用例）：

- 蓝图部分全部保留：`--font-sans`/`--font-mono` 以屏显臻宋开头、`body`/`.mono` 含屏显臻宋、`document.fonts.check` 为 true、faces 含 `loaded`、无外部字体请求。
- 经典墨绿部分改为：`body` 的 `font-family` **不含**「屏显臻宋」且与蓝图不同；`document.fonts` 含 `JetBrains Mono` 且 `status: loaded`；仍断言无外部字体请求。
- 用例名改为 `new console loads the bundled PingXian font for the blueprint theme without external requests`。

因此受影响用例清单是「三处几何 + 一处字体 + scrollbar」。

## 9. 验收标准（AC）

1. `cd web && npm run test` 全绿（含改写后的 `theme.test.tsx` 字体断言），且包含新增用例：Count Up（无 IO/rAF → 终值；有 IO+rAF → 递增后收敛终值；reduced-motion → 终值）、指标卡插槽三变体与 progressbar 语义、堆叠条与洞察、折线双序列、间距/圆角 token 断言、空态与无数据态。
2. `cd web && npm run typecheck && npm run lint && npm run build` 通过。
3. 仓库根 `python3 scripts/sync_web_page.py` 后 `cd web && npm run check:generated` 通过；`web/src/assets/fonts/OFL-JetBrainsMono.txt` 随附，文档记录了字体来源、版本与许可；构建产物无外部字体请求。
4. `npx playwright test`（`web/e2e/beta.spec.ts` 全量，**必须 mock 全部 API**）通过，含改写后的三处结构一致性用例、字体用例与 scrollbar 用例。
5. 多视口实测（1280×900、1024×768、820×1180、390×844、320×640）两主题：无横向溢出、无重叠、表格可读、触控目标 ≥44px。
6. reduced-motion 下无动画、数字直接终值。
7. 登录后构建线动效（`siteReveal`）在桌面与 ≤900px 紧凑模式仍正常，无 pageerror。
8. 不 commit / 不 push；人工验收可用 18080 测试实例（`http://192.168.1.111:18080/agent-beta/`），不得连接生产 8080 或生产库。

## 10. 风险与已知限制

1. **经典墨绿换字体影响所有页面**（登录、设置、改密），可能出现新的换行/溢出，尤其 320px、表格与长 `<code>`；必须靠 §9.4/§9.5 覆盖。
2. **结构样式断言弱于坐标断言**：发现不了「经典主题把某元素宽度写死成不同值」；用关键容器宽度白名单补强（§4.2）。
3. 指标卡内卡因底托变窄 16px：1101–1280px 的 4 列区间里辅助说明换行增多（主数值不受影响）。
4. 折线提示框在触屏上只能点按，键盘/读屏靠明细表兜底。
5. 限额卡保留条形进度条（用户决定），工程图纸主题的「直角刻度」观感不受影响；代价是插槽图形种类为「折线 / 柱形 / 条形」三种，其中条形不带图形变化。
6. 成本卡插槽为空占位（无序列数据）。
7. 经典墨绿正文不内嵌中文字体，不同机器上会落到不同系统无衬线（雅黑 / 苹方 / Noto），跨机器像素级不完全一致；数字与代码用内嵌 JetBrains Mono，跨设备一致（已放弃坐标一致断言，代价可接受）。

## 11. 留给实现者的空间

- 折线/柱形的具体 SVG 坐标与路径算法。
- 提示框的具体定位方式（SVG 内浮层或绝对定位）。
- 洞察文案的具体措辞（需与现有断言文本不冲突）。
- 间距刻度 token 的命名（只要全页一致）。
- Count Up 的缓动实现细节（rAF 时间插值）。

## 12. 评审记录（builder check，已完成）

评审读了文档并核对了 `OverviewPage.tsx` / `.module.css` / `.test.tsx`、`tokens.css`、`theme.test.tsx`、`pageReveal.ts`、`siteReveal.ts`、`beta.spec.ts`、`global.css` 及全部 classic 作用域规则，带回三个问题。我逐个核实后按「我能合理决定」处理，均未改变用户已确认的决策：

| 评审问题 | 核实结果 | 处理 |
|---|---|---|
| `theme.test.tsx` 两条断言禁止 classic 覆盖字体 | 属实（`theme.test.tsx:73-99`） | 改写断言，只放开 `--font-sans`/`--font-mono`，其余禁列不变（§8.3） |
| `beta.spec.ts:828-880` 断言两主题 `body` 字体完全相同 | 属实 | 经典墨绿部分改为「不含屏显臻宋且与蓝图不同」，蓝图部分与「无外部字体请求」保留（§8.3） |
| S1 若比较 `overflow-x`/`overflow-y`，现状就会红 | 属实（`ChangePasswordPage.module.css` 基础 `.card` 无 `overflow`，classic 覆盖为 `hidden`） | 从比较项移除 `overflow`，不越界改 `ChangePasswordPage`（§4.2） |

评审另外确认（供参考）：`pageReveal` 把 `ARTICLE` 当独立单元不再下钻，`article.metricTray > article.metric` 不改变被采样区块数量；`siteReveal` 采样会跳过 SVG 子元素；vitest 配置 `css: true` 且 jsdom 能解析 `var()`/`calc()`，间距/圆角 token 断言在单测里可行；`tests/test_repo_guards.py` 与 `tests/test_search_providers.py` 对 `docs/features-interaction.md` 的断言不涉及本次要改的主题描述段。
