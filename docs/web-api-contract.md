# React beta Web API 契约基线

> 基线：`refactor/web-overhaul` 当前工作树（2026-12-27，含 H1-H5 与评审 M/L 修复；历史基线 `bed3f3d`）。
> 置信度：**high（静态阅读）**。依据 `web.py`、`web_routes_*.py`、`web_page_parts/script_*.py` 及对应测试断言整理；**未执行测试、未启动服务、未执行任何生产请求**。本文不含真实凭据或用例隐私数据。

## 1. 范围与通用约定

- 现有 API 共 **38 个**，路径均为 `/agent-web/api/*`。同端口 `GET /` 返回 307 到 `/agent-beta`；`GET /agent-web` 返回 307 到 `/agent-web/`。两版登录页和 beta 深链公开。
- 请求/响应默认 JSON；文件下载返回二进制流。时间戳口径：`generated_at`、备份 `mtime`、nudge 时间通常为 **Unix 秒**；cron 的 `next_run_at_ms`、`last_run_at_ms` 为 **Unix 毫秒**；日志行 `ts` 是字符串。
- 鉴权标记：
  - `T`：`Authorization: Bearer <AGENT_WEB_TOKEN>`，仅用于换会话；写面开启且 2FA 开启时还需 JSON 体中的 `totp_code`。
  - `S`：`Authorization: Bearer <session>`，并受源 IP 白名单约束（若配置）。
  - `D`：唯一合法 `download_id` query + 一次性 HttpOnly cookie `agent_backup_dl_<download_id>` + 源 IP 白名单；不带 Bearer。
- 挂载门禁：
  - `AGENT_WEB_TOKEN` 未配置、空白、含非 ASCII 或控制字符/空白时整个 Web 面不挂载；设置写面同样拒绝这类 token。
  - 源 IP 白名单按真实客户端 IP 判定：支持 IP/CIDR 及 `*` 通配符（如 `192.168.*.*`）；可信代理（loopback 或 `AGENT_WEB_TRUSTED_PROXIES`）的 `X-Forwarded-For`/`X-Real-IP` 优先，登录、数据面、审计与 CIDR 护栏使用同一口径。
  - 写面仅在 `AGENT_WEB_ALLOW_CIDRS` 非空且 `AGENT_WEB_WRITE=1` 时挂载；否则写面端点为 404。
  - 写面开启时登录需要 TOTP（可用 superuser 私聊 `/2fa off` 关闭，状态文件 `data/state/web-2fa.json`，默认开启）；只读部署登录只需原始 token。
- 常见错误：FastAPI 风格 `{ "detail": "..." }`；JSON 端点收到数组/`null`/非对象请求体返回 422 `not_an_object`。401 表示会话缺失/无效，403 表示 IP 或票据不允许，404 也表示写面未挂载或对象不存在。env 写面只读时 409 响应还可能带 `reason`、`scope`、`read_only`、`message`。
- 两段确认：第一段返回 `need_confirm: true`、`confirm_token`、`confirm_nonce`、`expires_in: 300`；第二段重发同一语义请求并附带这两个确认字段。challenge 绑定操作、键/规范化值和时间，nonce 单次消费。**TOTP 只在登录时要求（且仅在写面与 2FA 开关同时开启时），写请求不再收 `totp_code`。**

## 2. 端点清单

### 2.1 登录与只读面（18 个 API）

| Method / Path | 鉴权 | 请求参数 / 体 | 响应关键字段 | 写面专属 | 两段确认 |
|---|---|---|---|---|---|
| POST `/agent-web/api/login` | `T` + IP | Header 初始密码/自设密码；JSON `{ totp_code?: string }`，写面与 2FA 均开启时必填 | `session`、`expires_in`（秒）、`must_change_password` | 否 | 否 |
| POST `/agent-web/api/logout` | `S` | 无体 | `ok` | 否 | 否 |
| POST `/agent-web/api/account/password` | `S`（含强制改密会话） | JSON `{ current_password, new_password }`；新密码 12–128 位 ASCII 可见字符 | `ok`、新 `session`、`expires_in`、`must_change_password:false`；旧会话全部失效 | 否 | 否 |
| GET `/agent-web/api/overview` | `S` | 无 | `generated_at`、`errors`、`llm`、`bots`、`budget`、`memory_backend`、`skills`、`persona_default`、`kb`、`flags`、`pending`、`recent_events` | 否 | 否 |
| GET `/agent-web/api/memory/nebula` | `S` | query `refresh?: int=0`，非 0 绕过 60s 缓存 | `generated_at`、`cache_ttl`、`tiers`、`clusters`、`points`、`sampling`、`db`、`errors` | 否 | 否 |
| GET `/agent-web/api/memory/nebula/item` | `S` | query `kind=fact\|kb\|session\|user`、`id` | 单条正文详情：fact 为 `content/user_label/source/created_at`；kb 为 `chunk` 等；session 为 `summary/scope/messages/recent`；user 为 `persona/persona_growth/facts/sessions/messages/chat_count/user_label` | 否 | 否 |
| GET `/agent-web/api/backup` | `S` | 无 | `generated_at`、`write_enabled`、`errors`、`job`、`enabled`、`dir`、`keep`、`mirror_dir`、`items`、`latest`、`totals`、`disk`、`mirror` | 否 | 否 |
| POST `/agent-web/api/backup/verify` | `S` | JSON `{ name }` | `name`、`ok`、`checksum` 或 `error` | 否 | 否 |
| POST `/agent-web/api/backup/download` | `S` | JSON `{ name, confirm_token?, confirm_nonce? }` | 第一段：`need_confirm`、确认字段、`name`、`bytes`、`mtime`；第二段：`ok`、`name`、`bytes`、`download_url`、`expires_in`，并设置 Set-Cookie | 否 | 是 |
| GET `/agent-web/api/backup/download/file` | `D` | query 仅 `download_id`（唯一，匹配 `^[A-Za-z0-9_-]{16,64}$`）；依赖 `agent_backup_dl_<download_id>` 一次性 HttpOnly cookie | 文件流，`Content-Disposition`、`Cache-Control: no-store` | 否 | 否（票据） |
| GET `/agent-web/api/settings` | `S` | 无 | `generated_at`、`errors`、`write_enabled`、`env_write`、`settings`、`config`、`clusters`、`llm`、`runtime_flags`、`tts`、`budget`、`memory_summary`、`rag`、`backup_archive`、`model_config`、`mcp` | 否 | 否 |
| GET `/agent-web/api/group-stats` | `S` | 无 | `enabled`、`window`、`groups`、`windows`、`generated_at`、可选 `error` | 否 | 否 |
| GET `/agent-web/api/logs/files` | `S` | 无 | `generated_at`、`files[{name,size,mtime,current}]`、`errors` | 否 | 否 |
| GET `/agent-web/api/logs` | `S` | query `file=agent.log`、`bytes?`、`after=0`、`level?`（逗号分隔）、`module?`、`grep?`（字面量，≤100 字）、`generation?`（文件代际，可由 `file_identity`/`identity` 别名传入） | `file`、`lines[{ts,level,logger,msg}]`、`errors`、`generated_at`、`generation`；成功读取另有 `size/start_offset/end_offset/returned/reset/truncated` | 否 | 否 |
| GET `/agent-web/api/logs/download` | `S` | query `file=agent.log` | 文本文件流；文件名白名单，默认上限 200 MiB | 否 | 否 |
| GET `/agent-web/api/personas` | `S` | 无 | `personas[{name,description,default,effective_default,revision,mtime}]`、`effective_default_known`、`effective_default`、`dir`、`write_enabled`、`group_personas[{group_id,persona}]`、`known_groups` | 否 | 否 |
| GET `/agent-web/api/personas/detail/{name}` | `S` | path `name` | `name`、`description`、`default`、`effective_default`、`revision`、`body` | 否 | 否 |
| GET `/agent-web/api/nudge` | `S` | 无 | `available`、`config`、`revision`、`targets`、`hotspot`、`events` | 否 | 否 |

### 2.2 写面专属（20 个 API）

本节全部仅在写面门禁开启时挂载。

| Method / Path | 鉴权 | 请求参数 / 体 | 响应关键字段 | 两段确认 |
|---|---|---|---|---|
| POST `/agent-web/api/backup/run` | `S` | JSON `{}` 或 `{ confirm_token, confirm_nonce }` | 第一段：确认字段、`dir`、`keep`、`mirror_dir`；第二段：`ok`、`job: "running"` | 是 |
| POST `/agent-web/api/backup/delete` | `S` | JSON `{ name, confirm_token?, confirm_nonce? }` | 第一段：确认字段、`name`、`bytes`、`mtime`；第二段：`ok`、`name` | 是 |
| POST `/agent-web/api/settings/preview` | `S` | JSON `{ key, value }` | `key`、`scope`、`description`、`kind`、`current_file`、`current_runtime`、`new_value`、`effective`；secret 只回布尔/掩码 | 否（预检） |
| POST `/agent-web/api/settings/write` | `S` | JSON `{ key, value, clear?, base_rev?, confirm_token?, confirm_nonce? }` | 第一段：确认字段、`key/scope/effective/secret/clear/warning/old/new`；第二段：`ok`、`key/scope/old/new/effective/backup/rev` | 是 |
| POST `/agent-web/api/settings/llm/providers` | `S` | JSON `action`（默认 `save`）=`save\|delete\|set_active\|reorder\|test\|models`；save 带 `provider`，delete/set_active/test 带 `id`，reorder 带 `ids`，models 可带 `id` 和/或 `provider`；save 可带 `clear_key` | test：`ok/detail`；models：`ok/models/detail`；其余第一段：确认字段、`action/preview`；第二段：`ok/action/active/providers` | 部分：`test/models` 否，其余是 |
| POST `/agent-web/api/settings/search/providers` | `S` | JSON `action`（默认 `save`）=`save\|delete\|reorder\|test`；save 带 `provider`，delete/test 带 `id`，reorder 带 `ids`；save 可带 `clear_key` | test：`ok/detail`；其余第一段：确认字段、`action/preview`；第二段：`ok/action/providers` | 部分：`test` 否，其余是 |
| POST `/agent-web/api/settings/mcp/servers` | `S` | JSON `action`（默认 `save`）=`save\|delete\|test`；save 带 `server`，delete 带 `id`，test 带 `id` 或 `server`（stdio 必须 `allow_stdio_test: true`）；全部必带 `expected_exists/expected_rev`，save/test 可带 `clear_token/clear_headers/clear_env` | 第一段：确认字段、`action/preview`（`server` 含 `revision`）；test 第二段：`ok/detail/status`；save/delete 第二段：`ok/action/backup/restart_required/servers` | 是（含 test） |
| POST `/agent-web/api/nudge/save` | `S` | JSON `{ config: Partial<NudgeConfig>, revision?, confirm_token?, confirm_nonce? }`；未提交键沿用当前配置 | 第一段：确认字段、`action`、`revision`、`preview{...,target,revision}`；第二段：`ok`、`backup`、`revision` | 是 |
| POST `/agent-web/api/nudge/run` | `S` | JSON `{ kind: "normal"\|"goodbye", target?, revision?, confirm_token?, confirm_nonce? }` | 第一段：确认字段、`action`、`revision`、`preview{kind,target,revision}`；第二段：`ok`、`result`、`target`、`revision` | 是 |
| POST `/agent-web/api/personas/save` | `S` | JSON `{ name, description, body, default, confirm_token?, confirm_nonce? }` | 第一段：确认字段、`action/preview{name,description,default,body_len,overwrite,revision}`；第二段：`ok/action/name/backup` | 是 |
| POST `/agent-web/api/personas/delete` | `S` | JSON `{ name, confirm_token?, confirm_nonce? }` | 第一段：确认字段、`action/preview{name,revision}`；第二段：`ok/action/name` | 是 |
| POST `/agent-web/api/personas/group` | `S` | JSON `{ action?: "save"\|"delete", group_id, persona?, confirm_token?, confirm_nonce? }`（默认 save） | 第一段：确认字段、`action/preview`；第二段：`ok/action/group_id`，save 另带 `persona` | 是 |
| POST `/agent-web/api/reboot` | `S` | JSON `{ reason?, confirm_token?, confirm_nonce? }` | 第一段：确认字段、`strategy`、`cmd`（仅 argv[0]）；第二段：`ok/strategy/restart_in_seconds` | 是 |
| GET `/agent-web/api/cron` | `S` | 无 | `jobs`、`reminders`（仅安全元数据）、`errors`、`default_owner`、`superusers` | 否 |
| GET `/agent-web/api/cron/detail/{kind}/{job_id}` | `S` | `kind=agent_turn\|reminder`、path `job_id`；写面门禁开启 | 编辑详情：`message/target(s)/owner/cron/enabled/once_at_ms/tz/delete_after_run/trusted/revision`；agent_turn 另含安全运行元数据，reminder 的 `params` 凭据键为 `[redacted]` | 否 |
| POST `/agent-web/api/cron/preview` | `S` | `action` 缺省为 save：完整 cron 表单（编辑可带 `revision/base_revision`）；toggle/delete/run：`{action,kind,id,enabled?}` | 顶层 `revision` + `preview{name,kind,cron,next_run_text,target,trusted,enabled,summary,delete_after_run,revision}` | 是（统一入口） |
| POST `/agent-web/api/cron/save` | `S` | JSON `{ payload: CronPayload, `revision?` 或 `base_revision?`, confirm_token, confirm_nonce }` | `ok`、`id`、`kind` | 是（preview→save） |
| POST `/agent-web/api/cron/toggle` | `S` | JSON `{ kind: "agent_turn", id, enabled, `revision?` 或 `base_revision?`, confirm_token, confirm_nonce }` | `ok`、`enabled` | 是（preview→toggle） |
| POST `/agent-web/api/cron/delete` | `S` | JSON `{ kind: "agent_turn"\|"reminder", id, `revision?` 或 `base_revision?`, confirm_token, confirm_nonce }` | `ok` | 是（preview→delete） |
| POST `/agent-web/api/cron/run` | `S` | JSON `{ id, `revision?` 或 `base_revision?`, confirm_token, confirm_nonce }` | `ok`、`message`、`run_id` | 是（preview→run） |

补充：`/api/logs` 的 `bytes` 是尾部读取窗口大小，默认 64 KiB，钳制在 1–256 KiB；`after` 是字节游标，增量读取应回传上次响应的 `generation`；文件轮转/截断或代际不一致时返回 `reset=true`，前端应整体替换而非追加。非法 `level` 返回 422。Cron 第二段的 `revision/base_revision` 也可放在 `payload` 内；版本变化返回 409 `stale_revision`，重复试跑返回 409 `job_running`。

## 3. 登录、登出与浏览器凭证行为

- **登录口令 + 首次强制改密**：初始密码来自 `AGENT_WEB_TOKEN`。首次登录成功会返回
  `must_change_password: true`，会话在调用 `POST /agent-web/api/account/password`
  设置新密码前只能登出/改密；其他数据面返回 403 `password_change_required`。
  新密码以 PBKDF2-SHA256 加盐摘要保存到 `data/state/web-password.json`（0600，
  原子写、拒绝符号链接），之后初始 token 不再能登录。该状态在 `data/state/`
  （gitignore）下，`/update` 不会覆盖或清理。网页右上/抽屉提供「修改密码」入口，
  改密会要求当前密码并作废全部旧会话，返回新 `session`。锁定/重置恢复：删除
  `data/state/web-password.json` 后用 `AGENT_WEB_TOKEN` 重新首次登录改密。
- 登录页 `GET /agent-web/` 公开且不含密码；所有数据 API 强制会话鉴权。
- 原始 token 只能调用 `/api/login`，直接调用数据面返回 401；query 传 token 不被接受。
- 登录成功返回 `session` 与 `expires_in`。会话保存在服务端内存，默认 TTL 720 分钟，`AGENT_WEB_SESSION_TTL_MIN` 可调且最低 5 分钟；会话不绑 IP，但每次请求仍独立过 IP 白名单。
- 前端使用 `sessionStorage["agent_web_token"]` 保存**会话凭证**，不是原始 token；原始 token 登录后即丢弃。该存储随标签页生命周期销毁，但服务端会话仍会保留到 TTL 或显式登出。
- `#token=...` 仅预填 token 输入框，随后立即 `history.replaceState` 从地址栏抹除；它不直接建立登录态。支持 `?view=settings` 等深链。
- 登出必须先让服务端撤销成功，再清本地 sessionStorage；失败时保留本地凭证并提示重试。
- 登录失败按客户端 IP 限速：15 分钟内 5 次失败后锁定；缺少 TOTP 码不计数，成功登录清零。`AGENT_WEB_LOGIN_FAIL_COUNT=0` 可关闭失败计数与锁定（测试环境使用；默认开启）。管理员可在消息通道发送 `/webunlock`（superuser，medium 写命令）清除全部 IP 的失败/锁定计数，立即恢复登录。
- 备份下载是例外：确认后的 POST 只签发 90 秒、单次、绑定文件名/来源 IP/文件身份/备份配置身份的 HttpOnly cookie；cookie 名为 `agent_backup_dl_<download_id>`。随后原生 GET 下载，URL 只含 `download_id`，不含 session/token。

## 4. 页面与 API 映射

| 页面 / 标签 | 读取 | 写入 / 动作 |
|---|---|---|
| 登录门 | — | `/api/login`、`/api/logout`、`/api/account/password` |
| Overview | `/api/overview` | — |
| Settings | `/api/settings` | `/api/settings/preview`、`/api/settings/write`、`/api/reboot` |
| Model | `/api/settings` | `/api/settings/llm/providers`、`/api/settings/search/providers`；Embedding 逐键走 `/api/settings/write` |
| Tts | `/api/settings` | TTS 配置逐键走 `/api/settings/write` |
| Mcp | `/api/settings` | `/api/settings/mcp/servers` |
| Persona | `/api/personas`、`/api/personas/detail/{name}` | `/api/personas/save`、`/api/personas/delete`、`/api/personas/group` |
| Memory | `/api/memory/nebula` | 点选详情 `/api/memory/nebula/item` |
| Backup | `/api/backup` | `/api/backup/verify`、`/api/backup/download`、`/api/backup/download/file`；写面另有 `/api/backup/run`、`/api/backup/delete` |
| Stats | `/api/group-stats` | — |
| Nudge | `/api/nudge` | `/api/nudge/save`、`/api/nudge/run` |
| Cron | `/api/cron`、`/api/cron/detail/{kind}/{job_id}` | `/api/cron/preview`、`/api/cron/save`、`/api/cron/toggle`、`/api/cron/delete`、`/api/cron/run` |
| Logs | `/api/logs/files`、`/api/logs` | `/api/logs/download` |

当前 vanilla 前端每 5 秒按当前视图加载一次；日志另有文件清单请求，记忆仅在进入/手动刷新时取数，群统计 60 秒节流。React beta 可保留这些读取节奏，但不应改变端点语义。

## 5. 关键响应结构补充

- `/api/settings` 的 `settings` 为 env schema，`config` 为 YAML schema，`clusters` 是两者按簇合并的视图；每项含 `key/kind/group/label/description/default/value/is_set/live/writable/secret/risk/warning/rev/can_clear/options/min/max/cluster/legacy` 等。secret 项 `value` 恒为 `null`、`default` 为空，只回 `is_set`。
- `env_write.writable=false` 只禁用 env 项；`config.yaml` 与 Provider 写面仍可用。`write_enabled` 表示整个写面门禁，不等于 env 可写。
- 设置写入的 `base_rev` 为兼容旧调用可省略；React beta 应始终回传 `item.rev`，第二段同样携带。409 `stale_revision` 表示落盘版本已变，应刷新后重新编辑。
- `llm.providers` 与搜索 `providers` 可回显完整 `endpoint`，但永不回显 key；分别只给 `key_set`。编辑或删除已有 Provider 时，两段请求均须在顶层带打开时的 `expected_rev`（取自该记录的 `revision`），缺失返回 422，过期返回 409。MCP 只回 `token_set`、`header_names`、`env_names`，不回凭据值；`admin_view` 的 `server` 带 `revision`。
- Persona 的 `revision` 为文件内容摘要（不可读时 `null`）；`effective_default` 按运行时有效默认计算，`effective_default_known` 表示 manager 可用。save/delete/group 不需要 revision 输入；首段从目标与有效默认的当前状态生成 `base_text` 并绑定确认，第二段/写锁内状态变化返回 409 `stale_revision`。
- Nudge 的 GET 顶层 `revision` 是当前配置指纹；save/run 首段绑定并回显 `target/revision`，第二段可带 `revision`，run 还可带 `target`。确认后目标或版本变化返回 409 `stale_revision`（显式 target 与绑定值不符为 `target_changed`）。
- MCP save/delete/test 两段都必须重复 `expected_exists:boolean` 与 `expected_rev:string|null`：`true` 时后者必须为 64 位小写十六进制，`false` 时必须为 `null`。422 错误码：`mcp_expected_exists_required`、`mcp_expected_rev_required`、`mcp_expected_rev_invalid`、`mcp_expected_rev_must_be_null`；409：`mcp_expected_state_mismatch`、`mcp_stale_revision`。修改已有 endpoint 时，token、所有旧非空 headers、env 每类旧通道都必须分别提供非空新值或显式 `clear_token/clear_headers/clear_env`，否则返回 409 `mcp_credentials_required_for_endpoint_change`。首次按 `expected_exists`/`expected_rev` 做并发编辑校验，版本变化返回 409 `mcp_stale_revision`。
- `/api/cron` 的 `jobs/reminders` 只回安全元数据：不含 `message/message_head/params`（jobs 可带 `message_len`），均含 `owner/once_at_ms`、有效 IANA `tz` 与 `revision`。编辑正文走 `/api/cron/detail/{kind}/{job_id}`：agent_turn 返回完整 `message`、目标、配置与安全运行元数据；reminder 返回 `message/params` 等，params 的凭据键递归脱敏为 `[redacted]`，写回不能提交占位符。preview 顶层与 `preview.revision` 均绑定版本；第二段可带 `revision/base_revision`，版本变化返回 409 `stale_revision`，重复试跑返回 409 `job_running`。cron 星期按 APScheduler 口径：0=周一…6=周日。
- `/api/memory/nebula` 只含计数与布局，不含正文、向量或 QQ 号；`points` 为 `[x,y,z,tier,clusterIndex,id]`。只有 item 详情返回单条正文，并做 kind 白名单与审计。
- 日志正文是明确批准的未脱敏例外；群统计只含聚合数据，不含消息正文。

## 6. TypeScript 类型草案

以下为 React beta 的关键契约草案；未穷尽动态字段，可用 `[key: string]: unknown` 兼容后端增量。

```ts
export interface ApiErrorBody {
  detail: string;
  reason?: string;
  scope?: string;
  read_only?: boolean;
  message?: string;
}

export interface LoginResponse {
  session: string;
  expires_in: number; // 秒
}

export interface ConfirmChallenge<P = Record<string, unknown>> {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number; // 300
  preview?: P;
}

export interface ConfirmFields {
  confirm_token: string;
  confirm_nonce: string;
}

export interface SettingItem {
  key: string;
  path?: string;
  scope: "env" | "yaml";
  kind: string;
  group: string;
  label: string;
  description: string;
  default?: unknown;
  value?: unknown;
  is_set: boolean;
  live: boolean;
  writable: boolean;
  secret: boolean;
  risk?: string;
  warning?: string;
  rev: string;
  can_clear?: boolean;
  options?: string[];
  min?: number | null;
  max?: number | null;
  cluster?: string;
  legacy?: boolean;
  [key: string]: unknown;
}

export interface SettingsGroup {
  name: string;
  items: SettingItem[];
}

export interface SettingsCluster {
  id: string;
  title: string;
  description: string;
  gate_key: string | null;
  gate_value: boolean | null;
  enabled: boolean;
  total: number;
  writable: number;
  danger: number;
  items: SettingItem[];
}

export interface LlmProvider {
  id: string;
  name: string;
  protocol: string;
  endpoint: string;
  endpoint_host: string;
  model: string;
  enabled: boolean;
  temperature: number | null;
  max_tokens: number | null;
  key_set: boolean;
}

export interface SearchProvider {
  id: string;
  name: string;
  format: string;
  endpoint: string;
  endpoint_host: string;
  enabled: boolean;
  key_set: boolean;
}

export interface McpServer {
  id: string;
  revision: string;
  name: string;
  transport: "http" | "sse" | "stdio" | string;
  enabled: boolean;
  endpoint: string;
  header_names: string[];
  token_set: boolean;
  command: string;
  args: string[];
  env_names: string[];
  cwd: string;
  connect_timeout: number;
  read_timeout: number;
  reconnect_initial: number;
  reconnect_max: number;
  allowed_roots: string[];
  sampling_enabled: boolean;
  elicitation_enabled: boolean;
}

export interface McpServerInput {
  id: string;
  name: string;
  transport: "http" | "sse" | "stdio";
  enabled?: boolean;
  endpoint?: string;
  url?: string;
  token?: string;
  headers?: Record<string, string>;
  env?: Record<string, string>;
  command?: string;
  args?: string[];
  cwd?: string;
  allowed_roots?: string[];
  connect_timeout?: number;
  read_timeout?: number;
  reconnect_initial?: number;
  reconnect_max?: number;
  sampling_enabled?: boolean;
  elicitation_enabled?: boolean;
}

export interface McpServerRequest {
  action?: "save" | "delete" | "test";
  id?: string;
  server?: McpServerInput;
  expected_exists: boolean;
  expected_rev: string | null;
  clear_token?: boolean;
  clear_headers?: boolean;
  clear_env?: boolean;
  allow_stdio_test?: boolean;
  confirm_token?: string;
  confirm_nonce?: string;
}

export interface SettingsResponse {
  generated_at: number;
  errors: string[];
  write_enabled: boolean;
  env_write: { writable: boolean; reason: string | null; scope: "env"; path: string };
  settings: {
    total: number;
    secret_count: number;
    writable: number;
    env_writable: boolean;
    env_reason: string | null;
    groups: SettingsGroup[];
  } | null;
  config: {
    path: string;
    total: number;
    writable: number;
    groups: SettingsGroup[];
    error: string | null;
  } | null;
  clusters: SettingsCluster[] | null;
  llm: {
    effective: "live";
    active: string;
    line: "primary" | "fallback";
    primary: string;
    fallback: string;
    active_id?: string;
    providers: LlmProvider[];
    protocols: Array<{ value: string; label: string }>;
    [key: string]: unknown;
  } | null;
  model_config: {
    effective: "boot";
    embedding: {
      model: string;
      dim: string;
      endpoint_set: boolean;
      key_set: boolean;
    };
    search: {
      effective: "live";
      lang: string;
      max_results: string;
      providers: SearchProvider[];
      degraded: boolean;
      formats: Array<{ value: string; label: string }>;
    };
  } | null;
  mcp: {
    effective: "boot";
    servers: McpServer[];
    runtime: Record<string, {
      connected: boolean;
      tools: number;
      resources: number;
      prompts: number;
      [key: string]: unknown;
    }>;
    degraded: boolean;
    error?: string;
  };
  [key: string]: unknown;
}

export interface BackupItem {
  name: string;
  bytes: number;
  mtime: number;
  kind: string;
  age_h: number;
  has_sha256: boolean;
}

export interface BackupResponse {
  generated_at: number;
  write_enabled: boolean;
  errors: string[];
  job: {
    running: boolean;
    started_at: number;
    last: {
      name: string;
      strategy: string | null;
      bytes: number | null;
      pruned: unknown;
      mirrored: boolean | null;
    } | null;
    last_error: string | null;
  };
  enabled: boolean;
  dir: string;
  keep: number;
  mirror_dir: string;
  items: BackupItem[] | null;
  latest: BackupItem | null;
  totals: { count: number; bytes: number } | null;
  disk: { total: number; used: number; free: number } | null;
  mirror: { configured: boolean; dir: string; readable: boolean };
}

export interface LogFile {
  name: string;
  size: number;
  mtime: number;
  current: boolean;
}

export interface LogLine {
  ts: string;
  level: string;
  logger: string;
  msg: string;
}

export interface LogWindow {
  file: string;
  lines: LogLine[];
  errors: string[];
  generated_at: number;
  size?: number;
  start_offset?: number;
  end_offset?: number;
  returned?: number;
  reset?: boolean;
  truncated?: boolean;
}

export interface PersonaSummary {
  name: string;
  description: string;
  default: boolean;
  effective_default: boolean;
  revision: string | null;
  mtime: number | null;
}

export interface PersonaDetail {
  name: string;
  description: string;
  default: boolean;
  effective_default: boolean;
  revision: string | null;
  body: string;
}

export interface PersonaListResponse {
  personas: PersonaSummary[];
  effective_default_known: boolean;
  effective_default: string | null;
  dir: string | null;
  write_enabled: boolean;
  group_personas: Array<{ group_id: string; persona: string }>;
  known_groups: string[];
}

export interface CronPayload {
  id?: string;
  kind: "agent_turn" | "reminder";
  name: string;
  message: string;
  target?: string;
  targets?: string[];
  // 编辑提醒：省略时保留原始参数；传 {} 清空；传对象整体替换。禁止回传脱敏占位符。
  params?: Record<string, unknown>;
  freq: "once" | "daily" | "weekly" | "weekdays" | "weekends" | "odd" | "even" | "monthly" | "custom";
  time?: string;
  date?: string;
  weekdays?: number[];
  day?: number;
  cron?: string;
  tz?: string;
  // 一次性提醒未改期时保留毫秒值；改期省略，由服务端按 date/time 和 tz 计算。
  once_at_ms?: number;
  trusted?: boolean;
  owner?: string;
  enabled?: boolean;
  delete_after_run?: boolean;
  revision?: string;
  base_revision?: string;
}

export interface CronJob {
  id: string;
  name: string;
  enabled: boolean;
  cron: string;
  tz: string;
  channel: string;
  to: string;
  targets: string[];
  delete_after_run: boolean;
  trusted: boolean;
  owner: string;
  once_at_ms: number;
  revision: string;
  message_len: number;
  last_run_at_ms: number;
  last_status: string;
  last_run: Record<string, unknown>;
  next_run_at_ms: number;
  [key: string]: unknown;
}

export interface CronReminder {
  id: string | number;
  kind?: string;
  cron?: string;
  target?: string;
  owner: string;
  enabled: boolean;
  next_run?: number;
  once_at_ms: number;
  tz: string;
  revision: string;
  [key: string]: unknown;
}

export interface CronAgentTurnDetail {
  id: string;
  kind: "agent_turn";
  name: string;
  message: string;
  target: string;
  targets: string[];
  owner: string;
  cron: string;
  enabled: boolean;
  once_at_ms: number;
  tz: string;
  delete_after_run: boolean;
  trusted: boolean;
  revision: string;
  message_len: number;
  channel: string;
  to: string;
  last_run_at_ms: number;
  last_status: string;
  last_run: Record<string, unknown>;
  next_run_at_ms: number;
  [key: string]: unknown;
}

export interface CronReminderDetail {
  id: string | number;
  kind: "reminder";
  schedule_kind: string;
  name: string;
  message: string;
  params: Record<string, unknown>;
  target: string;
  targets: string[];
  owner: string;
  cron: string;
  enabled: boolean;
  next_run?: number;
  once_at_ms: number;
  tz: string;
  delete_after_run: boolean;
  trusted: false;
  revision: string;
}

export type CronDetailResponse = CronAgentTurnDetail | CronReminderDetail;

export interface CronListResponse {
  jobs: CronJob[];
  reminders: CronReminder[];
  errors: string[];
  default_owner: string;
  superusers: string[];
}

export interface NudgeConfig {
  enabled: boolean;
  targets: string[];
  quiet_start: string;
  quiet_end: string;
  max_chars: number;
  hot_topics: boolean;
  memory_events: boolean;
  [key: string]: unknown;
}

export interface NudgeResponse {
  available: boolean;
  config: NudgeConfig;
  revision: string;
  targets: Array<{
    target: string;
    enabled: boolean;
    next_run: number | null;
    last_kind: string;
    last_sent_at: number;
    unanswered: number;
    pause_until: number;
    paused_until_user: boolean;
    last_skip_reason: string;
    disabled_reason: string;
    counts: Record<string, number>;
    failures: number;
    [key: string]: unknown;
  }>;
  hotspot: {
    enabled?: boolean;
    last_poll?: number;
    pending?: number;
    breaking?: number;
    week?: string;
    polls_today?: number;
  };
  events: Array<Record<string, unknown>>;
}

export interface NebulaCluster {
  tier: number;
  label: string;
  size: number;
  shown: number;
  x: number;
  y: number;
  z: number;
  [key: string]: unknown;
}

export type NebulaPoint = [number, number, number, number, number, string | number];

export interface NebulaResponse {
  generated_at: number;
  cache_ttl: number;
  tiers: Array<{ key: string; [key: string]: unknown }>;
  clusters: NebulaCluster[];
  points: NebulaPoint[];
  sampling: Record<string, number>;
  db: Record<string, number>;
  errors: string[];
}

export interface GroupStatsGroup {
  group_id: string;
  msgs: number;
  users: number;
  window_total: number;
  top: Array<{ user_id: string; nickname: string; msgs: number; pct: number }>;
  words: Array<{ word: string; count: number }>;
  hours: Record<string, number>;
}

export interface GroupStatsResponse {
  enabled: boolean;
  window: { start: string; end: string } | null;
  groups: GroupStatsGroup[];
  windows: Array<{
    key: "last" | "current";
    label: string;
    start: string;
    end: string;
    groups: GroupStatsGroup[];
  }>;
  generated_at: number;
  error?: string;
}
```

## 7. 静态来源与置信度

- 路由：`plugins/qq_agent_adapter/web.py`、`web_routes_core.py`、`web_routes_backup.py`、`web_routes_settings.py`、`web_routes_llm_provider.py`、`web_routes_search_provider.py`、`web_routes_mcp.py`、`web_routes_nudge.py`、`web_routes_personas.py`、`web_routes_cron.py`、`web_routes_reboot.py`。
- 前端：`plugins/qq_agent_adapter/web_page_parts/script_*.py`。
- 回归断言：`tests/test_web*.py`，另参考 `tests/test_mcp_web.py` 与 `tests/test_reboot.py` 的 Web 面用例。
- 响应装配：`web_overview.py`、`web_settings.py`、`web_backup.py`、`web_logs.py`、`web_nudge.py`、`web_personas.py`、`web_nebula.py`、`web_group_stats.py`、`cron_web.py`。

**置信度 high（静态阅读）；未执行生产请求，未验证线上部署覆盖程度。**
