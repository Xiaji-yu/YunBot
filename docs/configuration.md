# 配置说明

> 本文自 `README.md` 拆分而来（2026-10-16）；返回 [README](../README.md)。


核心配置在 `.env` 和 `config.yaml`。**完整键列表以 `.env.example` 为准**（本节只列
常用项；缓冲区/调度类键的生效时机见各文件内注释，改动 `AGENT_RECENT_IMAGE_*`、
`AGENT_GROUP_CONTEXT_*` 等进程内缓冲区键需重启生效）。

## 必配 / 选配 约定

- **必配**：不设置则对应功能不可用——示例值只是占位符，照抄不会工作。
- **选配**：有可用默认值，或仅用于调优/限流/开关；不设置也能工作（opt-in 功能标「启用该功能时必须设置」）。

### 必配清单

| 配置项 | 说明 |
|---|---|
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | OpenAI 兼容端点与模型（`.env` 种子；多 provider 的协议在 web 面按 provider 选） |
| `DATABASE_URL` | PostgreSQL + pgvector；留空 = 内存模式（重启清零，仅适合试跑） |
| `SUPERUSERS` / `ALLOWED_GROUPS` | 管理员与允许响应的群；**留空 = 无**（fail-closed：管理面/群聊不可用） |
| `ONEBOT_V11_ACCESS_TOKEN` | 协议端启用鉴权时必填 |

### 选配项去向

| 分组 | 键 | 详解 |
|---|---|---|
| LLM 主备与采样 | `LLM_FALLBACK_*` · `LLM_TEMPERATURE` · `LLM_MAX_TOKENS` · `LLM_FALLBACK_NOTIFY*` | 本文下文 |
| 服务端与 Web | `DRIVER` · `HOST` · `PORT` · `AGENT_WEB_*` | 本文下文 + [features-interaction.md](features-interaction.md) |
| 消息与媒体 | `AGENT_WAKE_WORDS` · `AGENT_DEBOUNCE*` · `AGENT_VISION*` · `AGENT_REPLY_*` · `AGENT_OUTBOUND_*` 等 | [features-messaging.md](features-messaging.md) |
| 记忆与知识库 | `EMBEDDING_*` · `AGENT_KB_*` · `AGENT_WIKI_*` · `SEARCH_*` | [features-memory-and-kb.md](features-memory-and-kb.md) |
| 群组与社区 | `AGENT_GROUP_STATS*` · `AGENT_GROUP_ARCHIVE*` · `AGENT_PUSH_*` · `AGENT_REMINDER_TICK` | [features-community.md](features-community.md) |
| 工具与权限 | `AGENT_PERMISSION_LEVEL` · `WORKSPACE_DIR` · `AGENT_PROJECT_DIR` · `AGENT_REPO_READ_ALLOW` · `AGENT_SSH_*` · `AGENT_DB_*` · `AGENT_LOG_ALLOWLIST` | [features-skills.md](features-skills.md) |
| 人格 / 语音 / 总览 | `AGENT_PERSONA_GROWTH_*` · `AGENT_MUSIC_*` · `AGENT_TTS_*` · `AGENT_DASHBOARD_*` · `AGENT_POKE_*` | [features-interaction.md](features-interaction.md) |
| 运维与预算 | `AGENT_LOG_*` · `AGENT_ARCHIVE_*` · `AGENT_BACKUP_*` · `AGENT_BUDGET_*` · `AGENT_SHUTDOWN_FLUSH_TIMEOUT` | [operations.md](operations.md) |

> `.env.example` 是**唯一事实源**：每个键一行注释、给出默认值与「值内出现 `#` 需加引号」的写法约定。
## LLM（从 .env 读取）｜**必配**

```env
LLM_BASE_URL=https://api.stepfun.com/v1
LLM_API_KEY=你的key
LLM_MODEL=step-1-flash   # 代码内置默认；部署模板值见 .env.example（当前 step-3.7-flash）
LLM_TEMPERATURE=0.7
LLM_MAX_TOKENS=

# 多 provider 配置文件（独立 JSON，0600；支持 openai / anthropic / gemini / ollama 四种协议）
# 留空 = data/llm-providers.json；首次启动从下面的旧键自动迁移
AGENT_LLM_PROVIDERS_FILE=

# 候选模型池（逗号分隔，**legacy**）：仅用于首次迁移到 provider 文件。
# 条目语法：模型[@base_url[|api_key]]；空 base_url/key 表示用主端点/主 key。
LLM_MODELS=

# 运行期切模型的探测超时（秒）；/model 与 web 写 LLM_MODEL 前各探测一次，0 = 不限时
AGENT_MODEL_PROBE_TIMEOUT=20

# 可选 fallback，主线路不通自动切换
LLM_FALLBACK_BASE_URL=
LLM_FALLBACK_API_KEY=
LLM_FALLBACK_MODEL=

# 主备切换/恢复时私聊通知主人（SUPERUSERS）；持续降级按冷却周期提醒
LLM_FALLBACK_NOTIFY=1
LLM_FALLBACK_NOTIFY_COOLDOWN=1800

# Web 总览与全部设置（默认只读；写面需 AGENT_WEB_WRITE=1 + CIDR）。留空 = 整个 web 面不挂载
# 写面开启后 .env 的 233 个键与 config.yaml 的 37 个标量**全部可编辑**：凭据只写不回显，
# 危险键（自锁 web / ACL / 数据库 / 结构路径等 77 个）保存前先看影响说明，改错只能经 SSH 改回 .env
AGENT_WEB_TOKEN=
# 可选：真实客户端源 IP 白名单（逗号分隔 CIDR/IP，支持 * 通配符，如 192.168.*.*；
# 反代部署需配合 AGENT_WEB_TRUSTED_PROXIES）。不配 = 只靠 token。
AGENT_WEB_ALLOW_CIDRS=
# 可选：可信反向代理 CIDR/IP（逗号分隔）。仅这些代理的 X-Forwarded-For/X-Real-IP
# 会用于真实客户端 IP 判定（登录、数据面、审计与源 IP 白名单）；loopback 始终可信。
# 不要把所有客户端 CIDR 填这里。
AGENT_WEB_TRUSTED_PROXIES=
# 登录（token + 2FA）签发的会话有效期（分钟，下限 5）；会话内编辑不再逐个收 2FA
# 写面登录 2FA 默认开启，可用 superuser 私聊 /2fa on|off 切换（状态 data/state/web-2fa.json）
AGENT_WEB_SESSION_TTL_MIN=720
# 可选：备份完整性校验超时（秒，默认 60）；超时返回 504 verify_timeout
AGENT_WEB_VERIFY_TIMEOUT=60
```

**`AGENT_WEB_TRUSTED_PROXIES`（反代部署才需要）**：只有来自这些代理（loopback 总是可信）
的请求才采信 `X-Forwarded-For`/`X-Real-IP` 得到真实客户端 IP；登录限速、源 IP 白名单、
数据面鉴权、审计与 CIDR 护栏统一按这个真实 IP 判定。与 `AGENT_WEB_ALLOW_CIDRS`（**谁被允许访问**）
配合时，白名单应填写真实客户端网段，而不是只填写反代地址；不要把所有客户端 CIDR 填进可信代理。

- 留空 = 只信回环（`127.0.0.1` / `::1`）与直连 peer；直连部署下 XFF 一律不采信
- 配了之后，**只有来自可信代理的请求**才会读 `X-Forwarded-For`（无 XFF 时退 `X-Real-IP`），
  且**从右往左**剥可信跳，取第一个不可信跳作客户端 IP——客户端自己预置的左侧 XFF 跳被丢弃
  （否则任何人加一个 `X-Forwarded-For: <别人的 IP>` 就能把 2FA 失败锁定桶打到别人头上）
- 链上出现**非法 IP**（解析不出）时 fail-closed 回落 peer；整链全可信时取最左跳
- 登录失败桶键空间有上限（超限按最久未失败淘汰），伪造 XFF 也无法把内存撑爆

**`LLM_MAX_TOKENS`（全局输出预算，可选）**：留空/未设置时，OpenAI 兼容请求体
**不发送** `max_tokens`（交由模型/服务端决定）；Anthropic Messages 必填，使用协议
保底值 8192。Web 设置可清除回留空；显式值必须是正整数（`0` 视为非法值而非“关闭”）。优先级：单次调用显式值 > provider 的 `max_tokens` >
`LLM_MAX_TOKENS` > 协议默认/省略。旧版未配置时默认 1024，推理模型会把预算耗在
reasoning 上并返回空 content（issue #137）；推理模型建议显式设置 4096 或更高，
或在 web「模型」页给对应 provider 配 `max_tokens`。tool-loop 遇到空正文且
`finish_reason=length` 时会把下一次重试预算自适应提高（至少 4096、上限 32768），
并在日志记录本次生效的 `max_tokens`/来源及 reasoning token 数。

**多 provider**：聊天模型配置在 `data/llm-providers.json`（见
[features-interaction.md](features-interaction.md#运行期切换模型多-provider)），
支持 OpenAI Chat、Anthropic Messages、Google Gemini 与 Ollama 原生四种协议。`LLM_MODEL(S)` 与
`LLM_FALLBACK_*` 只用于首次启动的自动迁移（legacy）：迁移后 `LLM_MODEL` /
`LLM_FALLBACK_MODEL` 在设置页标为"已迁移"，**仍可写入**（2026-12-11 起不再返回 409
`legacy_model_key`；确认框提示"此处等同直接改 .env，模型页仍是首选"），
热切换仍建议只走 Providers 面板或 `/model`。降级顺序：active → 刚换下的旧主 →
其余 enabled provider（数组序）；只有 active 保留 2 次瞬时重试。`LLM_MODEL`（活跃位）可写 `模型[@base_url]` 形态，
**不接受 key**——key 只属于池条目，因为活跃位的值会进审计日志、web 回包和
`/model` 回执。改池需要重启（池在进程启动时装配）；运行期只能切活跃位。

**迁移是一次性的，文件是唯一权威**：`data/llm-providers.json` 一旦生成，
`chat()` 只走 provider 链，`.env` 里的 `LLM_BASE_URL` / `LLM_API_KEY` /
`LLM_MODEL` **不再参与任何运行时决策**（只有文件缺失/损坏时才回落）。三种改法：

| 想改什么 | 改哪儿 |
|---|---|
| 换模型 / 切主 / 加端点 / 换 key | web「模型」标签，或私聊 `/model <id\|模型名>` |
| 用 `.env` 的值整体覆盖 | 停服 → 备份并删除 `data/llm-providers.json` → 重启（自动重新迁移） |
| 想知道「我改的 .env 为什么没生效」 | 看启动日志：两者不一致时有一条 WARNING（只报字段名，不含 key） |

**主备切换与通知**：每次请求都先打主模型，瞬时故障（超时/限流/5xx）先做
最多 2 次、间隔 0.5s 的快速重试，仍失败才临时切备用（对话不中断）。
切换是逐请求的，所以"当前在用哪个"由客户端自己记，用于两类私聊通知
（推给 `SUPERUSERS`，文案含主/备模型名与错误类型，**不含** key）：

- **已切换备用模型**：主模型不可用时发；持续故障按 `LLM_FALLBACK_NOTIFY_COOLDOWN`
  周期提醒"还在降级"（调到 86400 就近似每次故障只提醒一次）
- **主模型已恢复**：降级窗口内进入的请求在主路径重新成功时发一次
  （恢复通知只由亲历降级窗口的请求发出，并发下不误报）

文案里的两个模型名一律取自**权威配置**：走 provider 链时"主模型"是链首、"备用模型"
是实际服务（恢复通知则是刚停用）的那个候选，`.env` 的 `LLM_MODEL` /
`LLM_FALLBACK_MODEL` 不参与（2026-12-07 线上事故：主模型已切 deepseek，推送仍报
`.env` 旧模型，见 [BACKLOG §6.24](../BACKLOG.md)）。

两类通知**各自记冷却**——恢复通知不会被切换的冷却压掉；抖动时同一类型最多每
冷却期一条。推送失败（QQ 不可达）只记日志，不影响对话。`LLM_FALLBACK_NOTIFY=0`
可整体关闭。用量统计里 fallback 以其模型名自然区分。

**问"你用什么模型"**：直接问 bot（如「你是什么模型」「用的什么接口」）即可——
它会调 `current_model` skill 报出**当前生效**的型号与线路（降级中会说明主模型
当前不可用、正在用哪个，并按降级链顺序报出后面的候选）。模型对自己型号的
自我认知不可靠（会按训练知识自称），所以这句回答以 skill 返回为准，prompt 里
也明确禁止它猜测。

**运行期切模型**：superuser 发 `/model`（查看）、`/model <模型[@base_url]>`
（切换）、`/model reset`（回 `.env` 装配值）。切换前会发一次 16 token 的探测
请求，失败就不改动；通过后写 `.env` 并同步运行态，重启后仍生效。详见
[features-interaction.md](features-interaction.md#运行期切换模型多-provider)。

## OneBot 反向 WS｜**必配**（协议端启用鉴权时）

NoneBot 作为 WS 服务端监听，协议端主动连过来。

- 默认地址：`ws://<本机IP>:8080/onebot/v11/`
- `.env` 里配鉴权：

  ```env
  DRIVER=nonebot.drivers.fastapi
  HOST=0.0.0.0
  PORT=8080
  ONEBOT_V11_ACCESS_TOKEN=123456
  ```

NoneBot 锁定版本实际读取的键名是 `ONEBOT_V11_ACCESS_TOKEN` / `ONEBOT_V11_SECRET`
（适配器字段别名为 `onebot_v11_access_token` / `onebot_v11_secret`）。旧模板中的
`ONEBOT_ONEV11_ACCESS_TOKEN` / `ONEBOT_ONEV11_SECRET` 不会被 NoneBot 读取；`bot.py`
仅在启动时兼容映射旧键到新键并打印 WARNING，避免已有部署静默变成无鉴权。若新旧键
同时存在，**新键优先**；请把 `.env` 或 Compose 中的旧键改名为新键后重建/重启，并
从配置里删除旧键。`ONEBOT_V11_SECRET` 只在协议端启用 HTTP 回调签名校验时需要，同样
必须与协议端保持一致。

## 飞书自建应用（可选）｜**选配**

同一进程可选启用飞书适配层，与 QQ 共享同一套运行时/记忆/人格/知识库/调度；
仅当 `FEISHU_APP_ID` 与 `FEISHU_APP_SECRET` 均非空时启用，缺失时只记一次非敏感日志
并静默跳过，不影响 QQ。后台准备清单、真机联调步骤与 v1 能力限制见
[docs/feishu.md](feishu.md)。

```env
FEISHU_APP_ID=cli_xxxxxxxxxxxxxxxx
FEISHU_APP_SECRET=your-app-secret
FEISHU_SUPERUSERS=ou_xxxxxxxxxxxxxxxx
FEISHU_ALLOWED_GROUPS=oc_xxxxxxxxxxxxxxxx
FEISHU_BLOCKED_USERS=
```

- 身份规范化：`feishu:<open_id>` / `feishu-group:<chat_id>`；配置里可写裸 ID 或带
  前缀形式，统一归一化，空值/非法冒号条目拒绝并告警。
- 飞书超管/群白名单与 QQ `SUPERUSERS`/`ALLOWED_GROUPS` 并集进入统一 AccessPolicy：
  私聊仅超管；群聊需在白名单群，且普通成员可经 @机器人 或共享
  `AGENT_WAKE_WORDS` 触发；黑名单静默拒绝（superuser 豁免）。
- `FEISHU_APP_SECRET` 在 Web 设置页只写不回显、不写日志/审计；其他 4 个键按普通配置
  键校验（ID 列表需为合法飞书 ID）。
- 唤醒词与群上下文复用 `AGENT_WAKE_WORDS`、`AGENT_GROUP_CONTEXT*`；防抖/超时复用
  `AGENT_DEBOUNCE*`、`AGENT_TURN_TIMEOUT`。飞书出站仅纯文本，不确定投递绝不重发。

## 数据库｜**必配**（生产；留空 = 内存降级）

```env
DATABASE_URL=postgresql://qqagent:qqagent@127.0.0.1:5432/qqagent
```

`docker compose up -d db` 的凭据与上一致（`POSTGRES_USER`/`POSTGRES_PASSWORD` 环境变量
覆盖，默认 qqagent/qqagent）。自定义密码若含 `@` 等特殊字符，DATABASE_URL 里必须
URL 编码（`@` → `%40`）——asyncpg 按第一个 `@` 分区，不编码会把密码截断、host 解析失败
（表现为 PG init 失败后静默降级为内存存储）。**密码不要提交进 git。**

留空则使用**内存存储**（M0 可用，重启丢失）。


## 成本预算（M7）｜**选配**

LLM/embedding 每次调用的 token 用量（响应 `usage` 字段）按日累计落盘到
`data/budget/usage-YYYY-MM.json`（按月一个文件、原子写、重启不丢）。`/status` 可查当日
**对话**用量与估算成本，并单独展示 embedding 用量（embedding 不计入对话预算）。

**`/usage`（别名 `/用量`）**——只发**一张合并图**：上半部分是用量统计表，下半部分是近 7 天趋势折线图（上下两张：对话 token 实线 vs embedding token 虚线、对话请求 vs embedding 请求）。表与图共用左右网格、标题字号与面板内边距。统计表渲染失败回退纯文本；趋势图取数或绘制失败时只发上方的统计表，命令照常回复。统计表包含：

- 今日 / 历史总：对话 token（输入/输出）、embedding token、请求数
- **缓存命中率**（仅当日）：供应商上报缓存字段时显示，等于缓存读 token ÷ 缓存口径总输入。
  OpenAI 的 `prompt_tokens_details.cached_tokens` 与 Anthropic 的
  `cache_read_input_tokens` / `cache_creation_input_tokens` 均支持；字段缺失时不显示，
  不把「供应商未上报」误报成 0%。此为独立统计维度，不改变原输入 token 与预算口径。
- **今日按路由**：每个群 / 私聊的请求与 token（明细自启用新版本起累积）。整段可隐藏，
  见下方 `AGENT_USAGE_SHOW_ROUTES`；按管理员权限限制始终保留。
- **今日按模型**：每个模型的请求与 token（fallback 以其模型名自然区分）

```env
AGENT_BUDGET_DAILY_TOKENS=0      # 每日 token 预算（prompt+completion 合计）；0 = 只记录不限流
AGENT_BUDGET_ENFORCE=0           # 1 = 超预算后聊天/蒸馏直接返回提示（硬闸门）；0 = 只告警
AGENT_USAGE_SHOW_ROUTES=1        # /usage 是否显示整段「今日按路由」明细（1=显示，0=隐藏）
AGENT_USAGE_SHOW_CRON=1          # /status 是否显示定时任务数量与 ID 行（1=显示，0=隐藏）
AGENT_PRICE_PROMPT_PER_M=        # 可选单价（元/百万 token），用于 /status 估算当日成本
AGENT_PRICE_COMPLETION_PER_M=
AGENT_BUDGET_DIR=data/budget     # 账本目录（相对路径按 CWD；部署建议用绝对路径）
```

`AGENT_USAGE_SHOW_ROUTES` 与 `AGENT_USAGE_SHOW_CRON` 可在 Web「模型与 LLM → 用量展示」
中切换，默认均为 `1`（保持原显示行为），保存后下一次命令生效。两者只控制展示，不影响
路由执行、定时任务调度或用量记录；路由明细仍受超级管理员权限保护。

超预算的默认行为是**打 WARNING 继续**；只有显式 `AGENT_BUDGET_ENFORCE=1` 才拦截——
命中时新的对话轮次直接收到「今日预算已用完」提示（**不含内部 token 数字**，避免向普通
成员泄露成本档位）、当日蒸馏跳过（`reason: daily budget exceeded`），次日按日键自动恢复。
闸门在轮次入口**与 tool-loop 每一步**各判一次，中途越过预算会立即中止本轮。

配置值写错（如 `1,000,000`、`1e6`、负数）会**打 WARNING 后回退**而不是静默生效，避免
「以为开了硬闸、其实没开」。账本文件结构损坏时按空账本处理并告警，不会让对话报错。

