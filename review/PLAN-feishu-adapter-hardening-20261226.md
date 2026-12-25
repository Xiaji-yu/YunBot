# 计划：飞书适配层可靠性加固

**日期**：2026-12-26
**状态**：用户已批准实施；P0–P3 已实现并通过门禁，发布 2.1.1 进行中；P4 暂缓
**范围**：仅 `plugins/feishu_agent_adapter/` 及相关飞书测试、`docs/feishu.md`；不改 QQ 行为，不改 Agent 引擎语义，不连接生产数据库。
**目标**：借鉴 OpenClaw / Hermes 的入站幂等、会话保序与处理中反馈，解决 YunBot 飞书适配层重启后重复处理、跨入口发送交错、长等待无反馈三个问题。

## 0. 方案依据与当前差距

调研基线：

- OpenClaw：`openclaw/openclaw@a413937d2621ad3ff6280420b20e4b77b12e6826`，`extensions/feishu/src/`。
- Hermes 官方飞书插件：`NousResearch/hermes-official-plugins@7828002508f90f974b9381c6c0dcc5a72e044526/feishu`，v2.1.3（README 声明）。
- 本地 `lark-oapi==1.10.0` wheel 静态阅读：`channel.py`、`driver.py`。

当前实现（static read，high）：

| 能力 | 当前状态 | 本轮处理 |
| --- | --- | --- |
| SDK 长连接 + 主 loop 桥接 | `transport.py` 已有独立线程与就绪检查 | 保留，不重构 |
| 消息防抖 | 共享 `Debouncer`，同 key runner 串行 | 保留，不改变合并语义 |
| 引擎并发上限 | `handler.py` 有 semaphore | 保留 |
| 同会话发送保序 | 无；群命令直发与正常回合可能交错 | P1 补齐 |
| 跨重启事件去重 | 仅 SDK 进程内缓存 | P2 补齐 |
| 处理中反馈 | 无 | P3 补齐表情回应 |
| 流式输出 | `engine.run()` 返回完整字符串；SDK 有 `channel.stream()` | P4 暂缓，先确认引擎接口 |
| 发送三态 / 不重发 | `outbound.py` 已有 sent/failed/uncertain 与 outbox | 保留为硬约束 |

**不照搬项**：OpenClaw 的发送自动重试、队列超时不取消任务、CardKit 私有更新协议；Hermes 的 pairing、云盘工具和审批产品语义。

## 1. 关键设计决策（默认建议，审核时可调整）

1. **去重只防重复执行，不做持久消息队列。** 已接受进入处理管线的事件落盘标记；崩溃时未完成事件不自动补跑，避免重复产生 LLM/工具副作用。这是有意缩小范围。
2. **去重存储用本地 SQLite，不用生产 PostgreSQL。** 文件默认 `data/state/feishu_seen.sqlite3`，创建权限 `0600`，WAL 模式；只保存标识、状态、时间，不保存消息正文。
3. **去重写失败时 fail-closed。** 当前事件不进入引擎，记录非敏感 WARNING；不能为了可用性退回内存去重后继续执行。
4. **队列只保序，不提供重发。** 同一会话的发送按提交顺序执行；失败或 uncertain 即结束该次投递，不把消息重新入队。
5. **处理中使用消息表情模拟 Typing。** SDK 1.10 没有 `TERMINATING` 消息类型；`add_reaction/remove_reaction` 可用，需从创建回执取 `reaction_id`。失败不影响主对话。
6. **流式为独立后续阶段。** 需要先确认 `AgentEngine` 的增量输出协议与各 LLM 后端覆盖，不能只改适配层。

## 2. 分阶段计划

```openui-lang
root = Stack([steps])
steps = Steps([
  {title: "P0 基线与回归用例"},
  {title: "P1 会话发送队列"},
  {title: "P2 持久化事件去重"},
  {title: "P3 处理中表情反馈"},
  {title: "P4 流式输出（待决策）"}
], "column")
```

### P0：基线与回归用例

- 记录当前 `tests/test_feishu_messages.py tests/test_feishu_transport.py tests/test_feishu_group_stats.py tests/test_feishu_image_render.py tests/test_platform_ids_and_feishu_acl.py` 的结果。
- 为新行为先写失败测试；确认不是现有替身已覆盖。
- 本阶段不改生产代码。

**验收**：新增测试在旧实现上按预期失败；既有飞书测试基线通过。

### P1：按会话串行的出站队列

**新增** `plugins/feishu_agent_adapter/outbound_queue.py`

- `KeyedQueue`：每个会话 key 一条 FIFO；不同会话并行。
- 接入点：`handler._send_reply`、`_send_plain`，以及 `FeishuPlatform.notify_superusers` 的出站调用，避免旁路绕过队列。
- 只包裹发送，不包裹引擎调用；保留现有防抖与并发上限。
- 所有出站仍走原 `outbound.send_text/send_image`，保持 30 秒超时、SDK `max_attempts=1` 与 outbox 三态。
- 新增 `FEISHU_OUTBOX_QUEUE_MAX_PENDING=64`：单会话排队达到上限时，新事件不调用引擎，直接以 `failed` 记账并记非敏感 WARNING。
- 停机：停止接新任务，在既有 shutdown deadline 内 drain；超时任务按 uncertain 记账，不重发。

**验收**：

1. 同会话两条发送，第一条阻塞时第二条不得开始；不同会话仍可并行。
2. 群命令与普通回复交错时，最终发送顺序与提交顺序一致。
3. 队列等待时间不计入重新计算的引擎总超时；引擎总超时仍为 `AGENT_TURN_TIMEOUT`。
4. `uncertain` 只调用一次发送，绝不重新入队。
5. 队列满不调用引擎；停机 drain 与超时路径有测试。

**新增测试** `tests/test_feishu_outbound_queue.py`

```bash
.venv/bin/pytest -q tests/test_feishu_outbound_queue.py \
  tests/test_feishu_messages.py tests/test_feishu_group_stats.py \
  tests/test_feishu_image_render.py
```

### P2：持久化事件幂等

**新增** `plugins/feishu_agent_adapter/seen.py`

- 以 `(app_id, event_type, event_id)` 为唯一键；有平台前缀的 chat_id 不参与去重键。
- 状态：`inflight` / `done`；同一事件并发到达时只有一个获得 claim。
- TTL 24 小时，启动及定期清理过期记录；磁盘状态默认最多保留 10,000 条。
- 接入 `transport._dispatch_to_main` 之后、`handler.handle_message` 之前；这样 SDK 回调桥、直接调用 handler 的测试和其他入口都经过同一道门。
- `handle_message` 正常返回（包括 ACL 拒绝、群命令处理、入防抖队列）后标记 `done`；未进入任何副作用前发生异常才 `release`，不在引擎失败后自动重跑。
- SQLite 不可用/写失败：当前事件丢弃并告警，不调用引擎，不影响 QQ；启动不因去重文件损坏而崩溃，损坏文件隔离并告警。
- 不持久化防抖 payload，不承诺崩溃后消息不丢；文档明确这一限制。

**验收**：

1. 同一事件重复投递只调用一次 handler；两个并发 claim 只有一个成功。
2. 新进程从同一个 SQLite 文件加载后，仍能抑制重复事件。
3. `done` 不重复处理；副作用前异常释放后可重新 claim；引擎异常不自动重跑。
4. 未授权用户和群命令也消耗去重记录，不会反复触发拒绝/命令。
5. SQLite 写失败时 handler 调用次数为 0；文件内容不含消息正文。
6. 过期清理与容量上限有确定性测试，不依赖真实时钟等待。

**新增测试** `tests/test_feishu_seen.py`（全部使用临时目录 SQLite）

```bash
.venv/bin/pytest -q tests/test_feishu_seen.py tests/test_feishu_transport.py \
  tests/test_feishu_messages.py tests/test_platform_ids_and_feishu_acl.py
```

### P3：处理中表情与结束清理

**新增** `plugins/feishu_agent_adapter/presence.py`

- 默认 `FEISHU_PRESENCE=1`；仅在通过 ACL、且事件确有引擎工作时启用。
- 引擎开始前对触发消息 `add_reaction("TERMINATING")`，从回执保存 `reaction_id`；正常结束、异常、超时、取消时尽力 `remove_reaction`。
- 表情请求有独立短超时（建议 5 秒），失败只记日志；不得延长用户回复总时限。
- 同一消息避免重复添加；防抖合并使用最后一条可回应的触发消息作为锚点。
- 表情请求不写 outbox、不视为用户消息发送、不触发重发。
- 若 SDK 回执无法提供 `reaction_id`，则本轮降级为不显示，不阻塞处理。

**验收**：

1. 处理中添加一次、结束移除一次；异常/超时/取消路径均清理。
2. 拒绝 ACL、非触发群消息、空消息不添加表情。
3. 表情接口失败/超时不改变主回复结果与发送次数。
4. 合并消息只对最终锚点添加一次。
5. 关闭开关后无表情调用。

**新增测试** `tests/test_feishu_presence.py`

```bash
.venv/bin/pytest -q tests/test_feishu_presence.py \
  tests/test_feishu_messages.py tests/test_feishu_group_stats.py
```

### P4：流式输出（本轮默认不做，需单独确认）

已核实 `lark-oapi 1.10.0` 的 `FeishuChannel.stream(to, {"markdown": producer}, opts)` 基于 CardKit 预分配卡片实现，不需要自己实现卡片协议；但 `agentcore/loop/engine.py` 的 `AgentEngine.run()` 目前只返回完整文本，没有增量回调。

实施前置门槛：

1. 确定 `AgentEngine` 的增量输出协议，且 QQ 不改变默认行为。
2. 覆盖 OpenAI 兼容 / Anthropic / Gemini / Ollama 的后端转发测试。
3. 明确工具调用期间如何呈现“思考中”，工具产生的图片/文件如何收尾。
4. 明确流开始失败、中途失败、最终文本不一致时如何收敛与记账，保持 uncertain 不重发。

**验收方向**：流失败降级为一次纯文本最终回复；同一逻辑回复不重复发送；最终可见文本与引擎结果一致；QQ 全量测试通过。

## 3. 全量门禁与交付

每个阶段完成后运行相关测试；P1–P3 全部完成后运行：

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check agentcore plugins tests bot.py scripts
.venv/bin/pyright
.venv/bin/python scripts/check_review_docs.py
```

- 同步更新 `docs/feishu.md`：新增配置、去重文件位置、TTL、队列上限、表情开关与已知限制。
- 新测试必须实际失败过并精确还原；证据区分 `verified` / `high` / `unknown`。
- 不自动 commit/push；交付时展示 diff、测试摘要与未验证项。
- 所有数据库/网络测试使用替身或隔离 scratch 环境；禁止连接、探测或读取生产库 DSN。

## 4. 实施结果（2026-12-26）

用户已确认 P0–P3 范围并要求实施后按流程发布 2.1.1；以下为实际落地与验证证据。

| 阶段 | 产物 | 验证（verified） |
| --- | --- | --- |
| P0 | 既有飞书基线；新增队列/表情测试先在旧实现上失败，再还原 | 基线 50 passed；新增测试确认旧实现不添加表情、无队列行为 |
| P1 | `outbound_queue.py`；接入 handler 普通回复/群命令与 `notify_superusers` | 队列 7 passed；相关飞书回归 56 passed（一次 transport 受并行写文件影响超时，复跑通过） |
| P2 | `seen.py`；transport 在 handler 前 claim/done/release | seen + transport + queue 31 passed；重复运行 24 passed，确认测试库隔离 |
| P3 | `presence.py`；handler 在引擎工作区间添加/清理，close drain | presence 37 passed；messages 54 passed；取消路径不延长回合时限有集成断言 |
| 文档 | `docs/feishu.md`、`.env.example`、Web settings_spec、CHANGELOG、README/配置/运维文档 | 飞书相关 8 个测试文件 113 passed |

全量门禁：非 PG `pytest -q -n 4 --dist loadfile -m 'not pg and not perf'` 首次
6342 passed / 1 xfailed / 1 failed，唯一失败为配置键计数文档漏改，修复后该用例通过；
`--write-stats` 重新生成 BACKLOG 为 177 文件 / 6470 收集（6345 通过 + 124 跳过 +
1 xfailed），随后 `scripts/check_review_docs.py --check-stats` 全部通过。
`ruff check .`、`ruff format --check agentcore plugins tests bot.py scripts`、
`pyright` 均通过。

实现补充：表情移除在取消时转入有界后台任务并保持同消息去重，`handler.close`
等待清理；去重打开失败 fail-closed，取消发生在副作用之后时保留 `inflight`，
不会释放后重跑。SQLite 去重只隔离本地产物，未连接生产库。

发布前审查又发现并修复四处问题，均补充先失败后通过的回归用例：

1. 生产启动只传 `channel_getter` 时表情没有可用 channel；`Presence` 现支持惰性 getter。
2. 排队调用方被取消会连带到在途前驱；队列改为 `shield(previous)`。
3. 群统计与图片技能存在绕过队列的发送入口；现已统一按同一 `chat_key` 提交，满/关闭时降级文本。
4. `handler.close` 超时会跳过 transport 关闭；改为共享截止时间并在 `finally` 强制停止 transport。

最终门禁（verified）：8 个飞书测试文件 118 passed；非 PG 全量 `pytest -q -n 4
--dist loadfile -m 'not pg and not perf'` 为 **6350 passed / 1 xfailed**，串行审计
实测为 6352 passed（与 BACKLOG 统计一致）；
`ruff check .`、`ruff format --check agentcore plugins tests bot.py scripts`
（457 files）与 `pyright`（0 errors）全部通过。后续新增回归会使
`check_review_docs.py --check-stats` 的统计块需要同步，最终数字以 BACKLOG 为准。

**未验证（unknown）**：未在真实飞书租户联调 reaction 权限与重投；流式卡片（P4）
未实施；生产服务未重启、未部署。

## 5. 审核结论（实施前）

- [ ] 同意 P0–P3 作为本轮范围，P4 暂缓。
- [ ] 同意 SQLite 文件去重、写失败丢弃当前事件。
- [ ] 同意单会话队列上限 64，超限不调用引擎。
- [ ] 同意用消息表情模拟输入状态，默认开启。
- [ ] 其他调整：________________

## 6. 本次已核实事实

- `agentcore/outbox.py` 明确不做持久发送队列，uncertain 绝不重发。
- `plugins/agent_runtime/debounce.py` 已保证同 key runner 串行；P1 解决的是引擎之外的其它发送入口。
- `lark-oapi 1.10.0` wheel 中存在 `add_reaction` / `remove_reaction` 与 `channel.stream(markdown producer)`；未在真实飞书租户联调。
- SDK 结论来自 `lark-oapi==1.10.0` wheel 静态阅读；后续本地测试环境已通过 `uv sync --extra dev` 安装该版本，未进行真实租户联调。
