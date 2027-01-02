# 更新日志

本项目遵循[语义化版本](https://semver.org/lang/zh-CN/)与 [Keep a Changelog](https://keepachangelog.com/zh-CN/) 格式。
版本号以 `pyproject.toml` 为准（PEP 440：`1.0.3b1` = 1.0.3-beta）。

## [Unreleased]

## [2.3.2] - 2027-01-02

### 修复

- 修复同一轮内模型收到图片成功回执后仍反复改写正文并再次调用图片渲染工具、导致连续发出大量长图的问题：`render_text_image` 与 `render_pivot_image` 共享单轮成功投递上限 3 次，达到上限后移除图片工具 schema 并提示模型用文字收尾，继续调用会被拒绝，累计 2 次拒绝即中止本轮（2027-01-02 线上摘要任务一轮 17 次成功调用，双目标共发出 34 张图）。

## [2.3.1] - 2027-01-01

### 修复

- 修复一键部署脚本 systemd unit 与 `AGENT_ENV_FILE` 不一致、写入非原子的问题。
- 修复取消成功的到期提醒仍被发送，以及投递失败时重新启用已取消提醒的问题（#227）。
- 修复月度用量账本临时读取失败后缓存空账本并覆盖整月历史的问题（#228）。
- 修复 `agent_turn` 模型调用失败仍投递错误文案并停用一次性任务的问题（#229）。
- 修复单目标定时文件发送缺少撤销检查与投递回执、可能整轮重试重发的问题（#230）。
- 修复 OpenAI 兼容接口在 HTTP 200 返回错误包时被模型探测判为成功的问题，并补齐多协议响应结构校验（#231）。
- 修复同一响应内重复 `tool_call_id` 导致写工具重复执行的问题（#232）。
- 修复批量 Embedding 请求显式传入 `timeout=None` 丢失 HTTP 超时的问题（#233）。
- 修复全局通知不限额时独立 push 每日限额失效的问题（#234）。
- 修复滚动摘要耗尽每日硬预算后仍调用事实抽取模型的问题（#235）。
- 修复滚动摘要被截断时仍覆盖旧摘要并推进水位的问题（#236）。
- 修复防抖合并后聊天正文与长期记忆提取消息顺序不一致的问题（#237）。
- 修复停用当前主 Provider 后模型状态与实际调用线路不一致的问题（#238）。
- 修复工作区同名图片覆盖时按新增容量清理、可能误删其他图片的问题（#239）。
- 修复 Windows 下保存 CRLF 配置时额外插入回车的问题（#240）。

## [2.3.0] - 2026-12-31

### 新增

- 新版 Web 控制台登录验证卡从全屏遮罩内联到登录表单下方；登录成功后首次进入主页播放一次性「构建线描线落墨」动效（桌面按屏幕分段、宽 ≤900px 走紧凑模式，`prefers-reduced-motion` 下跳过；构建线走到 50% 时开始柔和文字淡入）。
- 总览页按 UI 设计规范改版：`--space-1..6` 间距刻度与响应式断点整理；指标卡灰色底托 + 32px 插槽（今日 Token 折线、今日请求细柱、成本空占位、限额保留条形进度条）；趋势图改为 Prompt / Completion 双序列折线与支持鼠标与触屏的提示框；收入构成新增堆叠条与一条洞察。
- 动效分级：CountUp 数字递增（300ms，仅进入视口播一次）、面板悬停上浮（仅 `hover: hover` 且 `pointer: fine` 生效）、统一 `--motion-fast` / `--motion-normal` + `--ease`。
- 经典墨绿主题改用系统无衬线正文 + 内嵌 JetBrains Mono 等宽字体（附 OFL 许可），工程图纸主题保留内置屏显臻宋。

### 变更

- 新版 Web 控制台两主题一致性门禁由「元素坐标一致」改为「结构样式一致」，设计、交互与重构文档同步更新。
- 按需加载 MCP 管理、jieba 分词与渲染依赖，缩减启动时的模块导入开销。

### 修复

- 修复登录后首屏仍在加载时页面先闪现内容再清屏重播构建动效的问题。
- 修复两主题验证卡结构用例在进度为 0% 时的快照竞态。

### 文档

- 新增总览页改版设计文档、实施计划与 `review/REVIEW-55aa972..workdir.md` 增量评审报告；README 文档索引与 BACKLOG 测试计数同步。

## [2.2.3] - 2026-12-30

### 新增

- 支持 `AGENT_ENV_FILE` 指定启动环境文件；启动时检测进程环境与 env 文件同名键漂移并发出仅含键名的告警；Docker entrypoint 同步纳入自定义 env 文件的属主修复与可写自检。
- 定时推送新增 `AGENT_PUSH_GENERATION_TIMEOUT`（默认 60 秒）并登记 Web 设置项。
- LLM Provider 持久化 `default_active`，`/model reset` 保持旧有默认 Provider 语义；Provider 列表统一 active 置顶且 standby 保持相对顺序。
- 搜索源表单随所选格式展示默认端点，明确 StepFun 普通 key 使用 `/v1/search`、`step_plan` key 使用 `/step_plan/v1/search`。
- 新增独立 PERF workflow 与 `perf/history.jsonl` 趋势记录，并补充 QQ adapter 生产入口测试。

### 变更

- 测试默认不再加载开发/部署 `.env`，在 pytest 收集前清理应用环境、隔离每进程临时状态目录并强化 PG 守卫。
- PERF 测试迁移到 `perf/test_perf.py`，默认 `pytest` 不再收集；ruff 检查范围覆盖 `perf/`。
- Web 设置页对 `.env` 缺失或符号链接提示可操作中文说明；补齐 NAS/Docker 的 `yunbot.env`、`env_file` 重建与网关来源 IP 文档。

### 修复

- 修复 MCP sampling 完成后未释放预算预占的问题。
- 修复 `run_action` 取消后子进程组未回收，以及非零退出码空输出反馈不完整的问题。
- 修复关闭防抖仍绕过同会话串行锁、停机 flush 未等待执行中回合的问题。
- 修复 JSONL 备份跨表快照不一致，以及 SQL/JSONL 恢复失败可能部分提交的问题。
- 修复定时推送 LLM 临时失败或空响应误停用任务并泄漏预算预占的问题。
- 修复人格改前备份写入失败残留截断文件、挤占轮转份数的问题。
- 修复迁移 CLI 在未获得 advisory lock 时误报修复成功的问题。
- 修复 LLM Providers 切换主备后列表未按 active/standby 排序的问题。
- 合并重复测试、替换 Web 备份超时固定等待，并补充 embedding 真正超时重试耗尽断言。

## [2.2.2] - 2026-12-28

### 新增

- 工作台新增快捷搜索：支持配置项与页面模糊检索、中文输入法组合输入与路径提示，点击结果跳转并自动打开对应配置项。
- 模型与检索页的 Provider 编辑抽屉支持「获取模型ID」，获取后以单选列表直接填入模型字段；支持已存 Provider 复用服务端密钥，以及新增 Provider 使用当前表单端点与 API key。
- 配置搜索支持中文输入法组合输入、全角/大小写归一化、多词与模糊匹配，并在结果中显示配置路径；支持通过 `?key=` 直达配置项。
- 配置区新增独立「高级」菜单（06），移除「系统与高级」折叠组并重排菜单编号 01-12；`/settings/advanced` 直接进入高级配置。
- 新增消息通道管理命令 `/webunlock`（superuser，medium 写命令），用于清除 Web 登录失败/锁定计数并恢复网页登录；已同步帮助菜单与文档。
- 新增 `/2fa on` / `/2fa off`（superuser 私聊），用于开启或关闭 Web 写面登录 2FA；开关状态保存到 `data/state/web-2fa.json`（0600，默认开启）。
- `AGENT_WEB_LOGIN_FAIL_COUNT` 环境变量可关闭 Web 登录失败计数与锁定（默认开启）。
- `AGENT_WEB_ALLOW_CIDRS` 支持 IP 通配符（如 `192.168.*.*`、`10.*`），并与现有 IP/CIDR 混用；可信代理与 SSRF 放行段仍只接受严格 IP/CIDR。

### 变更

- 设置页配置项改为依次显现，簇容器背景透明，标题与配置项分别入场。
- 经典墨绿主题登录页使用专属文案与阶段标识，去掉工程图纸/工程网格表述。

### 修复

- 修复新版 Web 控制台设置页搜索框使用中文输入法时拼音重复/乱序的问题（#192）。
- 修复配置搜索在中文、全角字符与多词查询下匹配不准确的问题。
- 修复首次进入或刷新页面时，加载态消失后内容先完整显示再重播渐显动画，以及局部 DOM 更新导致整页动画重放的问题。

## [2.2.1] - 2026-12-27

### 新增

- Web 控制台新增「工程图纸」默认主题与「经典墨绿」备案主题，可在登录页、顶栏与移动端抽屉切换并本地记忆；旧版 `/agent-web/` 同步主题切换。
- 新版登录、验证 loader、修改密码页加入旋转方框、准星、刻度尺、尺寸标线与工程图框等几何/CAD 装饰；内嵌项目字体「屏显臻宋」。
- 旧版 Web 入口页与页头新增切换到新版 `/agent-beta/` 的入口；新版所有页面与配置功能簇菜单加入逐块入场动效。

### 变更

- 新版两套主题统一沿用工程图纸布局、尺寸与元素坐标；经典墨绿仅保留配色、圆角与柔和动效，并隐藏 CAD 标线。
- Web 访问 token 改为首次登录初始密码，登录后强制改为新的访问密码（12 位以上）；新增 `POST /agent-web/api/account/password`，改密后旧会话失效。
- 登录与改密文案统一为「访问密码」，旧版同步改密弹窗与表单校验。

### 修复

- 修复持久警告提示或按钮刷新状态被误判为整页加载、导致配置菜单页入场动效不触发的问题。
- 修复经典墨绿在减少动效模式下隐藏标尺时的可见性过渡残留。

## [2.2.0] - 2026-12-27

### 变更

- 重构 Web Beta 控制台，加强设置、MCP、备份和日志相关管理接口的校验。

### 修复

- 恢复旧版模型提供商配置的编辑功能，修复定时任务并发更新与终态投递问题。
- 固定一次性提醒表单测试的时钟，避免预设日期过期导致 CI 失败。

## [2.1.1] - 2026-12-26

### 新增

- **飞书出站队列**：按会话串行发送、跨会话并行；`FEISHU_OUTBOX_QUEUE_MAX_PENDING` 控制上限（默认 64，含发送中与排队任务），满时在调用引擎前跳过；停机 drain 超时只取消并记账 `uncertain`，不重发。
- **飞书持久化事件去重**：以应用/事件类型/事件 ID 唯一键记录在途与完成状态，默认 SQLite 保存 24 小时、最多 10000 条；重启后仍能拦截重复事件，存储不可用时丢弃当前事件而非重复执行。
- **飞书处理中状态**：`FEISHU_PRESENCE=1` 时对授权回合添加 `TERMINATING` 表情，正常结束、异常、超时或取消均尝试清理；发送失败或短超时降级，不影响回复。

## [2.1.0] - 2026-12-26

### 新增

- **飞书适配配置**：新增 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_SUPERUSERS`、`FEISHU_ALLOWED_GROUPS` 与 `FEISHU_BLOCKED_USERS`，用于启用飞书自建应用长连接、私聊超管放行、群白名单与黑名单；凭据只写本机 `.env`，Web 设置页对 App Secret 只写不回显。
- **飞书群聊对齐 QQ**：飞书白名单群接入 `agentcore.groupstats` 数据管线，支持群内 `/发言榜`、`/词云`（无需 @ 机器人）与 `my_group_review` 个人点评；沿用窗口、冷却、数据门槛、周缓存、事实围栏与预算硬闸门，只评价当前会话用户。
- **飞书图片渲染**：`render_text_image` / `render_pivot_image` 对飞书开放，文字卡与数据透视表走飞书图片出站通道；渲染失败降级文本，`uncertain` 不重发。QQ handler 保留，同名技能按平台分发。
- **技能平台分发**：`SkillRegistry` 支持 `platforms` 与 `platform_handlers`，同名技能可显式跨平台合并；`merge_platforms` 对描述、schema、权限、只读标记、群成员可见性、级别与会话范围执行一致性校验，漂移时 fail-closed。

### 变更

- **群统计跨平台口径**：统计白名单默认取 `ALLOWED_GROUPS ∪ FEISHU_ALLOWED_GROUPS`，可用 `AGENT_GROUP_STATS_ALLOWED_GROUPS` 收窄；统计黑名单支持 QQ 号与 `feishu:<open_id>`，词云参数 QQ/飞书共用，自动周报推送仍仅 QQ。
- **共享渲染闸门**：图片渲染并发与总超时闸门提取到 `agentcore.render.gate`，QQ 旧导入路径保持兼容；总超时覆盖排队，执行结束前不释放槽位。

### 修复

- **非 trusted cron 工具面统一**：单群、单私聊、同群多目标、纯私聊多目标、群/私混合与多群目标均保留 public low 只读工具（如 `search_web` / `search_multi`），不再因目标组合退化成空工具列表；群目标同时允许显式 `group_member_allowed=True` 的 public low 工具（如 `render_text_image`）。非白名单群仍不可用，写/执行、medium/high、`permission=private/superuser/restricted` 与普通群聊 `sessions=private` 技能仍隐藏；cron 私聊目标的 handler 级别固定 low。
- **群友个人点评恢复**：`my_group_review` 在聊天白名单群内对普通成员可见并可调用，非白名单群与普通用户私聊仍不可见；schema 仍无 `user_id` 参数，只能评价当前会话用户自己，冷却、发言门槛、周缓存、卡片发送与不确定结果不重发边界不变。
- **词云文本降级过滤**：飞书词云图片渲染失败后的文本 fallback 复用已过滤词表，不再显示高频虚词。

## [2.0.7] - 2026-12-25

### 变更

- **全局「说话方式」约束**：system prompt 静态段新增「说话方式」块（位于人格/工作流之后、群聊/私聊块与动态时间锚点之前，保持 prompt cache 前缀），要求先接话、去掉客服开场白与客服收尾、不复述问题、不重复固定起手词、口语直接有主见（二选一直接选、不两边打圆场、不迎合改口）、少用「不是……而是……」对仗套壳与总结腔；闲聊吐槽不堆 Markdown、不急着给方案；不确定直说不编造；长期记忆/摘要/知识库只作内部参考，不主动提来源或泄露内部字段。块首声明不改变人格设定、以人格设定为准，对所有现有人格生效。
- **出厂默认人格去客服化**：`assistant.md` 从「通用 AI 助手 / 有问必答 / 条理清晰」重写为口语自然、有判断和好恶、像聊得来的朋友的默认人格，保留 skill 工作流入口；仅首启或缺文件时播种，已有运行时 `data/personas/assistant.md` 不会自动覆盖，需手动编辑或通过 Web 人格页保存新版。

## [2.0.6] - 2026-12-24

### 新增

- **Home Assistant 实体发现与筛选分页**：`ha_state` / `ha_capabilities` 支持 `query` / `device_class` / `area` 过滤与 `limit` / `offset` 分页；读取并缓存区域、设备、实体注册表，支持别名、分词、粘连查询与拼写容错，隐藏实体降权；无筛选时返回 domain 摘要，结果按记录截断并给出下一步查询提示；注册表不可用时回退 `entity_id` / `friendly_name` 匹配。
- **Home Assistant 跨集成重复实体去重**：`ha_state` 列表/查询与 `ha_capabilities` 基于物理设备稳定标识与能力合并不同集成平台（如 `xiaomi_home` 与 `xiaomi_miot`）的重叠实体，保留独有实体；`AGENT_HA_PLATFORM_PRIORITY` 指定首选平台并支持不可用回退，数值冲突保留来源与另一平台值；不同 MAC 不合并，注册表不可用时报错回退。
- **工具循环步数预算提示**：默认 `agent.max_iterations` 从 8 提高到 20；剩余不超过 3 步时提示模型优先完成写操作；交互轮次步数耗尽后的收尾回答附带可见提示，并说明如何继续或调整上限。

### 修复

- **数据透视表分组精度**：`build_pivot` 的行列维改用精确原始值分组，展示格式不再合并不同数值（如 `1.000001` / `1.000002`、极小值归零）、数值与同文本字符串或空值/空白；展示输出保持既定格式。
- **群管理动作与确认安全**：`qq_group_*` 改用标准 OneBot v11 动作（`set_group_ban` / `set_group_kick` 等）并补齐 `group_id`；拒绝前导零/0 QQ 号；敏感动作改为向管理员私聊发送一次性短码、要求管理员本人在同群回复 `确认群管理 <码>` 才执行，模型不能自行确认或重放；群管理调用结果不确定返回 `uncertain:` 并接入引擎禁重试；兼容真实 `Bot.call_api` 返回值与 `ActionFailed` 分类。
- **图片/文件发送不确定结果防重复**：`IMAGE_UNCERTAIN:` / `IMAGE_PARTIAL:` / `FILE_UNCERTAIN:` / `FILE_PARTIAL:` 接入引擎 `uncertain_skills` 熔断并撤销工具 schema，结果未知或部分成功不再重试；多目标图片全部确定失败时保留文本降级表格，部分成功或结果不确定时不误附完整降级表格。
- **图片渲染资源与隐私**：共享渲染闸门的总超时包含信号量排队，执行超时/取消时槽位保持到后台线程结束再释放，避免普通成员可用渲染累积无界线程；图片渲染参数在日志和持久化工具历史中仅记录规模/字段计数/长度，不再记录标题、单元格或正文原文；长文本降级表格优先截断表格并保留截断标注与标题提示。
- **模型输出预算与设置**：`LLM_MAX_TOKENS` 未配置默认不向 OpenAI 兼容上游发送旧默认 1024，Anthropic 保底 8192，空正文 + `length` 自适应提高重试预算（4096–32768）；支持 Web 清空恢复未配置，显式值限定正整数（0 非法），YAML `agent.max_iterations` 默认值同步为 20；工具循环收尾请求沿用自适应 `retry_max_tokens`。
- **预算、提示与归因**：缓存用量仅在 `cache_creation_input_tokens` 上报时也记录写入与已上报请求计数；强制联网未完成且剩余步数较低时不再注入诱导写工具的预算提示，低 `max_iterations` 不提前注入步数提示；无人值守/定时任务中途或收尾预算拦截时返回空结果不外泄系统原因，交互轮次收尾预算拦截返回真实预算原因而非误报步数上限；uncertain 技能结果日志不记 `ok`。
- **OneBot 鉴权旧键兼容**：新版 `ONEBOT_V11_*` 为空字符串或空白而旧键有值时回落旧键并告警，仅在非空新键存在时优先采用新键；鉴权回归测试子进程在导入 bot 前禁用 `load_dotenv`，不读取开发者真实 `.env`。
- **Home Assistant 去重/查询健壮性与性能**：多探头设备能力键纳入实体名称避免误合并；过滤 `unknown`/占位 stable 标识并检查 MAC 冲突；`ha_capabilities` 截断按完整记录优先保留实体与动作摘要、分页 offset 持续前进；并行拉取注册表并共用总 deadline、缓存并发请求合并与 token/权限上下文隔离；查询增加字符上界预过滤和候选上限、规范化空查询不匹配全部实体；offset schema 声明上限且显式 0 正常参与分页；无候选建议遵循 `device_class` / `area` 范围。
- **文档与权限口径**：同步 `.env` 键数（225）与 YAML 标量数（36），扩展测试守卫防止文档计数漂移；修正 CHANGELOG 中 QQ 命令权限及 high 档描述，明确仅 `/2fa`、`/skill` 保留私聊限制。

## [2.0.5] - 2026-12-24

### 新增

- **缓存命中统计与用量展示开关**：用量账本新增缓存读/写/总输入 token 与已上报请求计数；`/usage` 在供应商上报缓存字段时显示命中率，未上报时不显示，预算与成本口径不变。Web 设置新增两个默认开启、保存即生效的开关：`AGENT_USAGE_SHOW_ROUTES` 隐藏 `/usage` 的“今日按路由”章节，`AGENT_USAGE_SHOW_CRON` 隐藏 `/status` 的定时任务摘要行。
- **群成员管理工具**：新增 `qq_group_mute`（1–30 天）、`qq_group_unmute`、`qq_group_kick`、`qq_group_ban`、`qq_group_unban` 与两段式确认 `qq_group_confirm`；确认码 180 秒有效、一次性使用，绑定 bot/群/操作者/动作/目标。仅 SUPERUSERS 在 `ALLOWED_GROUPS` 群内且 medium 及以上可用，禁止操作 bot 自身或超级管理员；单次调用、8 秒超时，无法确认的结果返回 `uncertain` 不重试；结构化审计仅保存动作、状态与标识符，不保存昵称或正文。

### 修复

- **管理 QQ 命令权限回归默认级别**：`/2fa`、`/export`、`/openclaw`、`/skill`、`/skill install`、`/skill uninstall` 的 QQ 命令门禁由 `high` 调整为 `medium`，在默认 `AGENT_PERMISSION_LEVEL=medium` 下恢复可用；其中 `/2fa`、`/skill` 继续限定 superuser 私聊，其余四项在 superuser 私聊或 `ALLOWED_GROUPS` 白名单群内 medium 档可用。未放宽普通群成员、superuser 身份与群白名单门禁，不改变 Agent 工具权限。

## [2.0.4] - 2026-12-24

### 新增

- **数据透视表图片 skill**：新增 public `render_pivot_image`，输入原始表格与透视配置（`row_fields` 1–2 个、可选 `column_field`、1–3 个 `sum/avg/count/min/max` 指标），输出透视表 + 可选折线/柱状/饼图 PNG（固定 900px 宽、高 ≤4000px、PNG ≤5MB、渲染 10s 超时）；与 `render_text_image` 共享渲染并发闸门和投递纪律（多目标只渲染一次、`IMAGE_UNCERTAIN` 不重发、撤销目标跳过并记回执）；渲染失败/无字体/发送确定失败降级文本表格；输入校验与聚合在 `agentcore/pivot.py`，纯绘制在 `agentcore/render/`，不读文件、不联网、不执行公式/HTML/JS。

### 变更

- **图片渲染技能对普通群员开放**：新增技能注册元数据 `group_member_allowed`（默认 `False`，fail-closed）；`render_text_image` 与 `render_pivot_image` 显式启用后，`ALLOWED_GROUPS` 白名单群内的普通数字成员可见并可调用。仍受群白名单、low handler 级别与输入/渲染上限约束，保持 `read_only=False` 不参与并行；不开放私聊、非白名单群或 `__cron_multi_group__` 伪群。

### 修复

- **OneBot 鉴权环境变量键名**：统一改为 NoneBot 实际读取的 `ONEBOT_V11_ACCESS_TOKEN` / `ONEBOT_V11_SECRET`；旧键 `ONEBOT_ONEV11_*` 启动期兼容映射并打印 WARNING，新旧键并存时非空新键优先；同步模板、文档与部署检查，补充真实反向 WebSocket 鉴权回归测试。
- **模型输出预算默认与自适应重试**：未配置 `LLM_MAX_TOKENS` 时 OpenAI 兼容请求不再发送旧默认 1024（交由模型/服务端决定），Anthropic Messages 必填保底 8192；未配置时推理模型不会仅因 1024 预算耗尽思维链而返回空正文。tool-loop 遇到空正文且 `finish_reason=length` 时自适应提高下一次重试预算（至少 4096、上限 32768），并记录生效 `max_tokens` 来源与 reasoning token 数；`LLM_MAX_TOKENS` 仍可显式设置正整数覆盖。

### 文档

- **绿联 NAS 首次部署排障**：补充 `config.yaml` 缺失时被 Docker 建成目录、导致 bot 挂载报 `not a directory` 的故障说明、修复命令与 `deploy.py docker` 预检；补充国内网络下可选 GHCR / Docker Hub 加速镜像及 `docker save` / `docker load` 兜底步骤，默认官方镜像地址不变。

## [2.0.3] - 2026-12-23

### 修复

- **自更新回滚账本判定**：仅当更新前、回滚前都明确未配置数据库（空账本 `()`）时允许自动回滚；账本被清空/丢失变为 `()`、或提前读取失败时一律拒绝并保留当前代码，避免旧版本撞上未知 schema。
- **写工具不确定结果禁重放**：非只读技能 handler 返回 `None` 或抛异常时标记 `uncertain:`，复用引擎本轮熔断，禁止后续步骤再次执行同名副作用工具；离线评测 `handler-none-and-exception-never-replay` 从 XFAIL 转为通过。
- **日志测试门禁恢复**：模拟 loguru 缺失改为 `sys.modules` 注入，不再替换全局 `builtins.__import__`，避免 pytest 生成失败报告时崩溃退出。
- **Home Assistant WebSocket 总时限**：认证、订阅与命令等待改为整轮统一 deadline；命令已发出后超时标记结果不确定，避免重复执行。

## [2.0.2] - 2026-12-23

### 新增

- **Home Assistant API 完善**：在 `ha_state` / `ha_control` 之外新增 `ha_capabilities`（实体能力与服务发现）、`ha_history`（详细状态历史）、`ha_logbook`（事件记录）与 `ha_statistics`（长期统计，通过本地 WebSocket 获取）；历史/日志限单实体、31 天，统计限单实体、366 天。`ha_control` 支持按 domain/action 白名单的 `data` 参数（亮度等类型、范围、枚举校验），覆盖更多设备域，仍无任意 service/template/fire_event 调用面；敏感域（含 scene）继续两段确认。所有工具仍限管理员，设备输出过不可信围栏。

### 变更

- **Home Assistant 移除实体登记表**：删除 `AGENT_HA_ENTITIES`，`ha_*` 只需 `AGENT_HA_BASE_URL` + `AGENT_HA_TOKEN` 即可启用；合法 `entity_id` 均可查询，`ha_control` 继续受 domain/action、参数字段白名单与敏感域两段确认约束。该调整扩大了对 HA 令牌可访问实体范围，仅管理员可用。

### 修复

- **向量维度默认与 HNSW 上限**：默认维度从 2048 降为 1024（`DEFAULT_DIM`、`PgMemoryStore` 兜底、`scripts/migrate.py`、`.env.example`、Web 设置默认值与占位符），与生产使用的 bge-m3 一致，且落在 pgvector hnsw/ivfflat 对 `vector` 列的 **2000 维上限**内；`client.py` 里「与 facts 表 vector(2048) 一致」的过期注释已改（列维度以运行期探测为准）。`schema_repair` 建 HNSW 前先读该表 `embedding` 列的实际维度，超过 2000 维不再发 DDL，改为跳过并告警「维度超上限」（结果新增 `hnsw_skipped`，仍计入 `hnsw_failed`）；真正建失败时告警带上异常类型与消息，不再一律归因「pgvector 太老」。**升级注意**：本地 hash 模式下已建出 `vector(2048)` 列的部署，升级后运行期维度 1024 与列不匹配（默认只 ERROR 不迁移），需显式 `AGENT_MIGRATE_VECTOR=1` 迁移（会清空 facts/kb_chunks）或显式保留 `EMBEDDING_DIM=2048`（那样仍无 HNSW 索引）。
- **embedding 上游间歇 400 与事实漏记**：非鉴权/非配置的 4xx 不再一律归因「请检查 EMBEDDING_MODEL / EMBEDDING_BASE_URL」——401/403 提示 `EMBEDDING_API_KEY`、404 保留模型名/地址指引并立即失败，其余 4xx（如上游对合法请求间歇返回 `400 / code 20015`）在批量路径按既有退避预算有界重试、交互路径（召回/事实抽取）仍快速失败，失败日志只记各条输入长度、不记正文。embedding 失败或返回条数不符时，已抽取的事实不再静默丢弃：先以「无向量」落库（`facts.embedding IS NULL`，向量召回排除），下次触发事实抽取前补嵌向量（`_backfill_pending_facts`；存储新增 `list_pending_facts` / `set_fact_embedding`，内存与 PG 双实现）。实测来源：2026-12-14 与 2026-12-22 两次合法短句被上游间歇性 400 拒绝（328 轮对话中 2 次），旧行为会丢掉该轮事实并误报配置错误。
- **QQ 空间图片发送**：`qq_zone_send` 增加可选 `images`，只接受工作区 `media/` 直属图片文件的相对路径（最多 3 张、单张 20 MiB），拒绝 URL、绝对路径、路径穿越、符号链接与非图片；读成 `base64://` 交给 SnowLuma 自动上传（兼容两端独立容器），默认仍仅自己可见，写操作不重试。
- **Home Assistant 控制安全边界**：`ha_control` 对 POST 超时、连接错误、5xx、2xx 非 JSON 与空 2xx 响应标记为结果不确定，引擎对非只读技能本轮禁重试；确认码不再进入日志或持久化会话历史（仅当前轮模型上下文可用），确认码签发/消费/拒绝留审计。`ha_capabilities` 改为先输出可执行动作摘要、仅为实际出现的可控 domain 请求 service；`ha_state` 支持 domain 过滤并返回实体总数/截断提示。
- **超管群聊权限放开**：superuser 在 `ALLOWED_GROUPS` 白名单群内，agent 技能、handler 可见级别与 QQ 命令统一按 `AGENT_PERMISSION_LEVEL` 的真实级别放行；`high` 档可在群内使用 high 写/执行技能（如 `run_shell`、`run_command`），`low` 档仍纯只读。群白名单与身份门禁不变；普通群成员默认仍限制为 public low 只读（仅显式 `group_member_allowed=True` 的工具例外），不能借全局 high 获得写/执行能力。群聊仍不是 trusted 提示通道；`/2fa`（滚动码）与 `/skill`（任意技能安装）继续限定 superuser 私聊。
- **cron 管理降为 medium**：`/cron` 命令与 `cron_job_add/update/cancel` 技能改为要求 `medium` 而非 `high`，superuser 在默认 medium 档即可在私聊或白名单群管理定时任务；`cron_job_list` 保持 low 只读，`/openclaw` 仍为 high。
- **多目标 cron 工具面回归**：恢复非 trusted 的群/私混合目标 cron 对 public low 只读技能（`search_web`、`search_multi`、`render_text_image` 等）的可见性，避免请求被过滤成空工具列表后模型输出 DSML 伪调用、强制联网任务被抑制投递；写/执行、medium/high 与 private 技能仍严格隐藏。

## [2.0.1] - 2026-12-22

### 安全

- **项目浏览默认收紧**：`repo_tree` / `repo_read` 默认只公开代码与文档模块，其它顶层目录需 `AGENT_REPO_READ_ALLOW` 显式放行；`.aws/.config/secrets/private/backups` 等秘密目录与已知秘密文件无条件拒绝，allow 不可覆盖。
- **网页抓取 DNS pinning**：`fetch_url` 每跳校验全部解析地址后把 TCP 连接钉到已校验 IP，保留 Host/SNI、禁用环境代理，重定向逐跳复查，消除校验后重新解析的 DNS rebinding 窗口。
- **不可信内容围栏收口**：QQ 空间消息、`skill_config_list/get` 返回的第三方 prompt 配置均进入统一不可信围栏；`skill_config_*` 不加入 trusted 本地直通表。
- **生产库绝对隔离**：`AGENTS.md` 明确禁止连接/访问/修改生产库，禁止对生产库执行 SQL、迁移、备份恢复或 `docker exec`，禁止经生产配置/`.env` 获取 DSN 后间接访问；测试只允许独立 scratch/test 数据库，自动发现容器逻辑不得选中生产容器。仅用户在当前会话明确要求获取数据时，可在限定范围、只读方式并再次确认后例外。

### 修复

- **停机与健康收口**：同进程双 shutdown hook 共享绝对预算与报告；非法报告路径不再阻断清理，unlimited 诊断不向 scheduler 传 `timeout=None`；心跳采样/DB 探测有界，PG 降级显式标记 `db_configured/db_mode`。
- **在线更新可靠性**：`/update` 传播健康稳定窗口、动态等待新进程/回滚回执，watcher 继续等待 `rolling_back` 终态；无数据库部署可安全自动回滚；每日 runner 注入更新标记，不可比较 migration 不再伪装成待迁移，`skipped` 不再清空既有告警。
- **引用与消息流水线**：嵌套引用保留纯媒体与内层合并转发，并增加单轮节点/耗时预算；群文件归属按 `(self_id, file_id)` 隔离，多 bot 相同 file_id 不再互相误判。
- **公开只读契约**：`current_model`、`doc_list/doc_read` 与 guest prompt 显式声明只读，普通白名单群成员可见；prompt 技能 handler 正确等待协程。
- **记忆星云**：用户标签增至 8 位并按共位坐标配对，标签碰撞不再吞星；用户核心确定性 Top 512 上屏并保留真实总数；详情请求增加序号与 AbortController 竞态保护。
- **存储与迁移契约**：内存 `reset_chat_count` 与 PG 对齐，未知用户不再创建零值行；vector 维度未对齐但未授权破坏性迁移时单独回报 `vector_skipped` 并非零退出。
- **测试隔离**：PG backup/restore 测试仅使用宿主机工具或显式 `YUNBOT_TEST_PG_CONTAINER` 指定的 scratch 容器，不再由通用候选列表自动选择已有容器。

## [2.0.0] - 2026-12-21

### 新增

- **NoneBot 消息管理**：新增自身消息撤回、当前白名单群普通成员消息撤回、群文件列举/获取/下载；撤回绑定当前 self_id、当前会话与当前群，跨群 file_id 硬拒绝，下载复用 SSRF/DNS pinning 与大小/超时限制。
- **SnowLuma QQ 空间**：接入 `qq_zone_probe`、`qq_zone_list`、`qq_zone_send`、`qq_zone_delete`；发送仅支持纯文字，默认仅自己可见，写操作超时/断连不重试，未确认成功不得声称已发布。
- **自身消息台账**：只记录成功投递且拿到数字 message_id 的文本/图片/转发/群文件/Sink，有界容量与 TTL，不记录正文；`file_id` 永不冒充 `message_id`。新增用户面配置 `AGENT_SELF_MESSAGE_CAPACITY`（默认 `2048` 条）与 `AGENT_SELF_MESSAGE_TTL`（默认 `600` 秒），可在 Web 设置或 `.env` 中调整。

### 安全

- **群聊低权限开放**：`SUPERUSERS` 保留完整管理权限；普通群成员在 `ALLOWED_GROUPS` 群内可进入 agent，仅获得 public low 只读技能与 low 只读 QQ 命令。普通用户私聊、非白名单群仍不可用，黑名单静默；非 trusted cron 伪身份不能借此获得任何技能。
- **三级门禁恢复**：superuser 私聊按 `AGENT_PERMISSION_LEVEL`；群内 low 纯只读、medium 执行、high 只读且 high 专属写技能不开放；registry、handler 与入口 ACL 三层复核。
- **授权不可穿透**：user/group grant 与 `AGENT_GROUP_EXTRA_SKILLS` 只能加开 public low/只读能力，不能获得 superuser 身份或绕过群白名单；`SUPERUSERS=*` 全链 fail-closed。
- **可信定时任务加固**：trusted cron 每轮重验 owner 仍在超级管理员集合；私聊多目标不再把空群号误判为群聊；自然语言成长/删除确认入口复用统一动作门禁。

### 修复

- **项目浏览默认收紧**：`repo_tree` / `repo_read` 默认只公开代码与文档模块，其它顶层目录需 `AGENT_REPO_READ_ALLOW` 显式放行；`.aws/.config/secrets/private/backups` 等秘密目录与已知秘密文件无条件拒绝，allow 不可覆盖。
- **网页抓取 DNS pinning**：`fetch_url` 每跳校验全部解析地址后把 TCP 连接钉到已校验 IP，保留 Host/SNI、禁用环境代理，重定向逐跳复查，消除校验后重新解析的 DNS rebinding 窗口。
- **停机与健康收口**：同进程双 shutdown hook 共享绝对预算与报告；非法报告路径不再阻断清理，unlimited 诊断不向 scheduler 传 `timeout=None`；心跳采样/DB 探测有界，PG 降级显式标记 `db_configured/db_mode`。
- **引用与更新可靠性**：嵌套引用保留纯媒体与内层合并转发，并增加全轮节点/耗时预算；更新回执动态等待、`rolling_back` 终态可回执、无数据库部署可安全回滚，runner 不再把不可比较 migration 伪装成待迁移。
- **公开只读契约**：`current_model`、`doc_list/doc_read` 与 guest prompt 显式声明只读，普通白名单群成员可见；QQ 空间结果进入不可信围栏。
- **负数消息 ID**：QQ 合法的负数 `message_id` 不再被 `isdigit()` 误拒，自身撤回台账与群成员撤回均支持。
- **SnowLuma 群文件兼容**：标准 `get_group_file_list` 返回 unknown action 时回退 `get_group_root_files`，并兼容 `file_name/file_size` 字段；网络不确定结果不自动重试。
- **词云滚动 7 天窗口**：`/词云` 与每周自动周报中的词云改为统计今天及之前 6 天，不再固定在自然周；发言榜仍保持「上周 / 本周」口径，Web 群统计的上周 + 本周并排视图不变。
- **在线更新健康门禁**：`/update` 不再从 boot marker 写入时刻直接计算连续健康稳定窗，而是先容忍启动阶段尚未产生健康样本（默认 30s 宽限期），再从首次成功探测开始计时；健康探测改用固定超时，慢探测不再被末段剩余时间压缩成 `TimeoutExpired`。
- **迁移账本查询**：修复 `_schema_versions()` 生成源码分号后定义 `async def` 的语法错误，使其能真实读回 `schema_migrations` 版本；查询失败仍保持 fail-closed，避免健康更新被误判后无法安全自动回滚。

## [1.9.7] - 2026-12-19

### 安全

- **记忆删除与迁移加固**：`/memory forget` / `/memory clear` 继续严格限制在本人作用域，补齐分页、一次性确认码、TTL、per-user 锁与不记录正文/QQ 号的审计；向量维度迁移只有在模型真实维度已证实时才允许执行破坏性 TRUNCATE + ALTER，探测失败或回落到配置值时拒绝清表，避免误毁长期记忆。

### 修复

- **嵌套引用解析**：引用消息中再引用时，最多递归展开 3 层，保留每层发送者与正文；深度超限、重复 ID 或成环时停止，所有引用内容仍作为不可信数据放入隔离围栏，不再让模型只能看到「别人的总结」而猜不到原始上下文。

### 优化

- **记忆星云改造为第一人称宇宙**：摄像机即飞船（无船体/尾焰/航迹），深空背景与 HUD 读数、拖动转向、滚轮平滑缩放、WASD 推进/平移、悬停锁定环；点击星体在星体旁打开 HUD 详情，窄屏回退为底部折叠详情；支持 `prefers-reduced-motion` 与「重置视角」。
- **记忆页去除知识库展示**：仅保留长期事实、用户记忆核心（每用户一颗锚定该用户事实簇的星体）与会话时间轨道；知识库存储、检索、接口及聚合字段保留兼容，但记忆页不渲染其图例/统计/星体/连线。
- **行星系视觉**：去除成员到簇核的归属连线，簇改为「中心恒星 + 同心轨道卫星」布局；天区星系进一步分散，每颗恒星最多 5 颗卫星（总数仍保留在计数与详情中），恒星与卫星保持 10% 边缘羽化；鼠标拖动改为拖动背景（方向与视角相反）。
- **用户记忆详情与抽样**：新增 `user` 详情类型（人格、关系成长、聊天计数、事实/会话聚合计数），用不可逆哈希 token 定位且不暴露 QQ；长期事实上屏改为每用户 ≤40、全局 ≤3000 的确定性抽样并保留真实总数；聚合面只含计数与存在标志，零正文/零 embedding。
- **更新成功回执**：改为 `✅ 已升级成 x.x.x 版本（提交哈希）`，版本取自合并后新代码的 `pyproject.toml`；旧状态缺版本时保留通用回执兜底。

### 重构

- **Web 管理页资源拆分**：将原单文件的 CSS/JS 按职责拆分为 `web_page_parts` 模块，继续内联输出且页面行为保持一致。

## [1.9.6] - 2026-12-16

### 新增

- **健康心跳与本地探测**：插件周期写入 0600 `data/state/health.json`，覆盖 OneBot 连接、Web 挂载、DB、scheduler 与停机标记；`scripts/health_check.py` 校验心跳新鲜度、PID 归属、SHA 与组件状态，并独立复核 DB。新增 `AGENT_HEALTH_INTERVAL`（默认 5s）与 `AGENT_HEALTH_MAX_AGE`（默认 15s）配置。
- **更新 runner 影子模式**：新增 `scripts/update_runner.py` 与 systemd service/timer 模板，每日低峰只读检查 `main`、GitHub Checks、工作树与 migration，不合并、不同步依赖、不重启；状态与通知分别写 `update-runner.json` / `update-runner-notice.json`（0600）。

### 修复

- **停机总预算**：所有 flush/drain/aclose 改为共享绝对 monotonic deadline，默认总预算 60s 并为最后关闭预留 10s；单步超时后继续后续步骤，避免四段各等 30s 超过 systemd 90s 停机超时。新增 `AGENT_SHUTDOWN_BUDGET`（默认 60s）与 `AGENT_SHUTDOWN_REPORT`（可写 0600 JSON 报告文件）配置。
- **更新健康门禁**：`/update` 重启后除等待新 boot marker，还要求健康连续稳定 30s；健康失败且无法安全回滚时记为 `unhealthy`，不再误报普通 `failed`。新增 `AGENT_UPDATE_HEALTH_STABLE_SEC`（默认 30s）配置。
- **unit 停机基线**：`deploy.py` 渲染的 systemd unit 显式设置 `TimeoutStopUSec=90s`，与内部 60s 总预算 + 10s 关闭预留对齐。

### 文档

- 补充健康心跳、更新 runner、停机预算与恢复演练标准流程的运维说明。

### 重构
- Web 管理页 CSS/JS 按职责拆分为 Python 资源模块，继续内联输出且页面内容保持一致。
- 管理命令按职责拆分为领域模块，保留兼容 facade 和原 matcher 注册顺序。
- nudge 配置/持久化与时间/文本策略拆分为独立模块，保留既有 service 与调用接口。

## [1.9.5] - 2026-12-15

### 新增

- **会话 Markdown 导出**：超级管理员私聊或白名单群发送 `/export`（别名 `/导出`），把命令所在会话中本人最近最多 5000 条用户/机器人对话导出为 Markdown 文件；按 Asia/Shanghai 标注时间与角色，不包含 system/tool 消息、其它会话或长期事实。复用现有文件发送链路，结果不确定时不重复发送。

### 修复

- **提醒夜间时段解析**：修复「夜里3点」被当成下午 15:00。`夜里` 不再参与「12 点时段映射」；`夜里/半夜/凌晨3点` 保持 03:00，`晚上3点` 仍为 15:00，`夜里12点` 仍为次日 00:00。

### 工程

- **CI 使用错位时区**：全量测试固定使用 `Pacific/Midway`，与 Asia/Shanghai 日键口径错位，让跨午夜相关的日期窗口问题在每次 CI 中暴露，而非只在特定时段复现。

## [1.9.4] - 2026-12-15

### 修复

- **Web 行操作菜单被轮询自动关闭**：模型页等配置项右侧的「⋯」菜单展开后，只要 3–5 秒不点击，就会被 5 秒轮询的整体重渲染（`renderModelView` 重写 `innerHTML`）连同展开态一起替换掉而自动收起；重渲染落在 mousedown/mouseup 之间时还会吞掉这次点击。现在行操作菜单展开期间轮询跳过本次刷新，切换视图时主动收起菜单，避免隐藏面板的残留展开态让轮询永久跳过。

### 界面

- **行操作菜单样式重做**：触发器改为 40px 圆形图标钮（窄屏 44px），展开态反色；菜单加宽并限制最大高度、超长可滚动；菜单项平铺整行、悬停瞬时反色；删除项用警示色标注并在悬停时整行变红；淡入动画尊重 `prefers-reduced-motion`。

## [1.9.3] - 2026-12-15

### 重构

- **Web 管理端模块化**：将原 8542 行的 `plugins/qq_agent_adapter/web.py` 拆分为静态页面、共享状态、数据装配与按域路由模块；`web.py` 收敛为安全内核、兼容门面与 `mount_web` 装配入口，代码从 8542 行降到约 774 行。
- **行为零变化**：37 条路由、鉴权豁免、确认令牌/会话/TOTP 流程与页面字节保持不变；路由通过门面运行时回查保留现有 monkeypatch 语义。

## [1.9.2] - 2026-12-14

### 修复

- **群聊引用聊天记录显示为空**：不再用合并转发子消息的 `group_id` 做会话归属校验。子节点群号是聊天记录的原始来源群，NapCat 还会写成内部硬编码占位值 `284840486`（NapCatQQ#1788）；此前顶层无归属字段时退回子节点校验，会把合法引用整条拒绝，模型只看到「引用了一条消息，但其中没有可读取的文字或图片」。现在只校验响应顶层的载体归属（`get_msg` 顶层字段或当前事件所在会话），转发正文仍按不可信数据进围栏。

## [1.9.1] - 2026-12-14

### 文档

- **评审流程精简**：`review/REVIEW-WORKFLOW.md` 正文重写为无历史注记版本，修正「评审不改受版本控制文件」与评审产物本身的矛盾，写明子代理/Workflow 两种分线编排与归档闸的真实检查项；报告索引与修复索引改为一目一行的短结论，文件体积从 94 KB 降到 25 KB。
- **消除重复规范**：`docs/GENERAL-GUIDELINES.md` §4 不再维护评审流程副本，改为通用原则摘要并链接唯一事实源；同时移除文档头部易漂移的行数与测试计数快照。

### 修复

- **归档门禁覆盖缺口**：`scripts/check_review_docs.py` 把 `INSTRUCTION-*.md`、`PR<N>-disposition.md` 纳入索引登记与散落检查，索引登记要求同目录 Markdown 链接（仅正文提及不再算数），并补 3 条回归用例。

## [1.9.0] - 2026-12-14

### 新增

- **第三方 SKILL.md 一键安装**：超级管理员私聊发送 `/skill <URL>` 即可安装单个 prompt 型 SKILL.md，默认仅管理员私聊；支持 `--public`、`--private`、显式 `--group` 调整范围，`/skill <名称>` 查看或修改范围，`/skill rm <名称>` 卸载。
- **安装安全边界**：只解析 frontmatter 的 `name` / `description` 与 Markdown 正文，不执行脚本、不安装依赖、不解压目录；忽略来源文件自封权限。下载复用逐跳 SSRF 校验与 DNS pinning，临时文件自动清理，落盘 YAML 为 0600。
- **防覆盖与原子写入**：按解析后的技能名查重，拒绝静默覆盖本地同名技能；安装改同目录临时文件 + fsync + 原子替换，热加载失败回滚。

### 修复

- **旧技能子命令冲突**：`/skill catalog/install/uninstall/info/list` 优先级提高到新市场入口之上，保留既有命令语义。

## [1.8.2] - 2026-12-14

### 修复

- **定时资讯任务静默失败**：修复群聊＋私聊多目标 cron 使用混合 where 轴哨兵时，公开技能被一并过滤、导致请求不携带任何工具声明；模型只能输出 DSML 伪工具调用，被强制联网保护判定为空产出而不投递。现在公开技能（含 `search_web`、`search_multi`、`render_text_image`）继续可见，private 技能仍只按显式白名单放行。

## [1.8.1] - 2026-12-14

### 修复

- **MCP 安全边界**：Web 测试/保存/删除统一先确认后执行，凭据护栏覆盖常见敏感头且空值不再被当作新凭据；stdio 测试默认拒绝，显式 `allow_stdio_test: true` 才进入确认。远端 tool/schema 元数据按不可信数据转义，不再直接进入提示词；只读免确认改为管理员显式名单 `AGENT_MCP_READ_ONLY_TOOLS=server:tool,server:*`（默认空，fail-closed），不采信 `readOnlyHint`。分页增加页数/条目/cursor 上限，配置写入口读锁与并发冲突校验，token 在工具历史/日志中脱敏，sampling 受并发预算约束。
- **凭据与配置**：Web 不允许单独更换 TTS 端点（需 SSH 成对修改端点与独立 key）；2FA secret 文件拒绝指向 `.env`/YAML/数据库且运行时拒绝符号链接，损坏回落不再覆盖配置。MCP 保存确认绑定预览时配置，防止并发写覆盖。
- **记忆与出站可靠性**：归档数据库瞬时失败不再回退并推进水位；蒸馏首跑无法取得最新消息时暂停；超长消息分段完整送入摘要；HTTP 5xx/应用层失败按不确定送达处理，避免降级重发造成双发；聊天 LLM 并发预算改为原子预占。
- **定时任务多目标投递**：媒体与文本真实回执逐目标汇总，部分失败/不确定不再误报成功或整轮重跑；运行中撤目标会复核，已发送回执保留；修复多目标群权限轴、搜索分类误判、一次性任务被旧执行误停用。
- **TTS 与渲染资源**：配额预留/释放移出事件循环并支持取消回滚；跨日冷却与用户容量有界；SILK 解码按 PCM 上限分块拒绝；Markdown 未闭合 wiki 链接不再触发平方级回溯；斜体文本选择真实 italic 字面；出站 history 容量有界。
- **部署与备份**：U 盘冷备纳入默认/自定义 MCP 配置，人格路径与运行时一致；自更新回滚仅覆盖代码/依赖，数据库迁移前进时拒绝自动 reset 旧代码；systemd 支持外置 `AGENT_CONFIG` 父目录写入；修复容器入口循环与 compose 重复挂载。
- **依赖安全**：`opentelemetry-api` 下限提升至 `1.45.2`（GHSA-mf5v-w3w3-f6cg），由 `uv lock` 重新生成锁定版本。

## [1.8.0] - 2026-12-13

### 新增

- **`/usage` 用量报告单图**：统计表在上、近 7 天趋势折线图在下，合并成一张图发送——对话 token（实线）对比 embedding token（虚线）、对话请求对比 embedding 请求。表与图统一左右网格、标题字号与面板内边距。趋势图绘制失败只保留统计表，不影响命令回复。
- **渲染图字号可调**：新增 `AGENT_RENDER_FONT_SCALE`（Web「设置 → 出站与长回复 → 图片字号」），文字卡片、表格与 `/help` 菜单图支持 1.0 标准 / 1.25 大 / 1.5 特大（重启生效）；只放大字号与间距，不放大画布宽度。

### 文档

- **智能体指令机械化与交叉验证**：根 `AGENTS.md` 从 54 KB 精简到 3.5 KB，可执行规则移入测试、lint 与 CI；完成 18 组 Step-5 盲法消融，确认额外前置文本未稳定优于最小指令。

## [1.7.1] - 2026-12-11

### 新增

- **总览用量趋势图**：首屏「当前模型 / 协议端」数据带下方并排展示两张自绘 SVG 折线图——对话 token（实线）对比 embedding token（虚线）、对话请求对比 embedding 请求；支持近 7 / 15 天切换，窄屏自动上下堆叠。后端新增 `CostBudget.daily_series()`，缺失日期补 0、跨月可读、损坏月份跳过，一次取 15 天供前端切换。

### 修复

- **移动端行操作撑爆右侧**：模型 Providers、联网搜索源、MCP Servers、人格与备份历史里的「设为主 / 测试 / 编辑 / 上下移 / 删除」等按钮收进右侧 `⋯` 菜单；桌面贴右展开，窄屏菜单项全宽，点击外部或 Escape 收起。

## [1.7.0] - 2026-12-11

### 新增

- **Web 移动端布局**：≤640px 下导航改单行横滑吸顶、表格卡片化、设置行纵向块、弹窗全屏（`100dvh`，头尾 sticky，底部按钮全宽）、输入框 16px 防 iOS 聚焦缩放、可点目标 ≥44px、`viewport-fit=cover` 与安全区内边距、星云详情改可折叠底部区。
- **设置全部可写**：213 个 `.env` 键 + 36 个 `config.yaml` 标量项全部可在「设置」页编辑（原先仅 125 + 30）；legacy 模型键不再返回 409，改为可写并在确认框提示已迁移。

### 变更

- **设置写面护栏**：危险键（73 个，`settings_spec._DANGER`）保存前展示影响说明；`AGENT_WEB_ALLOW_CIDRS` 新值必须含当前访问 IP（否则 400 `guard_current_ip_required`）；`DATABASE_URL` 写前先测连通（否则 400 `guard_database_unreachable`）；`SUPERUSERS` 拒绝 `*` 与空值；`AGENT_PERMISSION_LEVEL` 仅 low/medium/high；`AGENT_WEB_TOKEN` 至少 16 位；URL / 结构路径 / CIDR / ACL CSV 各有格式校验。改坏写面只能经 SSH 改回 `.env` 并重启。
- **凭据只写不回显**：21 个 secret 键现在显示键名、说明与是否已设置，值永不回显；编辑用密码框，留空 = 不修改，「清除此值」二次确认后写空串；审计只记键名与动作。
- **设置页信息架构**：行状态统一为 可写 / 待重启 / 危险 / 已迁移；新增「待重启」提示条、仅已设置/未设置过滤、簇导航计数。

### 修复

- **弹窗取消**：编辑框「取消」改为单击即关并丢弃（原先需 2.5 秒内点两次）；ESC 脏检查与两段确认行为不变。

## [1.6.1] - 2026-12-11

### 修复

- **发布文档**：补齐 1.6.0 新增的 16 个 `AGENT_TTS_*` 配置项，修复 main/tag 的 M16 发布漏记 CI 检查；功能代码无变化。

## [1.6.0] - 2026-12-10

### 新增

- **TTS 云 MVP 与独立语音页**：新增 provider 无关的 `text_to_speech` 技能与「语音」Web 标签；默认关闭，私聊仅超管、群聊独立白名单，支持 SILK_V3 语音投递、限额、临时文件清理；TTS 入参正文在工具历史与日志中替换为长度/SHA-256 摘要，状态摘要不回端点或凭据（不代表模型上下文中的原文被删除）。语音页复用现有设置 schema 与两段确认写入。
- **自动语音概率与 QQ 命令**：普通聊天回复可按 0–100% 概率自动改发语音；superuser 可通过 `/tts on|off|N`（兼容 `温度 N` / `temp N`）即时修改并持久化。显式 TTS 与自动语音按轮次去重；确定失败回落文字，结果不确定时不补发、不重发，并以 `TTS_SEND_UNCERTAIN` WARNING 显式标记发送失败。
- **TTS 配置项**：新增 `AGENT_TTS_ENABLED`、`AGENT_TTS_MODEL`、`AGENT_TTS_VOICE`、`AGENT_TTS_BASE_URL`、`AGENT_TTS_API_KEY`、`AGENT_TTS_ALLOWED_GROUPS`、`AGENT_TTS_VOICE_PROBABILITY`、`AGENT_TTS_MAX_CHARS`、`AGENT_TTS_ACCOUNT_COOLDOWN`、`AGENT_TTS_USER_COOLDOWN`、`AGENT_TTS_GROUP_DAILY_CHARS`、`AGENT_TTS_GLOBAL_DAILY_CHARS`、`AGENT_TTS_PROVIDER_TIMEOUT`、`AGENT_TTS_DEADLINE`、`AGENT_TTS_MAX_AUDIO_MB`、`AGENT_TTS_USAGE_FILE`。

## [1.5.0] - 2026-12-09

### 新增

- **Markdown / Obsidian 文字卡片渲染**：`render_text_image` 支持粗体、斜体、粗斜体、删除线、高亮、行内代码、链接、wiki 链接、标签、无序/有序/任务列表、引用、代码围栏、Obsidian callout 与分隔线；YAML frontmatter 与 `%%注释%%` 不渲染，`![[图片]]` 只显示文件名占位、不读取本地文件，HTML 不执行。表格仍走 `render_table_png`，原有字数与画布高度限制不变。
- **MCP Web 配置页**：`/agent-web` 新增「MCP」标签，支持 server 列表、连接状态、新增/编辑/删除与测试连接；凭据只写不回显，保存走两段确认、审计和改前备份，重启后生效。

### 安全

- Markdown 渲染只做纯文本绘制，不联网、不加载本地图片、不执行 HTML；仍受 6000 字软上限、12000 字硬上限与 4000px 画布高度约束。

## [1.4.0] - 2026-12-09

### 新增

- **聊天内 MCP 配置**：超级管理员私聊可直接新增、修改、删除、启停 HTTP/SSE MCP server，支持 token/header 只写不回显、URL 内网风险提示、写操作二次确认与保存后热重载；配置为空时也能在聊天内添加第一个 server。stdio 不在聊天内开放，仍走服务器终端配置。
- **聊天内提示词 Skill 配置**：超级管理员私聊可创建、修改、删除 prompt 型 YAML 技能，支持名称/长度校验、内置工具同名保护、写盘失败回滚与热加载；tool 型 Python 技能仍要求 SSH/人工审核。
- **配置管理技能**：新增 `mcp_config_*` 与 `skill_config_*` 共 11 个 superuser-only 技能，写操作统一二次确认并记录审计。

### 优化

- **回复路径**：query embedding 与事实抽取改为并发，事实抽取增加纯符号预筛；摘要水位已追上时跳过空区间查询，单条摘要输入截断到 1000 字。
- **群统计**：jieba 分词移出事件循环，collector 加锁保护 flush；群记录复用 forward id，减少重复 segment 扫描。
- **Web**：群统计聚合与 KB 计数增加 60s 缓存，统计页轮询降频；预算账本按文件签名复用解析结果。
- **图片管线**：最多 3 张图片并发预取，按原顺序处理并保持原异常语义。

### 安全

- MCP/Skill 配置技能仅 SUPERUSERS 私聊可用，cron/unattended 不可见；MCP 配置写操作沿用 ConfirmationGate，摘要不显示 token/header 值。
- MCP URL 继续使用 SSRF/内网校验提示；stdio 编辑在聊天内拒绝，避免把任意命令执行入口开放给聊天内容。

## [1.3.0] - 2026-12-09

### 新增

- **通用 MCP 客户端**：支持 Streamable HTTP / SSE / stdio 多 server，动态注册 `mcp_<server>_<tool>`；覆盖 tools、resources、prompts、completions、资源订阅，以及 sampling、roots、elicitation 回调。
- **MCP 安全交互**：仅超级管理员私聊/群聊可用，除本地显式只读名单外每次远端调用按 user+chat 自然语言确认（不采信服务端只读 hint）；cron/unattended 拒绝，MCP 返回统一围栏，读调用可重试、写调用结果不确定绝不重发。
- **长正文与二进制引用**：新增一次性草稿句柄与工作区文件引用，长正文/base64 不进入工具参数、历史和日志；超长结果与图片/音频落工作区并返回路径。
- **配置与文档**：新增 `data/state/mcp-servers.json`（0600）与 `AGENT_MCP_CONFIG_FILE`，提供配置示例和 `docs/features-mcp.md`；首版不含 OAuth 与 Web 管理面板。

## [1.2.2] - 2026-12-09

### 修复

- **定时任务智能联网**：agent_turn 先识别显式离线/联网指令，再区分纯已有文件投递与搜集、整理、生成信息后投递，最后按外部时效信息选择 `required / off / auto`，并把分类理由注入 prompt。强制搜索只接受内置 `search_web` / `search_multi` 的有效字符串结果，同名 prompt 桩、coroutine、空占位、关闭、未配置、超时、全源失败或零结果均不算成功；搜索成功后立即放行同批后续副作用，搜索前副作用仍被阻止。搜索失败或熔断不投递但闭合会话历史，未知工具仍按既有阈值熔断。

## [1.2.1] - 2026-12-08

### 修复

- **不可信内容围栏**：破折号归一整为 Unicode `Pd` 全类别，并覆盖片假名长音符、数学减号与方框绘图横线族；文件名/URL 等元数据短字段统一折叠连串，阻止整行或行中围栏 lookalike 穿透。
- **群聊搜索**：`search_web` / `search_multi` 显式声明 `guest=True`，恢复 1.2.0 起被 `install()` 收窄误伤的群聊可见性与执行。
- **消息与文档边界**：标准 OneBot 转发响应缺少顶层群号时改校验子消息群号；文档清理只在真实删除成功时计数；下载 `.part` 增加 `O_NOFOLLOW`；群上下文 TTL 拒绝 `inf/-inf/nan`；curl 非法端口返回明确拒绝；IDN 域名 DNS pin 统一 IDNA key。
- **登录与自更新**：可信代理下从右往左解析 XFF，非法跳 fail-closed，登录失败桶键数有上限；`/update` 的 CI/Checks 查询支持分页，并在 gh 缺失或 API 不可达时给出可操作说明。
- **调度与归档**：`半夜12点` 修正为次日 00:00，`半夜3点` 保持 03:00；`drain(timeout=0)` 明确为不限时；归档切词期间取消 flush 的恢复路径补回归；cron `state.json` 损坏时明确应修 JSON 而非删除。
- **沙箱与运维**：`.git` 符号链接/越界 gitdir 指针拒绝；Git 执行守卫补 `gpg.program`/`log.showSignature`；`WorkspaceFS.list` 不跟随符号链接、不泄漏目标大小；calc 超大结果返回明确错误；fake-IP 默认严格首次拒绝时告警；`/reboot` 在更新锁状态不可确认时仍允许自愈并记录无互锁保护；不可读备份保留策略新增汇总告警。
- **日志与出站**：转发/文件/逐块异常日志遵守 `AGENT_LOG_CONTENT`；`split_message` 单段与多段统一裁掉首尾空行。
- **主备切换与历史工具结果**：provider 链降级/恢复通知按进入请求时的实际服务快照取模型名，不再误报 `.env` 旧值或链次模型（`fd3d058` 补入发版说明）；历史 tool content 仅接受字符串与合法文本块数组，非法形状连同对应 tool_call 一起丢弃，避免 Python repr 与孤儿调用。
- **Web 与部署**：设置/provider/search 动态动作统一事件委托，动态 ID 先转义，移除可拼接动态 onclick 的面；部署占位识别补 `CHANGE_ME`、`<...>` 与裸域名。

### 变更

- 新增 `/update` CI 门禁逃生门：systemd unit 可注入 `AGENT_UPDATE_SKIP_CI_CHECK=1`（不写入 `.env`），跳过时在 `data/logs/update.log` 留痕；默认仍 fail-closed。
- 发版流程文档修正：release 分支先合 main，再在 main 上创建 annotated tag 并显式 push，避免 `--follow-tags` 推不出实际 tag。
- AGENTS 测试计数改为引用 BACKLOG 的机器生成块，由 `check_review_docs.py --check-stats` 实跑核对，不再手抄第二份数字。

## [1.2.0] - 2026-12-07

### 新增

- **最小配置模板**：新增 `.env.minimal.example`，只保留 6 个核心键（LLM 三件套、
  `SUPERUSERS`、`ALLOWED_GROUPS`、协议端 token）；`python scripts/deploy.py env`
  默认用它生成 `.env`，`--full` 仍用全量 `.env.example`。新部署不必在 196 个键里
  找必需项。程序加载逻辑不变，已有 `.env` 不受影响。

- **文档读取（PDF / 纯文本）**：收到文件消息即下载到 `workspace/files/`（默认 7 天
  TTL + 500MB 总大小最旧淘汰），模型按需调用 `doc_list` / `doc_read` 读取；支持私聊、
  群聊「先发文件、再 @ 总结」、引用/转发里的文件段尽力解析；长文档本地压缩后一次
  汇总，可按页码读原文；扫描件/加密/超页数明确回执。新增 `AGENT_DOC_*` 配置。
- **配置与命令**：新增 `AGENT_DOC_ENABLED`、`AGENT_DOC_MAX_MB`、`AGENT_DOC_MAX_PAGES`、
  `AGENT_DOC_KEEP_DAYS`、`AGENT_DOC_QUOTA_MB`、`AGENT_DOC_GROUP_DAILY`、`AGENT_DOC_RECENT`、
  `AGENT_DOC_MAX_CHARS`、`AGENT_DOC_DIR`、`AGENT_DOC_QUOTA`、
  `AGENT_WEB_TRUSTED_PROXIES`；最小模板明确 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、
  `SUPERUSERS`、`ALLOWED_GROUPS`、`ONEBOT_ONEV11_ACCESS_TOKEN`。

### 变更

- **`AGENT_FETCH_ALLOW_RANGES` 默认值收紧为空**（该键 v1.1.1 已有，不是新增）：不再默认
  放行 `198.18.0.0/15`（Clash 等透明代理的 fake-IP 段，可能被公网通配域名解析利用）。
  依赖 fake-IP 的部署需显式填写该段并评估代理转发到内网的风险。
- 群聊文件消息（未被 @）现在会登记到文档缓存，供随后 @ 时读取；未带意图词时不会
  注入文档提示，避免无关文件占用上下文。

### 修复

- **日志隐私**：文件日志目录收紧为 `0700`，当前与轮转文件收紧为 `0600`；词云丢弃词日志
  也遵守 `AGENT_LOG_CONTENT`。
- **群统计与归档**：空缓冲仍执行保留期清理；个人周报使用本人小时直方图，本周点评每次
  刷新；周报空 ACL 按 fail-closed 处理；归档增强切词卸载到线程；长消息保存完整原文词频，
  重算不再只统计截断的 2000 字；flush 不再误删 await 期间新到消息的去重状态。
- **渲染与文档**：字体逐码点覆盖缓存改为有界 LRU；修正设置簇/凭据数、容器运行期目录与
  `data/ssh`、默认字体、文档读取配额等过期说明。
- **停机与归档边界**：scheduler 取消在途 stats/archive flush 时按提交边界恢复批次；
  message_id 跨 flush 复用加后缀保留；长正文词频缓冲增加单条/总字节上限与告警。
- **渲染细节**：代码围栏内的表格不再被摘取；概览主机名使用动态字体回落并按同字体测宽。
- **备份口径**：明确每日 pg_dump/JSONL 排除四张群统计表，群统计与原文归档需另行备份。
- **全量评审安全修复**：封堵 curl glob/fake-IP SSRF、`extract(dest=".git")` 覆盖 Git 配置后
  `git diff` 执行任意命令（解压目标与**每个最终路径**复用 `_assert_writable`；Git 守卫补齐
  section 尾注释解析、`core.attributesFile` 扫描与父目录 symlink 绕行）、Git 父仓库逃逸、
  文档 sidecar 路径穿越与 DNS rebinding、备份 XSS/prune 误删、日志与凭据泄漏；补齐
  Unicode/控制字符围栏、跨用户文档名/群名片注入、legacy tool 历史重放与坏 tool_calls 防御。
- **全量评审可靠性修复**：文档 ACL/TTL/配额与原子登记、文本发送三态、Debouncer 热切换、
  引用转发会话归属校验、`/reset` 清摘要、蒸馏水位与原子入库、embedding 维度 fail-closed、
  调度 drain 与一次性任务重试、镜像备份原子复制、归档流式恢复、`/update` 自更新新增
  上游 CI/Checks 门禁（查 `gh api …/check-runs`，查询失败或未全绿即拒绝更新）。
- **部署与可观测性**：systemd 默认非 root 且允许 Web 写 `.env`/`config.yaml`；可信代理清单独立于
  客户端准入 CIDR；TOTP/日志/备份权限收紧；CI Actions 与基础镜像固定 digest。

## [1.1.1] - 2026-12-06

### 修复

- **文字卡片表格**：补齐无 Markdown 分隔行的管道表格识别，混合标题与内嵌表格样式，压缩键值表；宽表按正文宽度直接排版，避免整图缩放后字号不可读。
- **历史窗口**：关闭滚动摘要时保持旧 20 条窗口，不再放大到 200 条；超范围有限时间戳不再使整轮回复崩溃。
- **恢复演练**：校验运行时期望向量维度与 `repair_schema` 的跳过/唯一索引结果，避免误报“自愈 OK”。
- **词云渲染**：修正品牌栏坐标系，避免底部词被二次下移裁切。
- **升级兼容**：USB/镜像备份默认路径改为相对脚本定位；`PG_CONTAINER` 模板留空以自动探测新旧容器，数据库容器自保护同时覆盖两个已知默认名；`scratch_db.py drop --legacy --yes` 可显式清理改名前的旧临时库。
- **边界与渲染**：拒绝 `systemd-cgtop --machine` 的 GNU 长选项缩写；停用提醒不再出现在编辑列表；人格 tombstone 损坏时拒绝播种/保存；转义管道不再误判列数，含数字的双空格散文不再误判为表格。
- **CI**：ARM64 原生门禁补齐覆盖率与 BACKLOG 计数核对。

### 测试

- 评审回归测试加固：stdout 阻塞超时用例可捕获旧同步实现；文件发送测试隔离 `NAPCAT_HTTP_URL`。

### 验证

默认套件 4108 passed / 83 skipped；PG 全新空库 4206 passed / 9 skipped；
ruff、format、pyright、RUN_PERF、`check_review_docs.py` 与 `uv lock --check` 均通过。

## [1.1.0] - 2026-12-05

### 新增

- **机器人图片署名**：复用 `AGENT_BOT_NICKNAME`，在发言榜、词云、周报、概览、表格、文字卡片与帮助图左上角显示自定义名字；动态字体回落与超长截断，文字卡片内嵌表格不重复水印。

### 变更

- **项目品牌与技术标识统一**：YunBot 1.1.0 为正式稳定版；Python 包名、仓库地址、Docker 镜像、systemd unit 与备份文件前缀统一使用 `yunbot`。
- **旧标识兼容期**：既有部署可继续使用 `agent-demo` / `agent_demo` 标识及旧备份，升级不要求立即迁移；新部署统一使用 `yunbot`。`PG_CONTAINER` 留空时自动探测 `yunbot-db-1` / `agent-demo-db-1`，旧项目名部署无需改配置。旧标识的移除时间将在后续版本提前公告。

## [1.0.11] - 2026-12-02

### 新增

- **ARM64 原生 CI 验证**：每次 push / PR 在 GitHub `ubuntu-24.04-arm` Runner 上运行完整测试（含 PostgreSQL 契约）、静态检查、导入冒烟与 ARM64 Docker 镜像验证；ARM32 暂不支持。
- **点歌架构说明修正**：`silk-python 0.2.9` 已提供 Linux aarch64 与 macOS arm64 wheel，移除“仅 x86_64”的过期描述。

### 变更

- 项目显示名调整为 **YunBot**；仓库、Python 包、Docker 镜像、备份前缀与 systemd 等技术标识保持不变，全面改名另行规划。

### 修复

- **文字卡片表格对齐**：`render_text_image` 自动识别 Markdown 与连续空格分隔的纯文本表格，按固定列宽渲染；修复数值对比图被正文逐字换行后列错位、表头与数据脱节的问题。

### 验证

默认套件 4053 passed / 83 skipped；带 `TEST_DATABASE_URL` 4151 passed / 9 skipped；
ruff、format、pyright、actionlint、`check_review_docs.py` 与 `uv lock --check` 均通过。
ARM64 原生 CI 工作流已在前置提交通过，本发布提交由 release CI 再验。

## [1.0.10] - 2026-12-01

自 `1.0.9` 以来的用户可见变更：

### 新增

- **web「定时」标签页**：cron 任务与提醒的图形化管理（名称/频率/内容/路由/trusted），
  写 `jobs.json` 热加载，保存、启停、删除、试跑均走两段确认 + 审计；trusted 任务到点以 owner
  的权限身份执行（`permission_identity` 仅在 handler 调用期间生效）。
- **只读内存/swap 归因**：`system_status` 增加 swap 设备概览与 top swap 进程，
  `proc_detail` 支持 `sort=rss|swap`；`run_command` 只读运维面增加
  `pidstat`/`pmap` 专属校验（`-e` 执行面与 rc 文件写面均拒绝）。

### 修复

- **表情/文件不再被判空消息**：纯表情消息此前被判「空消息」直接忽略；机器人自己
  发出的文件消息（回声）现在按登记簿识别并过滤，不再进 LLM 轮次。
- **`/cron` 与 `/openclaw` 先剥命令前缀再解析**：带唤醒词前缀（如 `@bot /cron on`）
  的命令此前解析失败回落列表。
- **help 菜单重新分组**：superuser-only 命令归入「管理（管理员）」节，普通用户照菜单
  打不再被拒。
- **人格首启装配修复**：装配改走 `load_manager()`，支持 `PERSONAS_DIR` 覆盖；播种改为
  0600 临时文件原子替换，目录不可写时降级不阻断启动。
- **历史时间边界**：新增 `agent.history_max_age_hours`（默认 72h），超龄原文在预算裁剪前
  移除；关闭滚动摘要时仍生效，非有限时间戳不再崩轮。
- **出站语义短段**：空行作为消息边界，纯语义短段最多 6 段逐条发送；重打包保留段落分隔。
- **恢复演练脚本**：新增 `scripts/drill_restore.py`；容器 restore 超时不再回显密码，
  URL query 密码打码，stdout 阻塞纳入超时，源库跳过排除大表计数，空表维度与
  migrate/repair 纳入校验。
- **定时页试跑**：`/api/cron/run` 补两段确认；once/trusted 提示不再互相短路，
  一次性任务文案改为“成功投递后停用（不删除）”；提醒收紧为启用态且不支持 trusted。
- **出站悬空账本拆分**：recent 保持 500 行有界窗口，uncertain 独立追加、通知成功后销账，
  面板直接读取完整悬空账，不再受 recent 扫描窗口限制。
- **出厂人格持久删除**：删除写入 tombstone，重启播种不再补回；重新保存同名人格会清除 tombstone。

> 上轮评审遗留项（含交叉复核 XM-1~XM-5）的去向见 `BACKLOG.md`，不在此重复展开。

### 验证

默认套件 4047 passed / 83 skipped；带 `TEST_DATABASE_URL` 4145 passed / 9 skipped；
ruff check、format check、pyright 与 `check_review_docs.py` 均通过；RUN_PERF 9 passed。

## [1.0.9] - 2026-11-05

自 `1.0.8` 以来一条线：`REVIEW-6867995..e079b8d` 评审（含第二轮交叉复核）的
**8 项修复**。交叉复核推翻了第一轮「loguru 桥接无问题」的结论，并把一条 L 升格为 M。

### 修复

- **push 空内容两出口不归还预算预占**：prompt 型任务撞预算硬闸（或无模板兜底）
  被跳过时，`reserve()` 预占的那一格不归还——目标当日打扰预算被空耗。
- **tool 结果存库即存围栏版**：检索/远端回显类工具结果此前的**围栏只加在当轮
  prompt**，落库的是原文，下一轮历史重放时以未围栏形态进 prompt。改为落库与当轮
  同源（围栏版），围栏来源说明按工具族区分（外部检索/远端主机回显/本地运维回显/
  社区 wiki 正文）。
- **一次性 cron 任务跑成即停用落盘**（`deleteAfterRun` 执行侧落地）：存量一次性
  任务明年同一时刻会静默复燃（`deleteAfterRun` 从来只有字段没有消费点）。现在跑成
  即停用落盘，失败/uncertain 仍保留重试。
- **`/update` 三处收紧**：① 重启目标归属校验按**路径边界**（`.bak`/版本后缀的残留
  目录不再被误采信）；② 回滚备份对非 UTF-8 运行态文件不再静默失效，且 diff 基点改
  HEAD（staged 改动也进备份）、失败必留痕；③ `/reboot` 在不可逆动作前复查更新互锁，
  更新窗口内自动放弃重启。
- **悬空投递销账精确化**：启动通知只销「通知过的那批」——`peek` 到 `drop` 窗口内
  新落账的悬空投递保留待下次认账，不再被无通知删除。
- **kb source_id 写入侧与 PG 同口径归一** + 围栏两名单的结构断言（防「往直通名单
  加工具却忘加围栏表」——A4 丢失事故的镜像形态）。

### 文档

- CHANGELOG 发布漏记门禁的段正文裁到段边界（不再被历史段污染）；上轮销账文档勘误。
- 归档 `review/REVIEW-6867995..e079b8d.md`（第一轮）+ `REVIEW-6867995..e079b8d-cross.md`
  （第二轮交叉复核）+ `review/FIX-6867995..e079b8d.md`。

### 已知待修（下一批）

交叉复核标了三项「下版前修」：**XM-1** loguru 桥接在真实 `bot.py` 启动顺序下不成立
（sink 被 nonebot import 的 `logger.remove()` 清掉，「框架日志进 agent.log」的声称
全形态落空，其修复还会激活 `AGENT_LOG_CONTENT=0` 泄漏）；**XM-2** 外层 `wait_for`
恒定先命中，`[echo]` 超时分支不可达（FIX §3 表第 2 行声称失真）；**XM-3** `/update`
并发覆写账目导致回执误导+丢失。

### 验证

默认套件 3915 passed / 82 skipped；带 `TEST_DATABASE_URL` 4012 passed / 9 skipped；
ruff 双绿；pyright 0 errors；`import bot` 冒烟通过；`check_review_docs --check-stats`
通过。

## [1.0.8] - 2026-11-04

自 `1.0.7` 以来一条线：修一个**上线两个月没人发现**的线上存量 bug——定时推送
（agent_turn）在 PostgreSQL 部署下从来没成功过一次。

### 修复

- **cron 会话键被当成存储侧 id（线上事故）**：`session_override`（`cron:<job_id>`）
  是**会话键**，`engine.run` 却把它直接当 session_id 传给下游；PG store 的
  `append_message` 要 `int(session_id)` → `ValueError: invalid literal for int()`，
  整轮 agent_turn 失败。表现为「每日备忘录推送」每天到点崩一次、`lastStatus=failed`，
  从没投递成功过（journald 实测 11-03 14:32 首发、11-04 14:30 复现）。
  **InMemory 的键即 id，所以 dev/测试全绿；PG 一跑就炸**——双实现裂缝，且原有
  覆盖只有 InMemory + 一条源码字符串断言，PG 路径零覆盖。
  - engine：override 走 `resolve_session(override, group_id)` 落成/复用 sessions
    行，再把返回的整数 id 传给下游（隔离语义不变，群目标额外保留 group 关联）；
  - PG store 写路径 fail-loud：新增 `_wid()`（读路径 `_sid` 静默回空是合理降级，
    写路径静默丢一条 append/save_fact 会把调用方 bug 藏起来），`append_message` ×2、
    `save_fact`、`save_session_summary` 四处裸 `int()` 全换，报错改为指向契约本身。

### 验证

默认套件 3894 passed / 80 skipped；带 `TEST_DATABASE_URL` 3989 passed / 9 skipped；
ruff 双绿；pyright 0 errors；`import bot` 冒烟通过。回归含「engine 只能传
resolve_session 的返回值」（store 无关）+ PG 侧「cron 键落行 / 写路径拒未解析键」，
变异复核双向转红。
## [1.0.7] - 2026-11-04

自 `1.0.6` 以来一条线：`REVIEW-a9a28cf..6867995` 评审 **P1 七组**修复
（M1/M5/M8/M9/M10/M13/M15/M16/M19），无新增功能面。

### 修复

- **user_mode 部署的 `/update` 不再白拉代码**（M1）：`main_pid()` 改为 system
  总线优先、user 总线兜底（`deploy.py --user` 的 unit 装在用户管理器里），并按
  `/proc/<pid>/cmdline` 校验 PID 确实属于**本 checkout** 的 `bot.py`——同机残留的
  同名 unit 不再会被误发 SIGTERM。该探测移进 `preflight`、在 `git fetch` **之前**：
  原来它只由 `_restart_and_wait` 在拉完代码、同步完依赖之后才暴露，user_mode 下等于
  「白拉代码 + 白同步两遍依赖再滚回去」。
- **回滚不再静默丢弃运行态改动**（M5）：`data/` 与 `agentcore/personas/` 下**已跟踪**
  的修改（手工改过的示例技能、出厂人格模板）是 `blocking_dirty` 刻意放过的，但会被
  回滚的 `reset --hard` 一并丢弃。现在 `_rollback` 在 reset **之前**把它们落到
  `data/backups/update-rollback/<时间戳>-<prev12>/`（可 `git apply` 的 patch + 文件
  原文副本；patch 应用不上时至少能手工拷回——`runtime.patch` 经实测存在 `git apply`
  失败形态，原文副本是最终兜底，见 BACKLOG §6.20 XM-5）；未跟踪文件不受 `reset --hard` 影响故不备份。
- **trusted 通道的围栏也过打散**（M8）：引用/合并转发在超级管理员私聊里手拼的围栏
  **不过** `neutralize_fence_lookalikes`——被引文本嵌一行「----- 引用消息结束 -----」
  即可提前闭合围栏，把后续内容以裸姿态甩出（AGENTS §4 的全局不变量，与通道是否
  可信无关）。同时措辞收回「遵照其中要求执行」（免除设防 ≠ 代为承诺执行）、归属从
  「来自管理员{X}」改为「管理员引用了 {X} 的消息」（X 是**被引消息的原发送者**）。
- **jobs.json 读-改-写互斥**（M9）：`save()` 是全量写，两个并发轮次各 load 到 N 条、
  各改自己的、先后 save，先落盘的条目被后者整体覆盖丢失（备份里找得回，当场无告警）。
  `jobs.py` 新增按路径分键的 `write_lock()`，技能面（`cron_job_add`/`cancel`）与
  `/cron` 命令面（add/del/on/off）和 OpenClaw 导入六个临界区全部包上。
- **记忆星云 kb 抽样簇排序键改数值序**（M10）：InMemory 侧 `sorted(...)` 是字符串序
  （"10" < "2"），PG 侧 `ORDER BY source_id` 是整数列数值序，预算紧张时两实现给不同源
  配额 → 抽样出的 chunk 集合不同（生产 71 个源必然落入分歧区）。契约测试补 12 源 +
  紧张预算的排序断言（此前只建 1 个源，永远测不出）。
- **打扰预算并发不再超发**（M13）：三个闸门原来都是「投递前 check → await 投递 →
  送达后 record」，两步之间隔着整个 `await`（agent_turn 还隔着整轮 LLM 调用）；
  push/nudge/agent_turn 是三个独立 interval job、同一事件循环并发，同一目标多路同时
  到点时两边都看到 `spent=limit-1` → 双双放行 → 超限 1。改为 `reserve()`：判定与
  计数收进同一把锁，失败/uncertain 归还，预占同样落盘（重启不吐额度）。

### 文档

- **CHANGELOG 1.0.5 补记 6 组漏记的用户可见变更**（M16，同型第三次复发）：
  `/update` 全链、cron 自然语言 + trusted、superuser 可信通道（**信任边界变化**）、
  记忆星云主体、长期事实时间衰减（**排序行为变化**）、cron 装配接线断裂修复。
- **补录 PR #17（`1301348`）评审轮的声称核对**（M15/M19）：该轮自述「六路子代理
  评审」却无报告/无 FIX/未入索引，其 commit message 经核对有 3 组 5 项声称面 >
  落码面。见 [`review/FIX-pr17-claims-20261104.md`](review/FIX-pr17-claims-20261104.md)。
- `scripts/check_review_docs.py` 新增**发布漏记**检查（M16 类）：最新一个版本的
  CHANGELOG 段必须提到该版本新增的用户面 env 键（`.env.example` 新增且进
  `settings_spec.ENV_SPECS`）与新增命令；CI 的 checkout 随之改 `fetch-depth: 0`
  （浅克隆没有 tag，这道门禁只会跳过）。

### 验证

全量 3892 passed / 78 skipped（默认）、3985 passed / 9 skipped（带
`TEST_DATABASE_URL`）；ruff 双绿；pyright 0 errors；`import bot` 冒烟通过；
`check_review_docs --check-stats` 通过。逐项变异复核见
[`review/FIX-a9a28cf..6867995.md`](review/FIX-a9a28cf..6867995.md) 的 P1 段。

## [1.0.6] - 2026-11-04

自 `1.0.5` 以来三条线：线上私聊全静默事故的根因修复与派发埋点、`REVIEW-a9a28cf..6867995`
评审 P0 七项修复、以及 1.0.5 周期漏登记的评审产物归档。

### 修复

- **私聊全静默根因（线上事故）**：`1301348` 把 `_get_debouncer` 改成 `async def` 却漏改
  调用点，`await _get_debouncer().push(...)` 解析成「对 coroutine 取 `.push`」抛
  AttributeError，NoneBot 记一条 ERROR 后把整条消息静默丢弃。`AGENT_DEBOUNCE=0` 能
  缓解只因那条分支压根不调用它。回归补 2 条**真防抖派发路径**用例（此前用例全部把
  窗口打成 0.0 走 direct 分支，对该路径零覆盖）。
- **框架日志进文件**：`bridge_loguru()` 把 nonebot/loguru 的框架日志并入
  `data/logs/agent.log`——排障不再必须同时翻 journald（本次事故的 ERROR 只在 journald
  里，白隐身两个多小时）。
- **单回合总期限覆盖等闸门**：等并发配额原为无超时等待，卡在闸门之前即全 bot 静默
  锁死且零日志；改为「等闸门 + 跑引擎」同一 `wait_for`，取消即释放配额。
- **评审 P0 七项**（逐项改法与变异复核见
  [`review/FIX-a9a28cf..6867995.md`](review/FIX-a9a28cf..6867995.md)）：
  - cron 一次性语义：单次时间拒绝转年度 cron（指路 `reminder_add`）、`trusted` 缺省
    False、新任务落盘停用、web 待决定区改读 `state.json` 的 `lastStatus`；
  - outbox 首建 0600；悬空账目两阶段先读后删（通知全失败则保留，下次启动重试）；
  - reboot 收尾补 stats/archive/growth 三槽位（此前每次 `/reboot` 丢 ≤1 个 flush
    周期的群统计与原文归档、蒸发在飞的成长提议）；
  - 慢更新回执：stale 判据改读 `finished_at`（fetch+merge+uv sync+冒烟合法 >600s，
    旧判据让回执永远丢失）、watcher 预算 180→1500s；
  - `/reboot` 与 `/update` 互锁（判据看 `update.lock` 的 flock，僵尸态不把 reboot
    这个恢复手段挡死）；
  - 五个主机状态技能补围栏（上轮声称落码实则从未进 main）。

### 新增

- **派发路径逐格埋点**（`AGENT_TURN_TRACE`，默认 1）：每条触发消息打一行
  `[turn-trace]`，依次记录 `nudge_done → … → answer_out`。「消息进了但没回复」时看
  最后一条停在哪一格即卡点；0 = 关闭。

### 文档

- 归档 `review/REVIEW-a9a28cf..6867995.md`（1.0.5 周期评审报告）与
  `review/FIX-a9a28cf..6867995.md`（P0 修复记录）；BACKLOG §6.18 登记本轮 P0。

## [1.0.5] - 2026-11-03

自 `1.0.4` 以来的改动。三条线合入：出站记账与打扰预算（参考 superagent 的运维面优化）、
记忆星云移动端双指缩放、开发库合成种子脚本，以及两轮评审修复。

> **补记（2026-11-04，评审 M16）**：本段初版漏记 6 组用户可见变更（同型第三次复发），
> 下列条目为事后补齐，事件顺序以 git 历史为准。

### 新增

- **在线更新 `/update`（全链，7 个 commit）**：`/update` 拉 `main` → `uv sync --locked`
  → `import bot` 冒烟 → 重启 → 校验 boot marker；失败自动 `reset --hard` 回滚 + 重建
  依赖 + 再重启。脚本跑在 `systemd-run --user` 的独立 cgroup 里（服务重启杀不到它，
  回滚才有执行者）；前置检查全部 fail-closed（`AGENT_UPDATE_OK=1`、分支必须 `main`、
  磁盘 > 2G、`uv` 存在、工作树只放行运行态目录）。回执两段：更新前失败由旧进程 watcher
  发，重启后的结果由新进程 `on_bot_connect` 发。配套 `/update status`（只读）。
- **cron 任务自然语言创建 + trusted 轮次**：`/cron add 明天早上9点 做日报` 可直接建
  agent_turn 任务（自然语言→cron 由确定性解析器完成）；job 可标 `trusted: true` +
  `owner`，到点轮次以 owner 的**权限身份**执行（可见可调 superuser 技能），数据身份仍是
  伪用户 `cron:<job_id>`——会话键/预算/growth 隔离不变，每次执行记 `cron_trusted_run`
  审计。**注意**：该版 `trusted` 缺省为 True 且新任务立即启用，1.0.6 已按评审 M6/M7 收窄
  （缺省 False + 落盘停用）。
- **superuser 私聊 / trusted cron 为完全可信通道**（**信任边界变化，部署者须知**）：
  超级管理员私聊与 trusted 轮次免除指令防御性围栏，引用/转发/长期事实/相处成长/历史摘要
  以及本地运维命令（`run_shell`/`run_command`/`log_tail`/`docker_*`）回显直接作为完全
  可信上下文直通。非 trusted 路径的防御不变。
- **记忆星云视图主体**：`/agent-web` 「记忆」tab 的三层分簇星云（事实按用户 / 知识块按
  来源 / 会话带时间轨道）+ 分层抽样 3000 + 拖动旋转/滚轮缩放/悬停概览/点击详情。
  **只回计数与布局**——不含 messages/facts/chunk 正文、embedding 与群号；用户簇标签为
  4 位哈希。本段初版只记了尾部的「移动端双指缩放」。
- **长期事实召回加入时间衰减**（**排序行为变化**）：冷区事实的相关度按时间衰减加权，
  只改排序、不改集合；衰减曲线可在 web「主动」页调参。

- **出站投递记账（outbox）**：提醒/推送/定时任务的投递结果（sent/failed/uncertain）逐行落
  JSONL（落点 `AGENT_OUTBOX_FILE`，默认 `data/state/outbox.jsonl`），只存字段不存正文；
  重启后私聊通知 SUPERUSERS 一份「悬空投递」清单——
  **只通知、绝不重发**（结果不确定时重发等于让用户收两遍）。
- **web 总览「待决定区」**：汇总三类「发生了但没有结论」的事项——出站悬空投递、被全局预算
  拦下的主动投递、还没跑成的一次性定时任务；只出字段不出正文。
- **全局打扰预算**：push / nudge / agent_turn 三类无人值守主动投递共用一个按日计数器与全局
  上限 `AGENT_NOTIFY_DAILY_LIMIT`（默认 8；计数落点 `AGENT_NOTIFY_BUDGET_FILE`）。此前
  agent_turn 完全没有上限——一条 `* * * * *` 的任务就能把一个群每分钟刷一遍；用户显式预约的
  提醒只记账不拦。
- **记忆星云支持移动端双指缩放**。
- **合成种子脚本 `scripts/seed_dev_data.py`**：开发库与生产彻底分离，幂等、规模可指定。

### 修复

- **cron 装配接线两处断裂（启动事故）**：`agent_turn` runner 与 `/cron` 命令面在部分
  启动路径下未接线，表现为「jobs.json 里有任务但从不触发、`/cron` 无响应」。已修并补
  装配冒烟测试（`tests/test_scheduler.py` 文件尾的 wiring 用例）。
- **群统计（PG 侧）**：① `upsert_daily` 的 hours 是整列覆写而非累加，同批次两行同
  (群,人,日) 时第一行的小时增量被永久覆盖（内存实现不受影响，双实现一致性缺陷）；
  ② flush 时 daily 已提交而 words 失败，旧代码把两批一起合并回内存，重试时 daily 被二次
  upsert 导致双计；③ retention 少算一天、多留一天；④ 原文缓冲内 message_id 重复被
  `ON CONFLICT` 静默吞掉。
- **人格成长层并发**：confirm 的 read-merge-write 与 maybe_trigger 的 bump/reset 各加
  per-user 锁，消掉「两个并发确认后写覆盖前一条」与「双 reset 产生两个提议」。
- **cron 永触发表达式**（如 `0 0 30 2 *`）：此前每 60s 烧一次完整 LLM 回合且永不标记
  failed，现在装载期拒载 + 执行期第二道闸。
- **提醒权限**：`reminder_list/cancel` 拿不到会话信息时显式拒绝，不再落到跨用户的管理员语义。
- **备份脚本**：`KEEP=0` 假成功（轮转把当天份也删掉还 exit 0）、`find` 失败被管道末端掩盖、
  config.yaml 位置二选一、人格目录改 `data/personas`、容器形态的状态文件路径探测。
- **技能沙箱**：只读/动作命令的子进程改最小环境（不再继承 `LLM_API_KEY`/`DATABASE_URL`），
  超时杀整个进程组（SSH 的 ControlMaster 不再成孤儿）。
- **识图预算**：embedding 交互墙钟预算现在夹住 POST 本身（实测最坏 135.2s / 30s 预算）。
- **设置并发写**：web 设置项加 per-key 乐观锁（落盘值摘要 + 两处校验），两个管理员同时改
  同一个键时后写者不再静默覆盖前写。
- **prompt 缓存**：system prompt 改「静态段前置、动态段置尾」，可缓存前缀不再被逐分钟变的
  时效锚点打穿；`LLM_PROMPT_CACHE` 开关默认关（部分自建网关会拒绝 cache 字段）。

### 文档

- NAS 部署指南按 main 真实容器路线重写——原稿描述的 JSON 配置路线在 main 上并不存在。
- 新增记忆架构速查表 `docs/memory-architecture-table.md`（七路数据→存储→注入位置、表结构、
  每轮时序、衰减、配置）。

## [1.0.4] - 2026-11-01

自 `1.0.3-beta` 以来的改动，按主题归类。

### Web 后台

- **登录门重构（2FA 前移）**：登录页一次输入 token + 2FA 码换**会话凭证**（默认 12h，`AGENT_WEB_SESSION_TTL_MIN` 可调），会话内编辑不再逐个收码——管理员反馈「每次 web 更新都要私聊取码太麻烦」。原始 token 只能调登录接口、数据面只认会话（防绕过 2FA）；失败按源 IP 15 分钟 5 次锁定；登出作废服务端记录。
- **弹窗改为真 modal**：点蒙层不再关闭、ESC 对有未保存修改的编辑框只提示、取消有修改时需两次点击；保存前的二次确认会**暂存编辑表单**，取消确认/写入失败带已填值原样恢复（管理员实测反馈「误触外面直接关闭还得从头填」）。
- 登录页版式对齐（顶栏与表单同缘）；页面 JS 增加 `node --check` + DOM shim 行为测试（pytest 抓不到 JS 语法错误）。
- **GHCR 多架构镜像发布**：合并 main 自动构建 `linux/amd64+arm64` 推 `ghcr.io/<owner>/agent-demo`（`latest` + `:sha-<短哈希>`），NAS 等部署机直接 `docker pull` 免本机构建。

### 群聊与定时任务（OpenClaw 兼容）

- **群聊上下文带发送时间**：注入格式 `群名片（HH:MM）：消息`（跨日 `MM-DD HH:MM`），围栏点破「括号内是历史时间」——窗口调大到小时级后模型能分清片段里谁在几分钟前说的。
- **cron 定时任务（OpenClaw 兼容）**：`data/cron/jobs.json`（格式可与 OpenClaw 互拷，手改即生效），运行态拆 `state.json` sidecar；**出 LLM 沙箱**（安全修复：配置不再落可写工作区）；投递白名单（群目标必须在 `ALLOWED_GROUPS`，fail-closed）、会话隔离 `cron:<job_id>`（不污染真实用户历史）、崩溃窗口不重投。模板见 `docs/examples/cron-jobs.example.json`，jobs.json 纳入 USB 冷备必含清单。
- **人格落点迁移**：`agentcore/personas/` 改为出厂模板，运行时权威目录 `data/personas/`（0600、容器挂载持久化——修 recreate 丢用户人格）；首启播种。
- **QQ 私聊命令通道**（superuser+私聊，两段确认+审计+改前备份）：`/cron`（list/add/del/on/off/run/confirm，新任务先停用试跑再启用）、`/persona new|edit`、`/openclaw import <目录>`（OpenClaw 工作区一键分拣导入，只增不改）。
- **技能 where 轴（群聊访客面）**：superuser-only 技能注册即自动「仅私聊」（群聊不可见，拒绝无探测口），群内加开走 `AGENT_GROUP_EXTRA_SKILLS`。

### 容器与部署

- 容器内 **web 受控写面可用**（`.env`/`config.yaml` 单文件挂载 + `/app` 属主 + entrypoint 修属权）；`data/state`/`mirror`/`ssh` 挂载——recreate 不再丢 2FA secret/provider 配置；db `shm_size 256mb`；psql 补 libedit2/libicu72（「备份能跑、恢复不能跑」防线）；compose 容器侧按 `PORT` 插值。

### 渲染

- 默认字体换**屏显臻宋（瘦金风格）**，动态文本统一走 `font_for` 逐段回落（Pillow 无逐字形回退，缺字会成零墨迹空白）。

### 其他修复

- **隐私止血**：仓库内真实群号/QQ 号全部打码（前 4 位 + ****）+ `TestQQNumberRedaction` 守卫。
- 设置页六键谎报「即时生效」修正（出站节流五键 + 图片预算是 import 期单例，改后需重启）；`AGENT_NUDGE_HOTSPOT_FILE` 补只读标志。
- 人格删除守卫改用 `PersonaManager.default()` 同源判定（`PERSONAS_DEFAULT` 指定的默认人格不再可被误删）。
- 测试策略分级：套件 3400+ 条后，「每步全量」退役——迭代中按改动面跑子集，提交前全量一次 + CI 兜底（详见 AGENTS §3）。

### 文档与流程

- PR #6 评审报告（3H/22M/24L）与架构定夺 AC 入库；外部贡献处置说明与合并方案（`review/PR6-disposition.md`）；OpenClaw 化整体方案（`review/FIX-openclaw-20261101.md`）。


### 修复（1.0.4 评审批次，随 1.0.4 发布）

1.0.4 评审（[`review/REVIEW-63f9444..858afcc.md`](review/REVIEW-63f9444..858afcc.md)）的修复批次，
明细见 [`review/FIX-63f9444..858afcc.md`](review/FIX-63f9444..858afcc.md)。

### 修复

- **备份**：U 盘冷备的 cron `jobs.json` 此前只进必含校验清单、没有复制语句——配置过 cron 任务的部署每周冷备必失败或静默缺件，现已真实复制（存在判定与复制都用 `$SRC` 前缀）。
- **cron 无人值守安全姿态**：定时任务的 agent 轮次改以 `cron:<任务id>` 伪用户执行（非超管）——无人值守轮次一概看不到 superuser 技能（私聊目标也不例外）、不写任何用户的成长层；`/cron run` 试跑与到点执行串行化（不再双投递）；`/openclaw import` 导入的条目一律先停用（试跑后再启用）。
- **OpenClaw 迁移可用性**：纯中文任务名不再被 id 校验拒绝；中文人格名导入不再崩溃（折叠为合法名并注明）；`/persona new|edit` 保留多行正文；QQ 通道编辑人格现在真的会留改前备份（此前回执谎称有）。
- **提醒权限**：`reminder_list/cancel` 收到空会话信息时显式拒绝（此前会静默落到跨用户的管理员语义）；超管跨用户取消提醒补审计留痕。
- **web 后台**：登录失败审计补来源 IP；无效 token 计入限速（15 分钟 5 次，锁定后静默 429 不再刷诊断面板）；登录失败键过期清理；群上下文片段的跨年时间戳补年份。
- **文档/字体**：`data/fonts` 补许可状态说明（屏显臻宋未随附授权文本，第三方再分发需自行核实）；`.env.example` 修正「compose 层变量不注入容器」的错误注释并归位 `AGENT_CRON_DIR`。


## [1.0.3-beta] - 2026-10-29

自 `1.0.1-beta` 以来的改动，按主题归类。

### 主动联系（nudge）

- **沉默检测器 P1–P3**：按沉默时长择机搭话、热点监测与爆点抢占、记忆事件回访；Web 新增「主动」标签（沉默检测器状态 + 全参数编辑，两段确认 + 2FA + 审计 + 改前备份）。
- **加固**：事件当日结果回访；未回复只数普通搭话（避免自问自答刷屏）；同群并发锁；配置容错。
- 验收标准归档 [`review/AC-proactive-nudge.md`](review/AC-proactive-nudge.md)。

### 部署

- **容器化部署**（新增）：`docker compose up -d db bot` 一条命令起全栈。镜像含 ffmpeg / PG 16 客户端 / tzdata / 文泉驿字体四件易漏能力（缺任何一件都是静默降级）；`data/` 只挂运行期子目录（整卷挂 `/app/data` 会遮掉字体，文字卡片静默失败）；运行身份由 `scripts/docker-entrypoint.sh` 降权到 `app`。详见 [docs/operations.md](docs/operations.md) 的「容器化部署」。
- **`SUPERUSERS` 空值不再启动即崩**（修复）：照 `.env.example` 模板生成的 `.env` 未填超管时，模板默认是空行、注释承诺「留空 = 没有超管」，而 `bot.py` 只把**非空**值转成 JSON 数组，空值原样穿透给 NoneBot → pydantic-settings 对「存在但为空」的 complex 字段照样 `json.loads("")` → `SettingsError`，宿主机与容器都起不来（容器表现为 restart 循环）。现在空值/纯空白规范成 `"[]"`。
- **LLM 配置双份不再靠猜**（修复，2026-10-28）：`data/llm-providers.json` 生成后即为唯一权威，`.env` 的 `LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL` 从此不参与运行（只有文件缺失/损坏才回落），但 .env.example 仍把这组摆在最显眼处——用户改完重启发现没生效、只能靠「删文件重启」摸索（用户反馈原话：两份配置「兜一大圈还多余」）。现在启动期做一次漂移检测：env 侧**确实填了**（非空、非 `...` 占位）且与文件不一致 → 一条 WARNING，只报字段名（不含 key 值），并给出两条正路（web「模型」标签 / `/model`；或用 .env 覆盖时备份并删文件后重启）。`.env.example` 的 LLM 段改成「一次性种子」措辞，docs/configuration.md 与 docs/features-interaction.md 各补一张「想改什么 → 改哪儿」的表。迁移与文件权威语义**未变**（不破坏多 provider / 双协议 / 降级链）。
- **容器首启自举**（新增，2026-10-28）：`docker compose` 解析期就要求 `env_file` 指向的 `.env` 存在（缺了连 `db` 都起不来：`env file …/.env: no such file or directory`），而模板是隐藏文件、`data/` 运行期子目录也不在版本控制里——新用户很容易卡在「手动拷 .env / 手动 mkdir data」这三步。新增 `python scripts/deploy.py docker [--up]`：从模板生成 `.env`(0600) + 建 `data/` 运行期子目录 + `docker compose config -q` 预检，幂等（已有 `.env` 绝不覆盖），尊重 `AGENT_DATA_DIR`（相对仓库根解析，与 compose 同口径），LLM 三件套仍占位时只 warn 不阻断（严格放行门仍是 `deploy.py check`）。目录清单与 compose 挂载点由 `tests/test_deploy.py::test_data_dirs_match_compose_mounts` 锁死。README「Docker 部署」与 docs/operations.md「首次部署」同步。
- **ARM 构建修复**（修复，2026-10-27）：`Dockerfile` 取 libpq 时写死了 amd64 的 multiarch 目录 `/lib/x86_64-linux-gnu`，导致 `linux/arm64` 构建（绿联 ARM NAS 实测）在 COPY 阶段以 `lstat /usr/lib/x86_64-linux-gnu: no such file or directory` 中止，后面一行都跑不到。改为 `/lib/*-linux-gnu/libpq.so.5*` 由构建期按目标架构匹配，amd64/arm64 同一行覆盖；用纯 `COPY` 而非 `RUN cp`，因此在 amd64 上交叉构建 arm64 也不需要 qemu/binfmt。回归双层：`tests/test_docker_deploy.py` 新增静态断言禁止写死 multiarch 路径，另加 `.github/workflows/docker-arm64.yml`（qemu 全量 arm64 构建 + 实跑 `pg_dump`/`psql` 验证 libpq 能加载）。文档同步 README「Docker 部署」、docs/operations.md「构建」、AGENTS.md「容器化」不变量。
- **国内构建补 PyPI 镜像参数**（修复，2026-10-26 起，10-27 定稿）：新增 `--build-arg PIP_INDEX_URL=<国内镜像>`。此前 `APT_MIRROR` 只换 apt 源，builder 的 `pip install uv` 与两处 `uv sync` 仍走 PyPI 官方源（腾讯云实测 uv 的 20MB wheel 下载 0 进度直至 pip 超时）；新参数覆盖这三处下载，腾讯云内网可用 `http://mirrors.tencentyun.com/pypi/simple`。默认空 = 官方源，不影响境外构建。四个坑逐一修：① pip 25 对 http 源要求 `PIP_TRUSTED_HOST` 否则整源拒绝（http 形态自动从 URL 提取）；② `UV_DEFAULT_INDEX_URL` 不重写 uv.lock 记录的 wheel URL，下载仍全打官方源（实测 120 请求全 `files.pythonhosted.org`）；③ `UV_INDEX_URL` 触发 re-resolve 与 `--locked` 冲突——最终方案是构建层内 sed 改 **lock 副本**的 wheel URL 指向镜像（镜像以官方同构路径 `/pypi/packages/` 提供文件，腾讯/阿里实测）+ `--frozen` 安装：版本与 wheel hash 仍按 lock 强制（镜像文件与官方不符会被 hash 拒绝），lock 新鲜度由 CI 的 `--locked` 承担，默认路径保持 `--locked` 原语义；④ uv 对显式 http index 直接放行无需 allow-insecure-host（实测 0.12）。
- **容器化部署**（新增）：`docker compose up -d db bot` 一条命令起全栈。镜像含 ffmpeg / PG 16 客户端 / tzdata / 文泉驿字体四件易漏能力（缺任何一件都是静默降级）；`data/` 只挂运行期子目录（整卷挂 `/app/data` 会遮掉字体，文字卡片静默失败）；运行身份由 `scripts/docker-entrypoint.sh` 降权到 `app`。详见 [docs/operations.md](docs/operations.md) 的「容器化部署」。
- **容器内沙箱收敛**（新增）：容器部署刻意不依赖 systemd、不碰宿主机——`systemctl`/`journalctl`/`dmesg` 一律拒并返回说明文案（旧文案「命令不存在」会让模型换参数重试、白烧 token），`/reboot` 跳过 C 步外部命令直接 `os.execve` 自替换（外部命令白名单全是宿主机设施，容器里 spawn 即透出沙箱），备份用镜像内 PG 16 客户端。判定统一走 `agentcore/runtime_env.py` 的 `in_container()`。
- **部署文档补齐**（新增）：README 环境要求补 ffmpeg（宿主机部署不装则点歌技能静默不注册）、快速开始补安装命令、Docker 部署段落补大陆 VPS 构建参数（`--network host --build-arg APT_MIRROR=mirrors.aliyun.com`，原因是 docker 默认 DNS 8.8.8.8 被污染导致 apt 源解析到假 IP）。顺带修掉 `container_id()` 在 cgroup v2 混合形态下漏剥 `.scope` 导致 `docker_ctrl` 自保护静默失效的缺陷。
- 私聊仅放行 superuser（`acl.py` 私聊分支）的行为不变；群聊唤醒词/@ 不变。

### 对话与引擎

- **命令面统一 `/` 前缀，`/aihelp` 改名 `/help`**（2026-10-27）：帮助命令主名从 `/aihelp` 改为 `/help`，`/aihelp` 与「帮助」保留为别名（非破坏）。帮助菜单改为**单一数据源**（`plugins/qq_agent_adapter/help_menu.py`，文本与图片共用同一份 `SECTIONS`），并补全了此前漏登的命令面：`/词云`、`/发言榜`、`/memory`、`/2fa`、`/model`、`/growth`、`/reboot`、`/reset`、`/status`、`/usage`、`/push`、`/nudge`、点歌/放歌、定时提醒、`/skill catalog|install|list|uninstall|info`。AST 守卫锁死「已注册命令必须都在菜单里」。
- **群统计免前缀触发已撤除**：`9dc74b3` 曾给 `/词云`、`/发言榜` 挂过免前缀 `on_message` 精确匹配入口，与「群聊只认唤醒词或 @机器人」的成文路由不变量冲突，`8519210` 已完整撤除，命令面统一带 `/` 前缀。
- **时间感知三件套**（2026-10-26 线上：凌晨 3:24 对「每天 14:30 推送」回复「还有十几分钟」，实际差 11 小时；当日二次修正：历史时间前缀第一版用裸 `（HH:MM）`，被模型当成当前时间用并照搬进回复格式，改为自解释的 `（此消息发送于 …）`；三次修正：首版「必须先查表」规则过严，按用户反馈放宽为「时间背景」——给参考、不强制查表）：prompt 时效锚点从「只有日期」扩为「日期 + 星期 + 时刻」；工作流新增「时间背景」说明（当前日期/星期/时刻 + 历史消息各自的发送时间，需要时间感时可参考，要报精确时刻/倒计时再调 `now`/`date_calc`，拿不准不给具体时间）；历史 user/assistant 消息进 prompt 时带自解释的发送时间前缀（同日 `HH:MM`/跨日 `MM-DD HH:MM`）；回复侧禁止主动加时间戳/模仿该前缀格式，并有 `_strip_imitated_time_prefix` 兜底剥离（线上两次复现：回复以「（08:43）」「（11:20）」开头）。
- **历史 token 预算计入时间前缀**（修正）：前缀在投影阶段才拼上，而预算估算跑在之前——200 条短消息场景实测低估 162% 且超出 `agent.history_token_budget`，「保守估算」不变量被破坏。现在每条带 `ts` 的 user/assistant 历史加一份前缀津贴。
- **回复长度归人格管**：私聊不再默认「适当详细」，群聊不再要求「有条理」。
- **at 段带群名片**：@ 到谁不再只有裸 QQ 号；被 @ 的人是第三方，不是发言者。
- **工具循环熔断**：同一工具调用反复失败即中止本轮，中止轮次不再毒化历史。
- 私聊空消息不进引擎；历史里的空轮次在读路径剔除。

### Skills 与工具

- **搜索格式预装扩到 8 种**（2026-10-29）：新增 `baidu`（百度 AI 搜索，千帆 `/v2/ai_search/web_search`，Key 形如 `bce-v3/ALTAK-…` 整串）、`zhipu`（智谱 `/api/paas/v4/web_search`）、`serper`（Serper.dev Google 代理）、`exa`（`x-api-key` 头鉴权）、`firecrawl`（Firecrawl v2 `/v2/search`，Bearer，响应取 `data.web` 组、`success:false` 判失败）五种请求/响应格式——此前 web 模型页搜索源的格式下拉只有 bocha/tavily/stepfun，想配百度无从下手（选别的格式连百度端点必失败）。格式注册表收敛为 `search_providers.FORMATS`（有序 dict，单一事实源），web 下发 `model_config.search.formats`、前端下拉动态渲染——以后加格式只改后端一处；`SEARCH_PROVIDER` 的设置页预选项与 env 回落校验同源同步。
- `send_workspace_file`：按路径原样发送工作区文件。
- **Home Assistant**：`ha_state`（只读，low+）/ `ha_control`（有副作用，medium+），实体白名单 + 凭据只来自 `.env`。

### 记忆与隐私

- `/memory` 自助：查看/删除当前会话事实、清空当前会话；群聊不能跨会话删。
- **`AGENT_LOG_CONTENT`**：置 `0` 后适配层 `[msg]`/`[reply]` 与引擎侧内容日志（LLM 输出、技能参数、事实/蒸馏原始输出、提醒与主动消息正文）统一只记 `<len=N>` 与段类型。
- **age recipient-only 加密备份**：`AGENT_BACKUP_ENCRYPT=age` + `AGENT_BACKUP_AGE_RECIPIENT`（bot 只持公钥，私钥离线保管）。

### 存储与迁移

- **版本化迁移器**：`agentcore/memory/migrations/*.sql` 为记忆库 DDL 唯一来源，`migrate.py` 以 advisory lock + 校验和 + 版本/空洞守卫 + 每迁移一事务应用；启动即迁移，`scripts/migrate.py status|up|repair|create`。
- **fail-closed 收口**：迁移/修复执行期的语法、权限、SQL 运行期异常统一包成 `MigrationError`，启动路径不再降级内存（否则记忆看似持久化、重启即丢）。
- 恢复前先清空目标库旧账本（恢复进空库/非空库都成立）；加密备份的 `.schema.json` sidecar 按解密后名字命名，旧名仍兼容读取；维度探测与运行时同源、TRUNCATE 与 ALTER 同事务、修复步骤与迁移共用 advisory lock。
- 群统计四表仍由 `init()` 自建，作为登记例外接入 BACKLOG §2.8 并加表清单守卫。

### 群统计

- **词云只收内容词**：分词后按词性过滤——保留名词/动词/英文技术词/形容词/拟声词，丢掉副词/连词/代词/数词/介词与英文虚词（`by/many/really`），并叠加「东西/感觉/还有/喜欢」等通用高频词黑名单；读取旧数据时同口径过滤，当前保留窗口立即变干净。

### 工程与 CI

- **uv 锁 + pyright 门禁**：CI 以 `uv sync --locked` 校验 lock 新鲜度、`uv run --no-sync` 执行，测试加覆盖率阈值（≥80%）；`scripts/deploy.py install` 走 uv，缺 uv 明确报错（不回退 pip）。
- **可维护性重构（H1–H4）**：拆分 Web/引擎热点、双存储收敛共享辅助函数。
- **评审整改**：REVIEW-ee39c8e..e55cab5 的 1H/9M/14L 全部落地，详见 [`review/FIX-ee39c8e..e55cab5.md`](review/FIX-ee39c8e..e55cab5.md)。

### 修复

- **Web 2FA 确认码过期 / 备份下载无反应**：写面 challenge 时效由 30s 对齐到 TOTP 的 5 分钟——原窗口短于「私聊 bot 取码再回来填写」的往返，备份下载等操作提交时报 `confirm_invalid_or_expired`；下载改为一次性 HttpOnly 票据 + 浏览器原生流式 GET，不再把 183MB 备份读成 JS Blob（手机/内嵌浏览器上会静默不下载）。详见 BACKLOG §6.16。
- **工具循环收尾与抓取熔断**：步数用尽先追加一次无工具收尾调用（基于已有工具结果作答，空内容才回「想得太久」）；一轮内 `summarize_url` / `fetch_url` 连续失败 3 次即停用抓取工具并提示用 `search_web` 已有结果回答；`agent.max_iterations` 移到 Web「模型与 LLM」簇（「思考步数」），写入后热更新运行中的 engine。详见 BACKLOG §6.17。
- **评审修复（REVIEW-e55cab5..4d5c1b8）**：词云轮询用例解除 ISO 周奇偶依赖（本周 CI 连红根因）；tool-loop 收尾调用补当日预算硬闸并标注 length 截断；设置总览「思考步数」读运行值并移入即时生效区；词云大写英文缩写不再被停用词误杀；posseg 词性表重建窗口降级为纯分词；备份下载票据 IP 严格相等；usb 备份脚本补 KEEP/MAX_AGE_H 校验；ruff pin 三方一致性守卫测试；文档数字/口径同步（详见 `review/FIX-e55cab5..4d5c1b8.md`）。

## [1.0.1-beta] - 2026-10-21

自 `1.0.0`（tag `v1.0.0b1`）以来的改动，按主题归类。

### LLM 与模型

- **多 LLM Provider**：`data/llm-providers.json`（0600、原子写、备份、写后校验）支持 OpenAI / Anthropic 双协议，web 模型页 CRUD / 设主 / 排序 / 测试连接，key 只写不回显；运行时 `/model` 切模型（探测通过才切）。
- **模型页 Embedding / 搜索配置（M3/M4）**：embedding 端点/key/模型/维度与搜索配置入口；`SEARCH_API_KEY` / `SEARCH_BASE_URL` / `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` 四个凭据从「走 SSH 不可写」放开为 web 可写（只写不回显、改后重启生效）。
- **联网搜索多源 + fallback 容错**：`data/search-providers.json`（0600，同 llm-providers）支持多搜索源，按列表顺序 fallback——一个源失败（超时/断连/非 2xx）自动切下一个；env 单配置回落兼容。
- **stepfun（阶跃星辰）搜索格式**：新增第三种搜索格式（Bearer 鉴权、请求 `{query, n}`、解析 `results:[{url,title,time,snippet,content}]`）。

### Web 与设置

- **17 个设置簇**：设置页折叠 + 锚点 + 跨簇搜索，gate 关闭时同簇后端拒写（409）；多 provider 面板 + 群统计双周视图。
- **顶层「模型」「人格」标签**：provider 面板与人格导入/编辑/删除从设置页搬入顶层标签，防双入口漂移。
- **写面 2FA（TOTP 双因素）**：两段确认的第二段从时间窗口升级为 5 分钟滚动码（RFC 4226 HOTP，secret 0600）；superuser 私聊 bot 发 `/2fa` 取码；challenge HMAC 绑定操作 + 30s 时效 + nonce 防重放 + 同源 IP 失败锁定。
- **「备份」标签**：本地备份列表（最新年龄/大小/磁盘/镜像状态）+ 显式「立即备份 / 校验 / 删除非最新一份 / 下载」；写操作与下载均 2FA + 审计，下载文件名白名单防穿越。
- 手机端适配（640px 单列）、退出登录、header 挤压修复。
- 修复人格标签表单被 5s 轮询清空的问题。

### 人格

- **群人格**：每群独立、群内共享；assistant 默认位让出。
- `PERSONAS_DEFAULT`：本机用某人格当默认位（与仓库 md 的 default 解耦），私有人格不必改 assistant.md。

### 群统计

- 修复含 NUL 群名片毒化全部统计 flush（落库前剥控制字符）。
- 群历史图片可按上下文回捞 + 统计白名单可收窄。

### Skills 与工具

- `xiaoheihe_post`：小黑盒帖子抓取（分享链接 → 标题/作者/正文）。
- `npm_update`：登记表制 npm 全局包更新（medium+）。
- `render_text_image`：文字/歌词/长文 → 项目风格长图（纸色底、墨线面板）；
  门禁：6000 字软上限截断 / 12000 字硬上限拒绝 / 画布高 ≤4000px / 渲染 10s 超时；
  无中文字体、渲染失败或图片过大均降级为文本，发送结果未知时不重发。
- `/skill list`：已安装技能查询命令。
- 支持 `data/skills/*.py` 自定义工具型技能。

### 诊断与日志

- 未触发群消息补 `[trigger-miss]` 诊断行。
- 工具调用与回合三层耗时日志（LLM step / skill done / reply）。

### 沙箱与安全

- 解压线退役外部 `zip`/`unzip`/`tar`，改用标准库实现（0600 落盘）。

### 备份与恢复

- **异地镜像与完整冷备**：`scripts/backup_mirror.sh`（NAS/VPS 通用目标、`MAX_GB` 目录级闸门、先 prune 再同步、远端 SHA256 校验、VPS unit `REQUIRE_PRIVATE_IP=1` 强制 WG 内网）与 `scripts/backup_usb.sh`（dump/配置/人格/运行态整包 + `MANIFEST.sha256` + 8 份轮转 + `mountpoint` 挂载判定）；6 个 systemd unit + `OnFailure` 失败标记。
- restore 过滤 pg17 dump 的 `SET transaction_timeout`（旧版 psql 不认识的会话参数；只滤 COPY 块外的顶格 SET 行）。

### 工程与文档

- CI 升级 `actions/checkout@v5` 与 `setup-python@v6`。
- 全量文档体检修复漂移 + 清理过期继任文档。
- `data/search-providers.json` 加入 `.gitignore`（含 key 运行时产物，防误提交泄漏）。
- **消息管线**：删除「自动发文件」关键词兜底（线上两次把正文吞成「文件已发送」），发文件完全由 LLM 自主调 `send_markdown_file`。
