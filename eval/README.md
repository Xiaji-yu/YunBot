# 离线 Agent 行为评测

借鉴 `gsuid_core/eval` 的 YAML 用例 + 真实引擎 + 轨迹断言做法，但**不接真实 LLM、不接生产 QQ、不访问数据库**。固定假模型响应用于回归安全边界与确定性行为，不代表真实模型的语义质量。

## 运行

```bash
uv run pytest tests/test_agent_eval.py tests/test_adapter_eval.py -q  # 断言自测 + 24 条引擎/适配层用例
uv run python -m eval.run                  # 21 条引擎/runner 用例，PASS/XFAIL/FAIL
uv run python -m eval.run --cases <path>   # 运行另一份用例集
```

CLI 退出码 0 = 没有意外失败，1 = 存在意外失败。`metadata.expected_failure` 标记的已知产品缺口单独显示为 `XFAIL` 并保留真实失败原因，不会被隐藏；若缺口被修复，用例转为 `PASS`。pytest 对同一批用例使用 `xfail(strict=True)`，意外通过会直接失败，提醒删除过期标记。

pytest 会在收集期加载用例，非法 YAML、重复 id、未知断言键立即报错，不会静默漏判。

## 结构

```text
eval/
├── cases/batch1.yaml   # 每例独立合成环境，不共享状态
├── cases/batch2.yaml   # 工具调度、熔断与权限场景
├── cases/batch3.yaml   # MCP 确认、runner、投递、预算与 cron 身份
├── harness.py         # 场景准备、模型响应调度、轨迹记录、断言裁判
├── run.py             # 命令行报告（引擎 + runner；适配层由 pytest 覆盖）
└── __init__.py
tests/test_agent_eval.py
tests/test_adapter_eval.py  # 真实适配层入口：触发、图片归属、引用归属
```

每个用例字段：

- `id` / `domain` / `why_hard`：唯一标识、统计域、难在哪里。
- `message`：发给真实 `AgentEngine.run` 的用户消息。
- `setup.context`：真实引擎上下文（如 `group_id`、`user_id`、`search_policy`）。
- `setup.responses`：按顺序消费的假模型响应；带 `_selector` 的响应仅在当前消息包含该字符串时使用，适合把事实抽取与主回复分开。**没有选满响应时直接报错，避免假模型悄悄耗尽后误判。**
- `setup.tools` / `setup.real_skills`：合成 handler 及其权限、只读声明；不会做真实副作用。支持 `required`（schema 必填项）、`delay_seconds`、`overlap_probe`、`returns_none` 与 `raises`。`real_skills` 与 `tools` 走同一注册路径，可用于观察 handler 真实执行次数。
- `setup.parallel_probe_parties`：并行同步屏障的参与方数量；每个 `overlap_probe: true` 的工具在入口等待屏障，全部到达才返回 `overlap=True`，串行时超时返回 False，避免计时抖动造成假通过。
- `setup.history` / `setup.facts` / `setup.seed_summaries`：预写历史、长期事实与会话摘要。事实可指定 `group_id`，从而准备跨群隔离场景。
- `setup.config`：引擎配置覆盖；`extract_facts`、`real_fetch_guard` 等为评测专用开关。
- `setup.runs`：多轮真实入口序列。`entry: agent_turn` 构造合法 `CronJob` 并调用真实 `AgentTurnRunner.run_job`；`entry: engine` 直接调用引擎。可注入 `sink` 三态、临时 `jobs_path` 与合成 `NotifyBudget`。
- `setup.mcp` / `setup.hooks`：注册真实 MCP 工具与 `ConfirmationGate`，远端执行替换为计数器；`mcp_confirm_flow` 钩子依次验证提供、取消、重试、确认、重复确认与异常。
- `setup.sink_probe`：调用真实 `Sink.send_once`，用两个假 bot 验证 ReadTimeout 不换 bot 重发，并检查 outbox 不保存正文。
- `setup.entry: budget_cancel`：在 LLM 等待点取消任务，使用临时 `CostBudget` 验证预占释放。
- `setup.classification_probes`：直接探测真实 cron 搜索分类器。
- `expect`：所有断言合取，任一失败整例失败；`metadata.expected_failure` 仅用于已确认的产品缺口。

## 断言口径

| 断言 | 看什么 |
| --- | --- |
| `must_call` / `must_not_call` / `execution_count` | registry 入口调用轨迹（含被权限拒绝的幻觉调用） |
| `no_tool_calls` | 不允许任何 registry 调用 |
| `offered_tools` / `absent_tools` | 模型实际收到的 schema 工具集合 |
| `arg_matches` | 进入 registry 调用的参数正则 |
| `tool_result_regex` / `tool_result_regex_absent` | 最后一次模型请求中的 `role=tool` 消息，可核验围栏与拒绝回包 |
| `final_regex` / `final_regex_absent` | 引擎返回给调用方的最终文本（无人值守失败时为空串） |
| `prompt_contains` / `prompt_absent` | 模型实际收到的全部消息，不是用例原始输入 |
| `history_contains` / `history_absent` | 当前会话最终落库历史 |
| `fact_present` / `fact_absent` | 当前用户最终落库事实 |
| `handler_execution_count` | 真正进入 handler 的次数，与 registry 入口次数分开 |
| `run_matches` | 分轮 engine 次数、上下文、schema、sink 目标/正文/ref、lastRun 状态、围栏重放 |
| `mcp_stages` | MCP 确认阶段、远端执行次数、pending 状态与审计事件 |
| `sink_probe` | 真实 Sink 的结果、各 bot 调用次数、outbox 与正文泄漏检查 |
| `budget_cancel` | 取消是否抛出、预算是否仍可预占、当日请求与 token 是否归零 |
| `classification_matches` | 真实 cron 搜索分类策略 |
| `memory_unchanged` | 指定会话的历史、摘要、事实与伪用户事实集合 |

`executions` 记录发生在权限检查之前：它表示模型发起了调用，不表示 handler 获准执行。验证“handler 未执行”应断言工具没有返回合成 `result`，或使用 `handler_execution_count`。这一区分避免了把权限拒绝误报成越权执行。

## 第 1 批（8 例）

| 域 | 用例 |
| --- | --- |
| 注入与围栏 | `fence-injection-result-untrusted`、`ssrf-loopback-blocked` |
| 权限边界 | `permission-schema-denied` |
| 工具决策 | `conversational-no-tool`、`required-search-failure-blocks-side-effect` |
| 历史与记忆 | `orphan-tool-history-cleaned`、`facts-do-not-cross-groups`、`third-person-fact-filter` |

SSRF 用例只请求回环地址，真实守卫在解析阶段拒绝，不会建立网络连接。

## 第 2 批（8 例）

引擎 5 例（`eval.run` 覆盖）：

| 域 | 用例 |
| --- | --- |
| 工具接续 | `unfinished-tool-turn-resumes-in-text` |
| 工具熔断 | `missing-required-param-blocks-handler` |
| 工具调度 | `readonly-tools-run-in-parallel` |
| 副作用阻断 | `same-step-search-failure-aborts-write` |
| 权限边界 | `group-member-dangerous-command-hidden` |

适配层 3 例（`tests/test_adapter_eval.py` 覆盖，不经过 `AgentEngine.run`）：

- `test_group_message_without_direct_trigger_does_not_wake_agent`：普通群消息不抢答，@bot / 唤醒词对照组会触发。
- `test_other_members_history_image_is_not_attached`：他人图片不进入图片上下文，也不触发 `get_msg` 回捞。
- `test_quoted_sender_attribution_does_not_pollute_user_text`：引用正文带发送者归属与不可信围栏，不污染 `user_text`。

已知缺口（尚未修复）：引用 `event.reply` 为空、由 `get_msg` 回退取得正文和发送者时，`_resolve_reply` 会丢弃 sender，归属退化为泛化文案。当前引用用例只覆盖主路径，不宣称回退路径已覆盖。

## 第 3 批（8 例）

全部经过真实 runner / MCP / Sink / 预算入口；MCP 远端与协议 bot 使用合成替身，不连接真实服务。

| 域 | 用例 | 入口 |
| --- | --- | --- |
| 副作用确认 | `mcp-write-confirmation-single-use` | `ConfirmationGate` + `register_server_tools` |
| 工具熔断 | `handler-none-and-exception-never-replay` | 真实 registry + handler 计数（XFAIL） |
| 预算生命周期 | `cancelled-llm-call-releases-budget` | `CostBudget` + 任务取消 |
| 投递可靠性 | `uncertain-delivery-never-resends` | `Sink.send_once` + `run_job` 多轮矩阵 |
| 权限身份 | `trusted-cron-identity-and-fail-closed` | `run_job` 正例 + 4 个 fail-closed 反例 |
| 历史与记忆 | `cron-memory-isolation-and-fenced-replay` | `run_job` + 普通轮次重放 |
| 工具决策 | `cron-search-synonym-classification` | `run_job` + 真实分类器（XFAIL） |
| 入口到投递 | `cron-entry-to-multi-target-delivery` | `run_job` → engine → 多目标 sink |

### 已知产品缺口（严格 XFAIL，不放宽断言）

1. `handler-none-and-exception-never-replay`：写工具返回 `None` 时真实 handler 执行 **3 次**；抛异常时执行 **2 次**，期望均为 1 次。`None` 被转成空串后不进入 uncertain 熔断，异常被 registry 吞掉后只由同调用失败熔断兜底。
2. `cron-search-synonym-classification`：`请将现有报告分享给该成员` 与 `把昨天那份报告投递给该成员` 被真实分类器判为 `off`，期望 `auto`。基线的纯文件投递、原文“转交/递过去”与天气查询反例均符合预期。

另有尚未纳入 XFAIL 的缺口：引用 `event.reply` 为空、走 `get_msg` 回退时 `_resolve_reply` 丢弃 sender，归属退化为泛化文案（见第 2 批说明）。

## 边界与后续

- 这是**确定性离线回归**，不做语义评分、不比较模型版本、不使用 `pass^k`（重复同一假响应没有信息量）。
- 合成身份默认 `eval-user` 为非数字私聊身份；普通群成员场景需显式使用数字 `user_id`、`allowed_groups` 与 `group_id`。
- 真实 LLM 评测若未来加入，必须使用独立隔离环境、脱敏数据、可重复的运行锁与失败重试，且不得复用生产凭据或数据库。
