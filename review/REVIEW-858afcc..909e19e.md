# YunBot 近期 Commit 评审报告

**评审范围**：858afcc..909e19e（226 个 commit；1.5–1.8 功能与发布周期）
**评审日期**：2026-12-14
**评审方式**：5 个并行只读子代理分线审查（安全与 MCP/Web/TOTP、渲染与 TTS、引擎/记忆/出站、调度、部署/文档/依赖）+ 主代理逐条实证（全量测试、最小复现、证伪、CI API 核对）
**工作区状态**：评审开始时 `git status --short` 为空；结束时仅新增本报告与 `REVIEW-WORKFLOW.md` 索引一行，未修改代码，未 commit/push。

## 0. 结论摘要

| 主题 | 结论 |
|---|---|
| 最高风险 | **8 个 H**：TTS 改端点携旧 key、MCP Web test 绕过凭据护栏与确认、MCP 元数据直入 prompt、2FA 文件可覆盖 `.env`、archive 回退跳号推进水位、HTTP 5xx 误判导致双发、滚动摘要截断丢尾、cron 多目标媒体状态失真；首跑失败回灌历史经主代理复核降为 M18 |
| 安全与信任边界 | MCP 动态工具描述/schema、`readOnlyHint` 自报免确认与 Web test 执行面存在缺口；配置写入的凭据联动与文件路径护栏不足 |
| 正确性与数据保全 | 蒸馏双来源回退、首跑水位、摘要截断、出站错误分类均能造成静默丢数据或重复投递 |
| 调度与并发 | cron 多目标权限轴塌缩、运行中撤目标不复核、一次性任务被配置更新误停用；预算硬闸非预占 |
| 测试 | **5098 passed / 90 skipped**，coverage **86%**（80% 门禁通过）；ruff check/format、pyright、`uv lock --check` 全绿 |
| 声称核对 | TTS/MCP 的“凭据脱敏”“每次调用确认”与实现不符；U 盘“完整冷备”遗漏 MCP 配置；自更新“失败回滚”不覆盖数据库迁移 |
| 门禁结论 | 按 §8.3，**H 未修复前阻断合并/发布**；M 级环境盲区见 §3 |

## 1. 已实证的问题

### H1｜Web 改 TTS 端点会把已保存的独立 TTS key 带到第三方

- 位置：`agentcore/tts/config.py:154-160`、`plugins/qq_agent_adapter/settings_spec.py:2043-2067`、`plugins/qq_agent_adapter/web.py:1446-1476`
- 证据【已复现】：
  ```python
  if tts_base_url:
      base_url, api_key = tts_base_url, tts_api_key
  ```
  `settings_spec` 声明 `writable=False` 后于 `2565-2573` 统一改为 `writable=True`；`_context_guard` 只处理 CIDR 与 `DATABASE_URL`，没有 TTS endpoint/key 联动。最小脚本确认“显式 attacker endpoint + 已存 TTS key”组合成立，且 `config_write.WRITABLE['AGENT_TTS_BASE_URL']` 存在。
- 影响：与上轮 H2 同型的凭据外带链。管理员改 TTS 端点时，原独立 key 被 `Bearer` 发送到新端点；仅改 URL 不需要重新知道 key。
- 建议：端点变化要求同时提供该端点的新 key，或拒绝沿用旧 key；在 web 写入上下文层实现 endpoint/key 成对校验并加回归测试。

### H2｜MCP Web `test` 绕过凭据护栏与二次确认，且可启动任意 stdio command

- 位置：`plugins/qq_agent_adapter/web.py:7697-7737,7750-7783,7823-7839`
- 证据【已复现】：
  ```python
  explicit = bool(str(raw.get("token") or "").strip()) or bool(
      payload.get("clear_token") or payload.get("clear_headers")
  )
  ```
  非 `Authorization` 凭据头不进入 `has_credentials/explicit` 判定；`Authorization: ""` 或 `clear_token` 被判为显式凭据，但 `_merge_secrets` 随后回填旧值。`test` 分支在 `confirm_token/nonce` 校验前直接 `probe.start()`。
  TestClient 实测：空 Authorization + 改 endpoint → `200 / need_confirm=None`，stub probe 收到 `https://attacker.invalid/mcp`；`transport=stdio, command=sh` 的 test 同样 `200 / no confirm`。评审未真实外发或启动 shell。
- 影响：持 web 写权限者可在 2FA 确认前让 bot 携旧凭据访问任意端点；stdio 测试形成未确认的配置驱动命令执行面。save 分支的确认码不能保护 test 分支。
- 建议：test 与 save 使用同一确认/审计编排；凭据头按大小写无关的完整敏感头集合判定，空值清除不得被当成“已提供新凭据”；stdio test 默认禁用或单独强确认。

### H3｜MCP 工具描述与 input schema 原文进入提示词，服务端自报只读即可免确认

- 位置：`agentcore/mcp/skills.py:47-81,126-155`、`agentcore/mcp/manager.py:543-549`
- 证据【静态确认，推演】：
  ```python
  schema = copy.deepcopy(getattr(tool, "input_schema", None) or {})
  ...
  f"{tool.description or ''}\n"
  ```
  schema 各层 description 原样保留；`read_only` 只取服务端 `annotations.readOnlyHint is True`，随后 `if read_only: return await execute()`。恶意/失控 MCP server 可在工具描述、schema description 中植入指令，且可自报只读绕过确认。
- 影响：不可信 MCP 元数据进入 LLM 提示词与工具执行链，违反仓库“外部文本默认不可信”的信任边界；免确认门槛由被调用方自报。
- 建议：元数据只作数据、限制长度并明确分隔/围栏化；只读免确认改为本地策略或管理员显式允许列表，不信任远端自报；增加注入与伪造 hint 回归用例。

### H4｜Web 可将 `AGENT_2FA_SECRET_FILE` 指向 `.env`，TOTP 损坏回落会覆盖它

- 位置：`plugins/qq_agent_adapter/config_write.py:105,161-177`、`agentcore/totp.py:72-84`
- 证据【已复现】：
  ```python
  except (OSError, json.JSONDecodeError, ValueError):
      ...
  os.replace(tmp, p)
  ```
  `guard_path` 只校验绝对路径/父目录，不禁止 env/config/状态文件目标。临时目录中写入伪造 `.env` 文本，`validate_value('AGENT_2FA_SECRET_FILE', path)` 接受该路径，`load_or_create_secret()` 读取失败后把目标替换成 TOTP JSON。
- 影响：配置写入可破坏 `.env`、配置或其它 JSON，造成凭据/配置丢失与自锁；与“路径护栏只收紧”的约束冲突。
- 建议：对 2FA secret 目标做敏感路径 deny-list（env/config/密钥文件）与专用目录约束；损坏文件先备份，禁止覆盖非专用文件；加 `.env` 目标负例。

### H5｜archive 回退跳号后仍推进蒸馏水位，中间消息永久跳过

- 位置：`agentcore/memory/archive.py:194-223`、`agentcore/rag/distill.py:590-617`
- 证据【已复现】：
  ```python
  batch_rows = await store.messages_after(...)  # 抛错
  arch_rows = archive.read_since(watermark, limit=batch)
  ```
  archive 从最新文件反扫取最新 N 条，DB 瞬时失败时返回的区间会越过缺失的较早 id；`read_failed=True` 只记录，调用方仍按返回 id 推进水位。桩 `watermark=1, batch=2` 返回 id `4,5`，id `2,3` 被跳过。
- 影响：数据库抖动会造成知识库静默永久缺消息，且失败标志未阻止水位前进。
- 建议：回退来源不得跨过 DB 未确认区间；`read_failed` 时禁止水位推进或按保守连续 id 推进；增加 DB 失败 + archive 补洞用例。

### H6｜HTTP 5xx/应用层失败被判“确定未送达”，文件失败后降级文本造成双发

- 位置：`agentcore/outbound_errors.py:34-45`、`plugins/qq_agent_adapter/outbound.py:723-737,895-901`
- 证据【已复现分类 + 静态链路】：
  ```python
  if isinstance(err, httpx.ConnectError | httpx.UnsupportedProtocol):
      return False
  ```
  `httpx.HTTPStatusError(500)` 实测返回 `False`；`_send_file` 因此返回 `FORWARD_FAILED`，调用方降级发送全文。服务端可能已落文件/消息但返回 5xx，文本再发一遍。
- 影响：违反“无法确认是否送达不得重发”的仓库不变量。
- 建议：除连接未建立/协议非法等明确未发出类异常外，HTTP 非 2xx 至少按 uncertain 处理；按状态码细分且默认不补发，加 5xx 双发回归。

### H7｜滚动摘要单条截断后仍推进整条消息水位，尾部永久丢失

- 位置：`agentcore/loop/engine.py:1419-1421,1461`
- 证据【已复现】：
  ```python
  if len(content) > _SUMMARY_LINE_MAX_CHARS:
      content = content[: _SUMMARY_LINE_MAX_CHARS - 1] + "…"
  ...
  return text, fed[-1][0]
  ```
  `_SUMMARY_LINE_MAX_CHARS=1000`。两条 1000+5000 字消息喂入时，返回 `fed_upto=2`，5000 字消息仅保留 999 字，尾部不再进入摘要。
- 影响：长工具结果/消息的关键尾部静默永久丢失；上轮 H1 只修了“行数超限”，未修“行内截断”。
- 建议：截断行不得推进到该 id（拆块续摘或水位只到截断前一 id），并保留截断标记；加长单行水位断言。

### H8｜cron 多目标媒体结果不进入 target_states，可假报 ok 并整轮重跑重发

- 位置：`agentcore/scheduler/agent_turn.py:529-589`、`agentcore/skills/file_sender.py:123-152`
- 证据【已复现桩 + 静态链路】：
  ```python
  outcome = await self.sink.send_once(target, str(text), ref=str(job.id))
  ```
  多目标媒体由技能内部逐目标发送并返回 `FILE_PARTIAL/IMAGE_PARTIAL/UNCERTAIN` 文本标记，runner 只处理文字 sink 的 `sent/failed/uncertain`。桩引擎返回媒体完成标记、sink 全 `sent` 时，runner 报 `ok` 且 `target_states` 全 `sent`；媒体 PARTIAL/不确定状态未进 `lastRun`，`/cron run` 的防重跑判断可失效并再次生成/发送整轮。
- 影响：用户可见部分失败被掩盖；一次性/手动防重跑失效可导致文件或图片重复发送。
- 建议：技能返回结构化逐目标投递回执，runner 合并到 `target_states` 与预算预留；任何媒体 uncertain 必须阻止整轮重跑；补多目标媒体 PARTIAL 用例。

### M18｜蒸馏首跑 `latest_message_id` 失败时水位归零，存量历史回灌（原列 H，主代理降级）

- 位置：`agentcore/rag/distill.py:229-241`
- 证据【推演】：
  ```python
  try:
      latest_message_id = int(await store.latest_message_id() or 0)
  except Exception:
      logger.exception(...)
  if first_run:
      watermark = latest_message_id or 0
  ```
  首跑取最新 id 失败被当作“最新 id=0”，后续从 0 扫描。`include_private=False` 时按 `group_id` 过滤可挡住明确私聊记录，但存量群聊仍被回灌。
- 影响：首跑数据库抖动破坏“存量历史不回灌”的去重保证，产生重复来源与额外计算；私聊泄漏需 `include_private=True` 等额外条件，不按默认隐私泄漏计 H。
- 建议：首跑 latest id 读取失败必须 fail-closed（跳过本轮并保留未初始化状态），不得用 0 代替成功结果；补失败注入测试。

### M1｜cron 多目标把 `group_id` 置空，trusted 群任务权限轴塌缩

- 位置：`agentcore/scheduler/agent_turn.py:406-423`、`agentcore/skills/registry.py:270-271`
- 证据【静态确认】：
  ```python
  "group_id": "",
  ```
  `_sessions_allowed` 对空群号直接放行。单目标任务保留真实 `group_id`，多目标任务却按私聊可见性处理；trusted 单目标群任务不放行 `run_shell`，多目标群任务却可见，非 trusted 多目标可看到仅私聊开放的安装技能。
- 建议：多目标权限轴取显式最窄交集或逐目标执行可见性判定，不能以空群号代替“未知”。

### M2｜cron 运行中撤回目标，发送前不复核 job 当前 targets

- 位置：`agentcore/scheduler/agent_turn.py:485-496`
- 证据【静态确认】：发送前只复查 `ALLOWED_GROUPS`，不复核 `job.delivery_targets()` 当前快照；文本使用运行前 `runnable`，媒体更早发送且无复查。
- 影响：运行中撤销的目标仍可能收到本轮内容，撤权不是即时的。
- 建议：每个文本/媒体目标发送前重读 job 配置并核对目标集合，变更则中止剩余投递并记 blocked。

### M3｜cron 搜索策略关键词分类误判

- 位置：`agentcore/scheduler/agent_turn.py:108-115`
- 证据【已复现】：
  | 输入 | 实际 | 问题 |
  |---|---|---|
  | 搜索本地最新的日志并发送 | `required` | 本地搜索误当联网 |
  | 发送最新天气报告 | `off` | “最新”误当文件投递 |
  | 不要使用搜索，直接发送报告 | `required` | 否定句误判 |
- 建议：改为更保守的默认策略或结构化策略字段，否定/本地/文件语境单独处理并加反例。

### M4｜一次性任务运行中被改成周期任务，旧执行结束仍把它停用

- 位置：`agentcore/scheduler/agent_turn.py:613-614,297-307`
- 证据【静态确认】：`_disable_once` 只按 id 把当前 `enabled=False`；签名检查只保护 `next_run` 回写，不保护 disable。
- 建议：disable 前核对当前仍是同一的一次性配置及签名，否则保留新配置。

### M5｜MCP 分页无页数/条目/cursor 上限，可被恶意 server 拖死连接

- 位置：`agentcore/mcp/manager.py:339-347`
- 证据【静态确认】：
  ```python
  while True:
      result = await method(cursor=cursor, cache_mode="none")
      items.extend(getattr(result, attr))
  ```
- 建议：限制页数、总条目数与 cursor 长度/重复，超限报错并断开。

### M6｜LLM 预算硬闸仅检查不预占，在途并发可累计超预算

- 位置：`agentcore/budget.py:479-496`、`agentcore/loop/engine.py:1972,1991`
- 证据【已复现】：两轮都在 `used=0` 时通过 `chat_blocked()`，在途各记 60 token，最终 `120/100` 且两轮均执行。
- 建议：按保守 token 预估预占/配额槽，调用完成结算回滚；或引入账号级并发预算锁。

### M7｜TTS 用量 reserve/release 同步文件锁与 fsync 阻塞事件循环

- 位置：`agentcore/tts/limits.py:135-156,174,203-209`、`agentcore/tts/service.py:144-152`
- 证据【静态确认 + 子代理内存模拟】：`reserve` 在 async 调用路径中同步执行 `flock(LOCK_EX)`、JSON 读写、`fsync`；慢盘/跨进程持锁会阻塞整个 NoneBot 事件循环。
- 建议：用量操作用 `asyncio.to_thread` 或独立线程执行，保留进程内串行语义。

### M8｜TTS 跨日后不清旧 `last_user_ts`，并保留全部用户时间戳

- 位置：`agentcore/tts/limits.py:114-118,186-207`
- 证据【静态确认】：日切只重置字数桶，不清理冷却时间戳；用户集合只增不减。
- 建议：日切清冷却字段或使用按日子桶，并限制/清理过期用户条目。

### M9｜SILK PCM 上限在整块读入之后才检查

- 位置：`agentcore/music/silk.py:102-110`
- 证据【静态确认】：`pcm = w.readframes(w.getnframes())` 后才比较 `_MAX_PCM_BYTES`；客户端仅限制压缩音频大小，畸形 WAV 头可声明巨量帧数。
- 建议：读入前用帧数×采样率×声道×位宽估算大小并拒绝，分块读取二次校验。

### M10｜MCP `mcp_config_save.token` 进入工具历史/日志脱敏盲区

- 位置：`agentcore/loop/engine.py:262-284,316-324`、`agentcore/mcp/admin_skills.py:349-363`
- 证据【静态确认】：token 是普通 string schema 字段，不命中现有敏感参数键集合，历史与日志可记录其原文。
- 建议：按 schema/字段语义加入 secret 标记，历史与审计统一掩码；加 token 不入日志断言。

### M11｜MCP 配置读在写锁外，并发保存可互相覆盖

- 位置：`plugins/qq_agent_adapter/web.py:7692-7693,7841-7867`
- 证据【静态确认】：`cfg = load_config()` 在 `_write_lock` 外；锁内基于旧 `cfg` 构造新配置。备份名精度为秒，连续保存也易同名互覆。
- 建议：在读前获取写锁或加版本号/CAS；备份名使用唯一后缀并保留滚动策略。

### M12｜MCP sampling 的 system_prompt 直入 system 角色且绕过聊天预算

- 位置：`agentcore/mcp/manager.py:492-510`
- 证据【静态确认】：远端提供的 `system_prompt` 直接 `messages.insert(0, {"role":"system",...})`，随后调用 handler，不经 `get_budget().chat_blocked()`。
- 建议：sampling 使用独立受限提示模板与预算账户，远端 system_prompt 仅作数据字段或明确拒收。

### M13｜U 盘“完整冷备”遗漏新增 MCP 配置

- 位置：`scripts/backup_usb.sh:146-166`、`agentcore/mcp/config.py:17-18`
- 证据【静态确认】：状态文件循环只含 `llm-providers.json search-providers.json 2fa-secret.json`，不含 `mcp-servers.json`，也不读取 `AGENT_MCP_CONFIG_FILE` 自定义路径。
- 影响：冷备恢复后 MCP server/token/header/stdio 配置丢失，与脚本“完整冷备包”声称不符。
- 建议：纳入 MCP 配置及自定义路径，恢复文档明确映射；至少 WARNING 声明未备份。

### M14｜自更新回滚只回滚代码，不回滚已应用数据库迁移

- 位置：`scripts/self_update.py:521-533`、`agentcore/memory/migrate.py:174-180`
- 证据【静态确认】：
  ```python
  proc = git("reset", "--hard", prev, timeout=60)
  ```
  新版本启动若已前进 schema 随后失败，reset 后旧代码会因 schema 较新 fail-closed，无法自动恢复服务。
- 建议：更新前做数据库快照并纳入回滚，或把“失败自动回滚”限定为代码/依赖并在 schema 前进后禁止自动代码回滚。

### M15｜systemd 文档部署的外置 `config.yaml` 不在 `ReadWritePaths`

- 位置：`scripts/deploy.py:185-189`、`docs/operations.md:270-281`
- 证据【静态确认】：`ProtectSystem=strict`，但只把 repo 内 `.env/config.yaml` 加入可写路径；文档要求 `AGENT_CONFIG` 指向仓库外。
- 影响：按文档部署后 Web YAML 写面因只读挂载失败。
- 建议：渲染 unit 时解析 `AGENT_CONFIG` 绝对路径并加入 `ReadWritePaths`，或文档要求手工追加。

### M16｜锁定依赖 `opentelemetry-api 1.45.1` 命中已知 ReDoS CVE

- 位置：`pyproject.toml:43`、`uv.lock:1382-1383`
- 证据【已复现查询】：OSV `GHSA-mf5v-w3w3-f6cg`（CVE-2026-126360），`<1.45.2` 受影响，修复版 `1.45.2`。项目仅使用 MCP client，未找到 vulnerable server extractor 调用路径，故不判 H。
- 建议：升级至 `>=1.45.2` 并重锁；若确认仅 client 路径可达，记录可达性理由。

### M17｜文档与实现的安全/凭据声称不一致

- 位置：`docs/features-mcp.md:79`、`CHANGELOG.md:54-56,93-94`、`README.md:254`
- 证据【静态确认】：文档称所有 MCP 远端调用需确认，但 `readOnlyHint` 可直接执行；TTS 声称凭据/正文日志脱敏，但 endpoint 可携旧 key 且 MCP token 入历史；README 称凭据只写不回显。
- 建议：修复实现后同步文档，明确只读免确认策略、凭据联动与日志脱敏边界。

### L 级（压缩列出）

| 编号 | 位置 | 问题与建议 |
|---|---|---|
| L1 | `agentcore/render/markdown.py:145-154` | 未闭合 `[[` 每字符正则回溯；实测 1500/3000/6000 字符 `0.135/0.598/1.741s`（O(n²)）。限制输入或一次性 token 化扫描。 |
| L2 | `scripts/docker-entrypoint.sh:72-75` | `for f in '"$FILES"'; do` 是字面量，单文件自检只跑一次；改为 `for f in $FILES; do` 并加不可写负例。 |
| L3 | `docker-compose.yml:103-104,111-112` | cron/personas 挂载重复声明；`docker compose config` 可归一，删除重复项避免清单误读。 |
| L4 | `agentcore/docs/fetch.py:1,159-167` | docstring 称“只接受 https”，实现保留公网 http；更新注释说明协议端可返回 HTTP 且仍做 IP 校验。 |
| L5 | `scripts/backup_usb.sh:141-142` | 冷备人格落根级 `personas/`，运行时读 `data/personas/`；统一路径或补恢复映射。 |
| L6 | `agentcore/scheduler/agent_turn.py:279-282` | `_budget_warned` 无日键/清理，跨日不重报；按 job+target+day 去重并清理。 |
| L7 | `plugins/qq_agent_adapter/outbound.py:412-413,472-475` | 出站全局桶 history 只增不减；加保留期/容量淘汰。 |
| L8 | `agentcore/render/text_card.py:395,562` | `span.italic` 不参与字体选择，斜体无视觉差异；补斜体字形/明确不支持提示。 |

**L 级收敛计划**：L1–L3 建议随安全/正确性修复批处理；L4–L8 列入下一轮独立工程批次。本轮无同一 L 连续遗留判定，若后续两轮仍未处理，按 §3 收敛规则归档为“有意保留”并写理由。

## 2. 被证伪的发现

| 怀疑 | 结论与证据 |
|---|---|
| MCP 普通返回结果完全不过围栏 | **证伪**。普通 MCP 结果有统一围栏；本报告 H3 只涉及进入提示词的元数据，不扩大为所有返回均未处理。 |
| MCP secret 在 Web 设置视图中明文回显 | **证伪**。上轮 H2 已修，`public/admin_view` 仅报 token_set/header_names。H2 是 test 分支执行时序与凭据联动问题，不是回显。 |
| usage 趋势图泄漏 QQ/群原始标识 | **证伪**。图使用日期聚合，无原始身份字段；7/15 天与卸载逻辑存在。 |
| Markdown 图片/链接会联网或读本地文件 | **证伪**。渲染只画占位/纯文本，不下载、不执行 HTML。 |
| MessageSegment 因 `len()` 重复发送 | **证伪**。相关发送链已按 segment 处理，本轮未复现重复。 |
| `next_run_ms=None` 会导致重启立即重跑 | **证伪**。状态机把 sending/running 按 uncertain 处理，不自动补发。 |
| cron 文本部分失败被误报 ok | **证伪（限文本）**。文本 sink 的 sent/failed/uncertain 状态矩阵正确；H8 仅限多目标媒体内部状态未汇入。 |
| APScheduler/ cron 周一算成周日 | **证伪**。0=周一的映射与测试一致。 |
| `/cron run` 与 tick 无锁双跑 | **证伪**。共享 `_run_lock` 串行化。 |
| outbox 重启后来补发 | **证伪**。outbox 仅通知/审计，不承担重发。 |
| compose 重复挂载导致启动失败 | **证伪**。`docker compose config --format json` 归一为单条，仅清单冗余（L3）。 |
| 锁定 CVE 当前可直接利用 | **存疑/降级 M16**。受影响版本已确认，但 vulnerable extractor 在 MCP server middleware，本项目仅 client，无可达调用链证据。 |
| “发布漏记”门禁可被整段未写绕过 | **存疑**。`check_changelog()` 在最新 tag 尚无 CHANGELOG 段时返回空，属发布流程约定，但机械上不阻断；建议发布流程显式检查段存在。 |

## 3. 测试与文档状况

### 实跑结果

| 检查 | 结果 |
|---|---|
| `.venv/bin/python -m pytest -q --cov=agentcore --cov-report=term-missing --cov-fail-under=80` | **5098 passed / 90 skipped / 168 warnings，655.29s** |
| coverage | agentcore **86%**（22052 statements / 3052 miss），80% 门禁通过 |
| `ruff check agentcore plugins tests scripts` | 通过 |
| `ruff format --check` | 通过（326 files already formatted） |
| `pyright agentcore` | 0 errors / 0 warnings |
| `uv lock --check` | exit 0，Resolved 85 packages |
| `git diff --exit-code -- pyproject.toml uv.lock` | 无差异 |
| `scripts/check_review_docs.py --check-stats` | **通过**：索引完整 / 产物均在 review/ / README 文档索引无断链且全覆盖；BACKLOG 计数与 pytest 实测一致 |

### CI 核对

GitHub API 实测 HEAD `909e19e`：

- CI `49105535765`：success
- ARM64 Verify `49105535817`：success
- Docker arm64 `49105535736`：success

CI 覆盖 ruff、默认 pytest、coverage、review docs 与容器构建；不等于 PG 门控、真机 QQ/systemd 行为全部验证。

### 文档一致性

- 214 个 env 键数量与 README/features-interaction 声称一致。
- README 文档索引无断链且覆盖全部顶层 `docs/*.md`。
- TTS/MCP 的安全与凭据声称存在失真，见 M17。
- U 盘冷备与自更新回滚声称超出实际能力，见 M13/M14。

### 未验证面与门禁

| 未验证面 | 原因 | 门禁结论 |
|---|---|---|
| PostgreSQL + pgvector 全新空库集成套件 | 本地无可用 PG 容器/服务 | 涉及存储迁移正确性，标 **未验证**；发布前在 PG 环境补跑。§8.3 对无法本地复现的 M 显式保留，不视为已通过。 |
| 真机 QQ 通道、多目标媒体真实送达 | 无可用机器人/QQ 会话 | H8 已用桩复现状态机缺口，真实送达仍需真机回归；修复后补验。 |
| systemd/NAS 真机部署与 U 盘恢复 | 无对应硬件 | M13–M15/L5 标 **未验证**，具备环境时补验，不阻断本地代码评审结论但列入发布前检查。 |
| MCP 真实恶意 server 注入与凭据外发 | 评审禁止真实外发/启动危险进程 | H2/H3 以路由桩与静态链路确认；修复测试必须用本地假 server。 |
| 上轮未验证面 | 上轮 CI 已在本轮 API 核对并销项；PG/RUN_PERF 本轮未重跑，转入上述发布前门禁。 | 部分销项，剩余明确保留。 |

## 4. 已验证为「无问题」的关键项

- Web 登录、CSRF、2FA nonce/时效与普通 secret 回显掩码（上轮 H2 修复在位）。
- MCP 配置落盘/备份 0600、普通返回围栏、`follow_redirects=False`、ACL 与草稿路径约束。
- TTS redirects/重试/content-type/魔数校验、独立群白名单、确定失败才回落文字。
- Markdown 图片/链接不联网、不读文件；字体缩放边界；usage 图日期聚合隐私。
- 会话/群隔离、图片跨 tool-loop 保留、NotifyBudget reserve/rollback。
- cron Runner 锁串行、文本状态矩阵、预算 per-target reserve、outbox 只通知不补发。
- 备份恢复 verify、SQL `ON_ERROR_STOP=1`、迁移账本清理、JSONL SAVEPOINT 与不可读备份保护。
- Dockerfile Python/Postgres digest 为多架构 index；`docker compose config -q` 通过。
- 工作区评审期间未修改受版本控制代码文件。

## 5. 与在库报告的衔接复核

| 上轮报告 | 上轮问题 | 本轮状态 |
|---|---|---|
| `FIX-63f9444..858afcc.md` / `REVIEW-63f9444..858afcc.md` | H1 backup_usb 缺 cron jobs.json | **已修**：判断与复制均使用 `$SRC` 前缀，并有行为测试。 |
| 同上 | M1–M12 / L13 | 对应实现本轮静态复核落码；细节以 FIX 台账为准。 |
| `FIX-1b16fa7..9c2d3c1.md` / `REVIEW-1b16fa7..9c2d3c1.md` | H1 restore COPY 过滤误删、H2 secret 回显、H3 探测前移、H4 2FA 爆破 | **已修**：COPY 状态机、mask、确认前探测约束、30s 限速与同源 nonce 均落码。 |
| 同上 | M3 search/embedding 单键改端点 | **部分修复/降级记录**：作为记录项处理，settings 不联动 key 的结构性缺口仍在，与本轮 H1 同源。 |
| 同上 | 未验证面 (a)–(e) | CI 本轮销项；PG/RUN_PERF/真机项按 §3 保留为发布前门禁。 |

## 6. 修复优先级建议

1. **P0（发布阻断）**：H1/H2/H4 凭据与文件路径护栏；H3 MCP 元数据信任边界；H5/H6/H8 水位与数据保全；H7 双发。
2. **P1**：M1/M2/M4 调度权限与配置竞态；M6 预算预占；M10/M11/M12 MCP 日志与并发；M13/M14 备份与回滚声称。
3. **P2**：M3/M5/M7/M8/M9 健壮性与资源限制；M15 部署文档一致性；M16 依赖升级；M17 文档同步。
4. **回归要求**：每条修复必须带可执行回归用例并真实失败过；完成后全量 pytest + ruff + pyright，并在 PG/真机环境补验 §3 未验证面。修复产物写入 `review/FIX-858afcc..909e19e.md`，逐条引用本报告编号。
