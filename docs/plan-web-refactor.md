# Web 控制台重构实施计划

- 分支：`refactor/web-overhaul`
- 状态：P0/P1/P2/P3 已实施并通过回归；P4 入口已调整，完整验收待完成，旧实现清理另行确认
- 目标：以双线并行方式重构 `/agent-web` 的信息架构、交互模型、视觉与前端工程；旧版持续可用，新版先作为 beta 运行，不改变现有 API 业务语义和安全边界

## 1. 背景与目标

用户反馈当前 Web “不好用”。本轮确认的范围是整体重构，包含：

1. 信息架构：从 12 个平铺标签改为按任务分组的导航。
2. 交互稳定性：消除全局轮询重绘、表单焦点丢失、切页请求竞态等问题。
3. 视觉与移动端：提升排版、密度、可读性和手机操作体验。
4. 前端工程化：引入组件、路由、请求缓存、类型化 API 契约和浏览器测试。

### 非目标

- 不重写 FastAPI 路由或现有业务 API。
- 不改变登录、会话、2FA、凭据脱敏、两段确认、审计、改前备份等安全契约。
- 不接入生产库，不读取或修改生产数据。
- 主题切换已在旧版 `/agent-web/` 与新版 `/agent-beta/` 同步提供：新版默认采用「工程图纸」暖纸工程网格与墨绿风格，并把 2.2 墨绿配色保留为「经典墨绿」备案主题；新版两套主题共用布局与尺寸体系（结构样式一致），经典墨绿使用系统无衬线 + 内嵌 JetBrains Mono 等宽字体，工程图纸保留屏显臻宋；文字度量与元素坐标允许随字体不同；经典墨绿可保留圆角、柔和阴影与差异化微动效（深绿登录侧栏、浮动几何、药丸开关/按钮、呼吸状态点与加载光晕等），可在登录页、顶栏与移动端抽屉切换，两版共用 `localStorage["yunbot_ui_theme"]`；多语言、插件化页面仍不在本轮范围。
- 登录密码：Web 初始密码来自 `AGENT_WEB_TOKEN`；首次登录强制在网页端改密，新密码仅存加盐摘要到 `data/state/web-password.json`（0600、gitignore、不随 update 覆盖）。两版页面均提供修改密码入口，改密后旧会话全部失效。
- beta 验证期间不删除旧页面、旧样式和旧脚本；旧版 `/agent-web/` 始终可用，新版独立挂在 `/agent-beta/`。

## 2. 现状判断

以下结论来自本次静态阅读，置信度为 `high`，尚未做浏览器复现：

- `web_page.py` 仍输出一个自包含 HTML；CSS/JS 已拆到 `web_page_parts/`，但最终仍合并为经典脚本。
- `script_core.py::doLoad()` 按当前视图请求数据，请求返回后用**请求结束时的当前视图**渲染；中间切页没有请求代次校验或取消，存在旧响应渲染到新视图的竞态。
- `script_backup.py` 注册 `setInterval(load, 5000)`，全局每 5 秒触发当前视图加载。
- 设置、模型、MCP 等视图在轮询后整体重写 `innerHTML`，搜索框、菜单和未提交输入可能被打断。
- 顶部有 12 个平铺标签；设置页包含 233 个环境变量和 37 个 YAML 项，主要依赖簇导航与搜索。
- 切页不更新 URL；仅首次读取 `?view=`，刷新、前进、后退无法可靠恢复页面和筛选状态。
- 前端测试大量依赖 `_PAGE` 源码子串、函数名和 Node DOM shim，能够捕获部分回归，但无法替代真实浏览器测试。
- 现有测试明确要求页面自包含、无外部 CDN 资源；运行时零静态目录依赖是必须保留的约束。

## 3. 已确认的技术决策

- 前端：React + TypeScript + Vite。
- 路由：React Router，新版基础路径 `/agent-beta/`。
- 服务端状态：TanStack Query，负责缓存、取消、节流和分资源轮询。
- 表单状态：组件本地状态 + 明确的 dirty 保护，不放入全局轮询状态。
- 样式：CSS Variables + CSS Modules，先不引入重型 UI 框架。
- 测试：Vitest + Testing Library + Playwright。
- 构建产物：JS/CSS 内联为单个 HTML，并生成 Python 页面模块；运行时不需要 Node 或静态目录。
- 双线部署：旧版保留 `/agent-web/`，新版 beta 使用 `/agent-beta/`，共用现有 `/agent-web/api/*`。
- 字体：新版内嵌项目内置「屏显臻宋」WOFF2（`web/src/assets/fonts/pingxian-song.woff2`，与 `data/fonts/屏显臻宋-瘦金风格.ttf` 同源）与 JetBrains Mono WOFF2（`web/src/assets/fonts/jetbrains-mono-latin-400-normal.woff2`、`web/src/assets/fonts/jetbrains-mono-latin-700-normal.woff2`，OFL 许可见 `web/src/assets/fonts/OFL-JetBrainsMono.txt`），工程图纸主题的 `--font-sans` 与 `--font-mono` 首选「屏显臻宋」并保留系统回退；单文件构建会把字体内联进页面，不请求外部字体 CDN。两套主题共用布局与尺寸体系（结构样式一致），经典墨绿使用系统无衬线 + 内嵌 JetBrains Mono 等宽字体，工程图纸保留屏显臻宋；文字度量与元素坐标允许随字体不同（旧版 `/agent-web/` 当前仅在字体栈中声明 Inter / JetBrains Mono，并未加载 `@font-face`）。
- 视觉方向（已按后续确认更新）：新版默认回到「工程图纸」工程风——暖纸底、工程网格、墨绿强调、直角边线与编号导航，登录页/验证 loader/修改密码页加入旋转方框、准星、刻度尺与定位括号等几何元素，并刷新登录与总览说明文案；蓝图登录页沿用经典墨绿的双栏信息布局（登录页、顶栏与移动端抽屉均可切换主题）；2.2 配色保留为「经典墨绿」备案主题：两套主题共用布局与尺寸体系（结构样式一致），经典墨绿使用系统无衬线 + 内嵌 JetBrains Mono 等宽字体，工程图纸保留屏显臻宋；文字度量与元素坐标允许随字体不同；经典墨绿可保留圆角卡片/按钮/标签、柔和阴影、深绿登录侧栏，以及旋转/漂浮几何、药丸切换、呼吸光晕等差异化动效（保存在本浏览器 `localStorage`，不写会话凭据）。总览默认显示当前模型与连接状态，展开「线路详情」查看主备模型、调用链和配置来源。宽度不超过 900px 时，左上角菜单和底栏「更多」均从左侧展开导航，点击右侧遮罩可关闭。
- 页面过渡：新版所有路由页面与修改密码页、旧版各标签视图在进入时，主要区块按 DOM 顺序依次从下方上浮归位（总时长约 0.8 秒内），轮询或查询参数变化不重播；`prefers-reduced-motion: reduce` 下不播放并保持内容可见。
- 交互组件：统一引入侧边栏、抽屉、Tooltip、Toast、Alert、Modal、Popconfirm，并明确各自的使用边界。

## 4. 信息架构

### 4.1 主导航

| 分组 | 页面 | 路径 |
|---|---|---|
| 工作台 | 总览 | `/overview` |
| 配置 | 模型与检索 | `/settings/models` |
| 配置 | 语音 | `/settings/speech` |
| 配置 | MCP | `/settings/mcp` |
| 配置 | 人格 | `/settings/persona` |
| 配置 | 设置详情（直达路由，由功能簇/原始配置入口进入） | `/settings` |
| 自动化 | 定时任务 | `/automation/cron` |
| 自动化 | 主动触发 | `/automation/nudge` |
| 数据与维护 | 记忆 | `/data/memory` |
| 数据与维护 | 群统计 | `/data/groups` |
| 数据与维护 | 备份 | `/data/backup` |
| 系统 | 日志 | `/system/logs` |

桌面端使用左侧分组导航：配置区保留模型与检索、语音、MCP、人格、高级五个专用页，其余配置簇按“对话与内容 / 记忆与知识 / 数据与归档 / 推送与出站”折叠归纳，默认收起；专用页提供对应原始配置入口。“全部设置”不作为常驻菜单项。移动端使用底部主导航和“更多”面板。所有路径支持刷新、前进、后退和直接访问。

beta 阶段路径以 `/agent-beta/` 为基础，例如 `/agent-beta/overview`、`/agent-beta/settings`；旧版 `/agent-web/` 的 URL 和行为保持不变。新版 Router basename 为 `/agent-beta`，API Client 仍请求 `/agent-web/api/*`。

### 4.2 设置页

- 移除设置页中与总览重复的运行状态卡。
- 将现有簇按业务域分组，具体映射在 P0 盘点后确定。
- 搜索覆盖键名、名称、描述、当前值和生效时机。
- 支持 `/` 或 `Cmd/Ctrl + K` 聚焦搜索。
- 设置详情展示：当前值、默认值、来源、生效时机、风险等级、影响说明、关联设置。
- 凭据继续只写不回显；编辑时留空表示不修改。
- 写操作继续走现有 challenge 两段确认，但确认界面改为结构化 diff 和影响说明。
- 本轮不做跨字段批量提交，避免后端单键写接口产生部分成功语义。

## 5. 前端架构

### 5.1 建议目录

```text
web/
  package.json
  package-lock.json
  vite.config.ts
  index.html
  src/
    app/                 # 应用壳、Provider、路由、错误边界
    components/          # 设计系统与通用组件
    features/            # 按业务页面组织
    lib/                 # API Client、类型、格式化、认证
    styles/              # 设计令牌与全局样式
    test/                # 测试工具和 fixtures
scripts/
  sync_web_page.py       # 将构建后的 HTML 同步为 Python 模块
plugins/qq_agent_adapter/
  web_page.py               # 保留旧版页面与 web._PAGE 兼容出口
  web_page_beta.py          # 新版 beta 页面入口
  web_page_beta_generated.py # 新版构建产物，提交入库
```

### 5.2 API 与状态

- 所有请求经过统一 API Client，自动携带会话 Bearer，不把 token 放入 URL。
- API 返回类型按现有接口建立 TypeScript 契约；未知字段保留兼容空间。
- Query Key 按资源和参数拆分，避免一个视图刷新影响另一个视图。
- 请求使用 AbortSignal；视图卸载或 query key 变化时取消旧请求。
- 轮询仅在页面可见且对应视图激活时运行。
- 写入成功后精确失效相关 query，不整页刷新。

### 5.3 建议轮询策略

| 资源 | 默认策略 |
|---|---|
| 总览 | 激活且页面可见时 5 秒 |
| 模型/检索状态 | 15 秒 |
| TTS / MCP 状态 | 15 秒 |
| 定时 / 主动 | 10 秒 |
| 备份状态 | 30 秒 |
| 群统计 | 60 秒 |
| 设置 | 手动刷新 + 写入后刷新 |
| 记忆 | 进入页面和手动刷新 |
| 日志 | 手动刷新；自动刷新开启时 3 秒 |

## 6. 构建与 Python 集成

1. `web/` 保存 TypeScript/React 源码。
2. Vite 构建为单个 `web/dist/index.html`，JS/CSS 全部内联。
3. `scripts/sync_web_page.py` 将 HTML 写入 `plugins/qq_agent_adapter/web_page_beta_generated.py`。
4. `web_page_beta.py` 从生成模块重新导出 `_BETA_PAGE`，供 `/agent-beta/` 及其 React Router 深链使用；旧版 `web_page.py` 和 `web._PAGE` 保持不变。
5. 生成文件提交入库，保证只安装 Python 依赖时也能运行新版 Web。
6. CI 增加 Web job：安装 Node、`npm ci`、lint、typecheck、单测、构建、生成文件漂移检查、Chromium 安装和 Playwright E2E。
7. Docker 继续复制 `plugins/`，运行阶段不需要 Node。
8. `web/package-lock.json` 已改为跟踪；`node_modules/`、`web/dist/`、Playwright 报告和测试产物继续忽略。

## 7. 交互组件规范

参考 `/tmp/别再管所有弹出来的东西都叫弹窗了（视频转写笔记）.md`，新版统一按打扰程度和上下文关系选择组件：

| 组件 | 用途 | 约束 |
|---|---|---|
| Tooltip | 控件辅助说明、缩写解释 | 不承载关键信息；支持键盘和触摸触发 |
| Toast | 保存成功、复制成功等短暂结果反馈 | 默认约 2 秒消失；错误可延长并提供重试动作 |
| Alert | 持续存在的重要提示、降级状态、待重启提醒 | 不使用 Toast 替代；可关闭范围需明确 |
| Drawer | 列表详情、较长表单、需要对照列表的编辑 | 保留背景列表上下文；支持焦点陷阱、ESC、焦点恢复；移动端全屏 |
| Modal | 高风险、不可恢复、必须明确决策的操作 | 背景遮罩锁定；按钮写清具体动作；不用“是/否” |
| Popconfirm | 高频、轻量、低风险的确认 | 贴近触发按钮；不用于危险或不可恢复操作 |
| 新页面 | 完整、独立、深度流程 | 不硬塞进弹窗或抽屉 |

额外规则：

- 有内容的表单抽屉/Modal 不支持点击蒙层直接关闭；关闭前检查 dirty 状态，明确“放弃更改”或保留草稿。
- 可撤销操作优先提供 Toast + 撤销；只有后端已有可靠撤销/补偿能力时才使用，不能改变现有安全写语义。
- 确认按钮使用动作文案，例如“删除此备份”“保存并重启”“确认覆盖凭据”。
- 侧边栏负责一级分组；移动端侧边栏转为抽屉，主导航使用底部栏 + “更多”。
- Toast 需要队列、最大数量、`aria-live` 和稳定 ID，避免轮询重复刷屏。
- Tooltip 不用于隐藏错误原因、风险警告、生效时机等关键信息。

## 8. 安全契约

以下内容必须保持不变，并由 Python 与浏览器测试共同覆盖：

- 未配置 `AGENT_WEB_TOKEN` 时整个 Web 面不挂载。
- 原始 token 只能调用登录接口；数据面只认服务端会话。
- 写面开启时登录仍需 TOTP；会话凭证存 sessionStorage。
- token 和会话不接受 URL query；现有 `#token=` 仅预填并立即抹除。
- 凭据不回显、不写入日志；secret 编辑留空表示不修改。
- 写操作保留 challenge、nonce 单次消费、审计和改前备份。
- 备份下载继续使用一次性 HttpOnly 票据。
- 新页面不得请求外部 CDN、字体、统计脚本或第三方资源。

## 9. 测试与验收

### 9.1 自动化测试

- Python：保留现有 API、认证、权限、设置写入、备份、日志等回归。
- 前端单测：API Client、路由、Query 取消/缓存、设置筛选、表单 dirty 状态。
- 组件测试：导航、设置行、确认弹窗、危险操作、错误态。
- Playwright：使用 mock API 覆盖关键用户旅程，不连接生产服务或数据库。
- 浏览器视口：至少覆盖 360×640、390×844、1280×800、1440×900。

### 9.2 验收标准

- 设置搜索输入连续 10 秒，焦点和值不丢失。
- 快速切换页面时，旧请求不得覆盖新页面。
- 刷新、前进、后退可以恢复当前页面、设置簇和筛选条件。
- 页面隐藏时停止非必要轮询。
- 360px / 390px 宽度无页面级横向滚动，主要触控目标 ≥44px。
- 新版页面与桌面侧栏分别为占位式滚动条预留宽度，内容增减或打开导航抽屉时，顶栏、正文与导航保持水平对齐。覆盖式滚动条不额外占位。
- 登录、会话过期、2FA、凭据不回显、两段确认、审计行为不回归。
- 构建产物保持自包含，不请求外部网络资源。
- Python 全量默认套件、Web API 套件、前端 lint/typecheck/单测、Playwright 关键流程通过。

### 9.3 计划验证命令

前端能力就位后执行：

```bash
cd web
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npm run check:generated
npm run test:e2e
```

Python 与生成产物检查：

```bash
.venv/bin/python -m pytest tests/test_web*.py tests/test_mcp_web.py tests/test_cron_web.py -q
.venv/bin/python scripts/sync_web_page.py --check
.venv/bin/python -m pytest -q -m "not pg and not perf"
.venv/bin/python -m ruff check agentcore plugins tests bot.py scripts
.venv/bin/python -m ruff format --check agentcore plugins tests bot.py scripts
.venv/bin/python -m pyright agentcore
```

以上命令是完整门禁；P0/P1/P2/P3 实际执行范围与结果见 9.4、9.5 和 9.6。未执行的全量套件不能视为已通过。

### 9.4 P0/P1 验证证据（2026-12-26）

以下结果均为本次实际运行，未连接生产服务或生产数据库：

- 前端：`npm run lint`、`npm run typecheck`、`npm test` 通过（3 个测试文件、8 个用例）。
- 构建：`npm run build` 通过，产物为单个 `web/dist/index.html`（320.30 kB，gzip 100.56 kB）；`npm run check:generated` 通过。
- 浏览器：`npm run test:e2e` 通过（Chromium + mobile-chrome，共 12 个用例），覆盖登录、`#token=` 预填后抹除、360/390px 无横向溢出与抽屉、1280/1440px 桌面分组导航。
- Python Web 定向回归：`tests/test_web*.py tests/test_mcp_web.py tests/test_cron_web.py` = 398 passed。
- Python 全量默认回归（排除 `pg` 与 `perf`）：6351 passed，126 deselected，1 xfailed。
- 静态门禁：ruff check 通过，ruff format check 通过（460 files）；`pyright agentcore` 为 0 errors / 0 warnings。
- 路由安全：beta 页面与 React Router 深链是显式公开白名单；数据面仍要求会话，旧版页面与 API 回归通过。
- 视觉基线：已用 mock API 捕获并检查桌面登录、桌面侧边栏、移动底栏和移动抽屉截图；截图保存在 `/tmp/opencode/`，不作为运行依赖。

P2 的总览、全部设置、模型与检索页面已实施；语音、MCP、人格、自动化、记忆、群统计、备份和日志等 P3 页面仍未实施，9.2 中对应验收项随 P3 完成。

### 9.5 P2 验证证据（2026-12-26）

以下结果均为本次实际运行，未连接生产服务或生产数据库：

- 总览：接入实时 LLM 主备线路、模型池与调用链、协议端连接、今日与历史预算、7/15 天趋势、组件状态、待处理事项和最近事件；单块失败通过 `errors` 隔离。
- 全部设置：跨簇搜索覆盖键名、标签、说明、当前值与生效时机；`q`/`cluster` 写入 URL 并可恢复；设置页不轮询，写后失效刷新；编辑器具备 dirty 保护、预览、两段确认、版本校验和 secret 留空不修改语义。
- 模型与检索：展示 LLM、Embedding 与搜索源状态；支持 Provider 新增、编辑、删除、排序、设主、测试和模型列表；编辑抽屉内可获取模型 ID 并单选填入；写动作沿用两段确认，测试与模型列表不触发确认；15 秒轮询仅在页面可见且已有数据时进行。
- 前端静态门禁：`npm run lint`、`npm run typecheck` 通过；`npm test` 通过（7 个测试文件、23 个用例，包含设置搜索 10 秒焦点保持和轮询可见性）。
- 构建与生成：`npm run build` 通过，单文件产物 415.66 kB（gzip 124.49 kB）；`npm run check:generated` 通过，生成源 HTML 为 415662 bytes。
- 浏览器：`npm run test:e2e` 通过（Chromium + mobile-chrome，共 16 个用例），新增 390px 设置页 URL 恢复、10 秒焦点保持与编辑器，390px 总览 7/15 天本地切换，以及 360/390px 模型页状态、Provider 卡片和移动导航覆盖。
- Python Web 定向回归：`tests/test_web*.py tests/test_mcp_web.py tests/test_cron_web.py` = 398 passed。
- Python 全量默认回归（排除 `pg` 与 `perf`）：6351 passed，126 deselected，1 xfailed，202 warnings。
- 静态门禁：ruff check 通过，ruff format check 通过（460 files）；`pyright agentcore` 为 0 errors / 0 warnings / 0 informations。
- 交付检查：`git diff --check` 通过；旧版页面、旧前端实现与生产环境均未改动或访问。

### 9.6 P3 验证证据（2026-12-26，2026-12-27 综合评审修复后复核更新）

以下结果均为实际运行，未连接生产服务或生产数据库：

- 九页范围：语音、MCP、人格、定时任务、主动联系、记忆、群统计、备份、日志全部接入 beta；12 个业务路由均渲染真实页面，旧版 `/agent-web/` 保持可用。
- 共享交互修复：嵌套 Dialog 可访问性栈、busy 关闭保护、隐藏后轮询恢复、写请求结果不确定提示、mutation 缓存清理、移动端 16px 输入和 muted 对比度均已补齐；综合评审后进一步补齐路由 dirty 拦截、焦点陷阱、Toast portal、Tooltip、标题/焦点、触控与底栏安全间距。
- 安全与契约加固：Cron/Nudge 增加 revision、target、run_id 与重复运行保护；MCP 增加 expected state 和逐通道凭据校验；Persona 增加 revision/effective default 与挑战基线；Backup 增加独立 `download_id`/cookie、严格 query 校验和文件身份绑定。未改变写面两段确认、TOTP、审计、备份和 secret 不回显语义。综合评审后补上运行期写面关闭实时校验、共享试跑去重、一次性改期一致性、Provider expected_rev、keyed HMAC revision、真实客户端 IP 白名单和 symlink/TOCTOU 防护。
- 前端静态门禁：`npm run lint`、`npm run typecheck` 通过；`npm test` 通过（34 个测试文件、319 个用例）。
- 构建与生成：`npm run build` 通过，单文件产物 766.61 kB（gzip 215.99 kB）；`npm run check:generated` 通过，生成源 HTML 为 766615 bytes。
- 浏览器：`npm run test:e2e` 通过（单 Chromium 项目 + 测试内移动设备场景，共 34 个用例），覆盖登录 2FA/过期恢复/登出、设置两段确认与 dirty 放弃、busy 保护、Toast/错误态、标题/焦点、Tooltip、全部页面无横向溢出、移动底栏/触控/Drawer 焦点陷阱。
- Python 全量默认回归（`pytest -q`）：**6638 passed / 127 skipped / 1 xfailed**（`scripts/check_review_docs.py --write-stats` 实测，详见 `BACKLOG.md` 顶部计数块；本地未配置 PG，PG 契约与迁移由 CI 独立 job 复验）。
- 静态门禁：ruff check 通过，ruff format check 通过（463 files）；`pyright agentcore` 为 0 errors / 0 warnings / 0 informations。
- 交付检查：`git diff --check` 通过；旧版页面、旧前端实现与生产环境均未改动或访问。
- 剩余风险：多 worker/多实例部署时进程内 session/限速/nonce/票据/锁不共享（revision key 可显式配置）；MCP/Provider revision 未配置专用 key 时进程随机 fallback；Windows 兼容为模拟验证；真实跨标签页 Web Locks 下载时序尚未做浏览器验证。扩展诊断 `pyright agentcore plugins` 仍报告既有插件错误，不属于 CI 门禁，未扩大到无关模块修复。

### 9.7 推送前兼容性修复

P3 之后修改了旧版 MCP 和定时任务脚本，以适配共享 API 的版本校验与详情读取。提醒编辑按版本原子替换，省略参数时保留原值；一次性提醒按任务时区改期。日志页源码现可正常收录。验证范围见 [修复记录](../review/FIX-web-overhaul-20261226.md)。

## 10. 实施批次

### P0：基线与盘点

- 盘点全部页面、API 契约、设置簇和现有前端测试。
- 记录关键页面截图与移动端问题清单。
- 建立前端构建骨架和生成产物校验。
- 输出：API 类型草案、页面映射表、测试基线。

### P1：应用骨架

- 设计令牌、通用组件、路由、登录、API Client、Query Provider、错误边界。
- 实现主导航、URL 同步和深链回退；API Client 支持 AbortSignal，Query 默认关闭窗口焦点重取。具体资源轮询和页面可见性暂停随 P2/P3 页面接入。
- 新页面挂在 `/agent-beta/`，旧页面保留 `/agent-web/`。
- beta 页面增加明确的“新版 beta / 返回旧版”入口，不自动跳转。
- P0/P1 阶段 12 个业务位置使用明确的占位页；P2/P3 已逐页替换为真实页面，当前 12 个业务路由均已接入，占位页仅作为未知路径回退。

### P2：每日核心页面（已实施）

- 总览。
- 设置详情（`/settings`）。
- 模型与检索。
- 完成设置搜索、表单 dirty 保护、结构化确认和移动端适配。

### P3：其余功能页（已实施）

- 语音、MCP、人格。
- 定时任务、主动联系。
- 记忆、群统计、备份、日志。
- 完成设置/Provider/任务确认的版本绑定、运行中与重复发送保护、逐通道凭据校验、备份票据隔离及对应后端回归。

### P4：验收与入口切换

- 完成全量回归、浏览器验收和回退演练。
- 按用户确认的方案共用 `PORT`（默认 8080），`/` 重定向至 `/agent-beta`，保留旧版入口。
- 同步 README、`docs/features-interaction.md`、`docs/operations.md` 等文档。
- 旧 `web_page_parts` 和源码子串测试是否清理另行确认；在旧版保留期间不删除其依赖。

## 11. 发布与回退

- beta 期间旧页面保留，用户可随时在旧版与新版之间切换。
- 新版出现阻断问题时，停止推广 beta 入口，旧版继续作为可靠路径。
- 旧实现是否最终下线单独确认；至少在新版覆盖全部 12 个现有功能且安全契约测试通过前，不删除旧版。
- 不自动 commit、不自动 push；提交和发布按用户明确指令执行。

## 12. 风险与待确认项

- **范围较大**：P2/P3 已按批次交付全部 12 个业务页面；P4 仍需完成全量验收、回退演练，旧版清理另行确认。
- **生成文件漂移**：必须用 CI 检查构建产物与源码一致。
- **旧测试耦合**：大量 `_PAGE` 源码断言需要迁移为页面契约和浏览器行为测试。
- **视觉方向已确认**：新版默认采用「工程图纸」工程图纸风（暖纸工程网格、墨绿强调、直角结构与几何装饰元素），「经典墨绿」备案主题通过网页端主题切换保留：两套主题共用布局与尺寸体系（结构样式一致），经典墨绿使用系统无衬线 + 内嵌 JetBrains Mono 等宽字体，工程图纸保留屏显臻宋；文字度量与元素坐标允许随字体不同，经典墨绿仍可呈现圆角、柔和阴影与差异化微动效；旧版 `/agent-web/` 保持原有主题切换兼容。
- **真实浏览器覆盖**：已新增 Node 24 Web job 与 Playwright 环境；P2/P3 已用 mock API 覆盖全部页面、登录、移动导航、设置焦点、总览趋势和九页冒烟旅程，但真实跨标签页下载时序与生产环境兼容性仍需 P4 验证。
