# YunBot 增量代码评审报告

**评审范围**：`dae2db8..3be94e3`（22 个 commit，其中 13 个非合并提交；`git diff --stat`：106 files changed, 12921 insertions(+), 2104 deletions(-)）
**评审日期**：2026-12-25
**评审方式**：5 条只读审查线（LLM 协议与模型列表 / 引擎、提示词、预算与记忆 / Home Assistant 与技能权限 / 共享运行时与飞书适配 / QQ 群管理、Web 设置、平台 ID 与文档测试）＋主代理逐条复核、实跑测试、纯内存复现。遵守 `review/REVIEW-WORKFLOW.md`；按用户要求未启用子代理或 Workflow。
**工作区状态**：**非干净**。评审期间主工作区被其他会话/操作并发改动：大量文件处于 staged 修改，`agentcore/platform_ids.py`、`docs/feishu.md`、`plugins/agent_runtime/*`、`plugins/feishu_agent_adapter/*` 及部分对应测试显示 staged 删除，`review/AC-tool-permissions.md` 也被 staged 删除；`review/REVIEW-WORKFLOW.md` 为 MM，`review/REVIEW-tool-permissions.md` 未跟踪。未清理或覆盖这些改动。本报告所有代码结论均以 `3be94e3afc43f4a2ab5b6e60b46dc057943bfa26` 的完整 Git 隔离副本为准；未 commit/push，未连接生产数据库。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **无 H、无 M**；仅 1 项 L（评审 AC 文档 EOF 多余空行） |
| 发布建议 | 本轮增量未发现需阻断发布的代码问题；L1 可随下一次文档整理修复 |
| 计数 | **H0 / M0 / L1** |
| 测试 | 完整依赖、真实 Git 的隔离副本：`6265 passed, 124 skipped, 1 xfailed, 272 warnings in 135.27s` |
| 静态门禁 | `ruff check .` 通过；CI 范围 `ruff format --check agentcore plugins tests bot.py scripts`（446 files）通过；`pyright` 0 errors / 0 warnings |
| 归档门禁 | 隔离副本 `check_review_docs.py --check-stats` 两项均 `[ok]`；主工作区因并发删除不具归档条件，未在其中宣称通过 |
| 声称核对 | 四 LLM 协议、飞书适配、模型列表、2.0.6/2.0.7 修复声称均有对应实现；未发现夸大 |
| 上轮衔接 | `REVIEW-25cf3de..dae2db8.md` 的 H1–H3、M1–M18 及 L 项均已复核修复；`REVIEW-tool-permissions.md` 的 M1/M2 已修复 |
| 未验证面 | PG 门控用例、真实 OneBot/飞书通道、真实 LLM 上游与 HA 真机网络未验证；既有 Pillow CVE 尚无已公布修复版本 |

### 审查线

1. **LLM 协议与模型列表**：`agentcore/llm/{protocols,model_list,providers}.py`。
2. **引擎、提示词、预算与记忆**：`agentcore/loop/engine.py`、`agentcore/budget.py`、`agentcore/memory/store.py`、`agentcore/pivot.py`、`agentcore/workspace/utils.py`。
3. **Home Assistant 与技能权限**：`agentcore/skills/{homeassistant_skill,access,registry}.py`。
4. **共享运行时与飞书适配**：`plugins/agent_runtime/*`、`plugins/feishu_agent_adapter/*`、`agentcore/platform_ids.py`。
5. **QQ 群管理、Web 设置、平台 ID 与文档测试**：`plugins/qq_agent_adapter/{agent_management,web_routes_llm_provider,script_settings,config_write,settings_spec,stats_route}.py`、文档、测试与 CI。

## 1. 已实证的问题

### H 级

无。

### M 级

无。

### L1【已复现】`review/AC-tool-permissions.md` EOF 多余空行

**位置**：`review/AC-tool-permissions.md:39-40`（HEAD）

**代码**：

```markdown
- 测试未连接生产库。
<EOF 前还有一个空行>
```

**证据**：`git diff --check dae2db8..3be94e3` 退出码 2，唯一输出为：

```text
review/AC-tool-permissions.md:39: new blank line at EOF.
```

**影响**：触发 whitespace 检查，污染差异检查结果；不影响运行行为。
**建议**：删除 EOF 多余空行，保持文件以单个换行结尾。
**处置说明**：该文件在主工作区被其他操作 staged 删除，本报告只记录 HEAD 事实，未擅自恢复或修改。

## 2. 被证伪的发现

- **“Ollama 配置必须带 `/v1`，示例无法工作”不成立**：`.env.example:54` 中 `|ollama` 是 `api_key`，不是协议；`parse_model_spec` 的语法为 `model[@base_url[|api_key]]`。Ollama 根端点契约由 `tests/test_llm_protocols.py:840-851,1037-1046` 明确覆盖。此前怀疑撤回。
- **Gemini 空候选块原因未映射**不成立：`promptFeedback.blockReason=SAFETY` 实测得到 `finish_reason=content_filter`。
- **Gemini functionResponse 名称顺序错配**未在真实引擎路径复现：按声明顺序及缺少单个 tool_call_id 的样例均能正确配对；仅历史裁剪等未验证组合保留为观察项。
- **群上下文在 ACL 前写入导致黑名单泄漏**不成立为新增缺陷：`docs/feishu.md:102-104` 明确记录“所有非自身群消息（含未@、未授权、黑名单）先写入”，且裸唤醒内容进入模型时使用不可信围栏；QQ 侧同样先记录上下文。
- **图片参数摘要导致隐私回归**不成立：`tests/test_mcp_engine.py:204-300` 明确要求图片 `rows` 原文不进入 history、LLM 与日志，当前实现符合既定隐私契约。
- **BACKLOG 测试计数漂移**未成立：在缺依赖快照中曾出现 6210/6390 差异；补齐 `lark-oapi` 等依赖并在真实 Git 副本重跑后为 6265，`--check-stats` 通过。差异来自环境不完整，不是 HEAD 文档失真。
- **快照 13 条失败是 HEAD 缺陷**不成立：失败集中在依赖 `.git` 的 preflight/gitignore 测试与缺失 `lark_oapi` 的飞书测试；完整隔离副本全部通过。
- **非 trusted cron 工具面分裂、`my_group_review` 群友不可用**已修复：真实 `SkillRegistry` 注册复现显示 cron 各目标形态统一为 public/low 工具面，QQ 白名单群数字成员可见 `my_group_review`，飞书平台由 `platforms` 正确隔离。

## 3. 测试与文档状况

### 3.1 实跑数据（verified）

权威环境：`/tmp/opencode/yunbot-review-git`，由主仓库本地克隆，HEAD 与评审终点一致，`uv sync --frozen --extra dev` 补齐锁定依赖，未设置 `TEST_DATABASE_URL`。最终归档门禁复跑时，在该隔离副本中同步了本报告、当前索引与未跟踪的工具权限报告，并移除主工作区已 staged 删除的 `review/AC-tool-permissions.md`，以匹配主工作区的最终产物形态。

```bash
env -u TEST_DATABASE_URL .venv/bin/python -m pytest -q
# 6265 passed, 124 skipped, 1 xfailed, 272 warnings in 135.27s

.venv/bin/ruff check .
# All checks passed!

.venv/bin/ruff format --check agentcore plugins tests bot.py scripts
# 446 files already formatted

.venv/bin/pyright
# 0 errors, 0 warnings, 0 informations

env -u TEST_DATABASE_URL .venv/bin/python scripts/check_review_docs.py --check-stats
# [ok] 索引完整 / 产物均在 review/ / README 文档索引无断链且全覆盖 / CHANGELOG 无发布漏记
# [ok] BACKLOG 计数与 pytest 实测一致
```

主工作区早期一次 pytest 为 `6210 passed, 124 skipped, 1 xfailed`；缺依赖快照后续运行出现 13 条环境敏感失败。两者均未作为 HEAD 权威结论，已由上述完整环境复跑取代。

### 3.2 依赖安全

`pip-audit` 对冻结运行时依赖报告 1 个已知漏洞：`pillow 13.0.0`，CVE-2026-137940，审计数据库未给出修复版本。`git diff dae2db8..3be94e3 -- uv.lock` 显示 Pillow 版本本轮未变，`pyproject.toml` 仍为 `pillow>=10.3.0`。结论：**既有依赖风险，非本轮引入**；修复版本 `unknown`，需上游公布后升级并复验。

### 3.3 文档与声称

- `README.md:261`、`docs/configuration.md:98-107` 的四协议、Web 拉取模型列表、provider 文件唯一权威声称与实现一致。
- `pyproject.toml` 版本为 2.0.7；`CHANGELOG.md` 的 2.0.6/2.0.7 段与对应修复逐项核对，无“已修复”但未落码的夸大。
- `docs/feishu.md:121-124` 已声明重启后 SDK dedup 不持久化可能重投；QQ 专属技能在飞书不可见且执行硬拒绝，均有文档与测试。
- `uv lock --check` 通过，未发现未锁定的运行时依赖。

### 3.4 未验证面与 Quality Gate

| 未验证面 | 原因 | 门禁结论 |
|---|---|---|
| PG 门控用例与真实存储迁移 | 本会话禁止连接生产库，未创建独立 PG 测试库 | 未验证；本轮未改存储双实现，按 L/观测项降级记录 |
| 真实 OneBot v11 协议端 | 仅有 FakeBot 与标准 API 静态核对 | 未验证；群管理调用已按标准 action/参数修正并有回归 |
| 真实飞书 SDK 通道与网络 | 本地仅替身与配置构造测试 | 未验证；完整依赖下 SDK 配置测试已通过 |
| 真实 LLM 上游 Gemini/Ollama 行为 | 无外部凭据与目标端点 | 未验证；协议序列化/解析有本地仿真与单测 |
| HA 真机网络、慢响应与断连 | 无真实 HA 实例 | 未验证；超时、缓存、并发与输出上限有单测 |

本轮未发现 H，也未发现无法本地复现的 M，因此按 §8.3 不构成发布阻断。

## 4. 已验证为“无问题”的关键项

### A. LLM 协议与模型列表

- **发现**：无新增 H/M/L。
- **已验证无问题**：`model_list.py` 对模型 ID 做白名单过滤、去重与 500 条上限；GET 不跟随重定向，2 MiB 流式上限与 15s 超时，错误不回显上游响应体。Gemini Schema 白名单、system/functionCall/functionResponse 转换、thought signature 剥离、usage 缓存穿透及空候选安全拦截均有测试。Ollama `/api/chat`、`arguments` 对象化与 `/api/tags` 契约有测试。`providers.validate_provider` 的 endpoint 无内网白名单是既有管理员配置信任模型，本轮未新增该能力。
- **被证伪/存疑**：Ollama `/v1` 怀疑已证伪；Gemini 名称顺序在正常与部分缺 id 路径正确；`reasoning_content` 未解析仅保留为低风险观察，文档未作对应声称。

### B. 引擎、提示词、预算与记忆

- **发现**：无新增 H/M/L。
- **已验证无问题**：平台参数贯通提示词、schema、工具循环与事实记忆；`IMAGE_*/FILE_*` 不确定结果统一进入本轮熔断；图片/TTS/MCP/HA 控制结果与确认码脱敏后同时用于历史、消息与日志；final budget 拒绝最终走 abort；`cache_creation_input_tokens` 纳入计费；InMemory 会话身份显式映射并兼容旧数字 QQ 会话；Pivot 按原始值分组后再格式化，精度与类型混淆用例通过。
- **被证伪/存疑**：图片 `rows` 摘要符合隐私契约；多步渲染是否需保留部分原始行属产品可用性权衡，未验证但不构成缺陷。

### C. Home Assistant 与技能权限

- **发现**：无新增 H/M/L。
- **已验证无问题**：HA registry 缓存键含 endpoint、token 摘要与权限级别，单飞合并避免并发重复拉取；三路 WS 并行且共享超时；查询准备一次、字符多重集上界预筛并限制候选数；sensor 能力键含名称，union 去重要求 MAC 集合相交；输出按完整行与字符上限截断，分页 offset 有 maximum；control 参数范围与互斥校验明确。技能注册表按 `platforms` 隔离，非 superuser 严格 public/low/read-only，cron 私聊与群目标不会获得私有工具面。
- **被证伪/存疑**：HA 静态动作摘要与真实 service 表可能随固件变化漂移，属设计约束；无匹配查询的极端数据量性能未做真机压测。

### D. 共享运行时与飞书适配

- **发现**：无新增 H/M/L。
- **已验证无问题**：`platform_ids` 严格区分 QQ 数字、`feishu:` 与 `feishu-group:`，拒绝跨平台匹配；飞书入站过滤自身/非法身份，群唤醒与私聊触发明确；出站三态（sent/failed/uncertain）与 outbox 记录保证不确定结果不自动重发；transport 独立线程正确桥接事件循环并过滤 SDK 敏感 query 参数；group context 有界、TTL 与字符预算；shutdown 有总 deadline、debounce flush 与统一 closer 回收。
- **被证伪/存疑**：ACL 前记录群上下文是文档化设计；handler 内外层重复 timeout 外层先到，实际约为单次超时，不构成资源放大。

### E. QQ 群管理、Web 设置与文档测试

- **发现**：无新增 H/M/L（L1 属文档工程化）。
- **已验证无问题**：群管理确认码为 8 位 hex、sha256 存储、最多 32 项、180s TTL，绑定群/操作者/bot 且先消费后执行；模型工具 `qq_group_confirm` 永远拒绝；前导零用户 ID 拒绝；OneBot 使用标准 `set_group_ban(duration)`/`set_group_kick(group_id)`，成功不要求额外 dict 包装，失败读取 `ActionFailed.info`，不确定结果带 `uncertain:` 前缀。Web 模型列表拉取不写配置、不记录 key/响应体，改 endpoint/protocol 必须重填 key。设置页使用 `esc`/`textContent`，DOM 行为测试通过。
- **被证伪/存疑**：确认码 32-bit 熵依赖管理员人工核对与短期 TTL，未发现可利用绕过；`get_bot` 异常分支的低robustness问题仅在异常时出现，未复现为功能故障。

## 5. 与在库报告的衔接复核

### 5.1 `REVIEW-25cf3de..dae2db8.md`

| 上轮项 | 本轮状态 | 依据 |
|---|---|---|
| H1 空新键关闭鉴权 | 已修复 | 旧键映射改为按新键实际值判断，回归通过 |
| H2 前导零绕过保护目标 | 已修复 | `_user_id` 拒绝前导零，对抗用例通过 |
| H3 Pivot 展示文本误分组 | 已修复 | 原始 `str/float/None` 分组，精度/类型用例通过 |
| M1–M4 群管理调用与确认门禁 | 已修复 | 标准 action、group_id、私聊人工确认、确认码脱敏与不确定熔断 |
| M5–M8 图片熔断/fallback/日志/总超时 | 已修复 | 统一 uncertain 前缀、fallback 保留、参数摘要、排队纳入总超时 |
| M9–M14 HA 去重/分页/截断/并发/性能 | 已修复 | 能力键、MAC 交集、stable 过滤、完整行截断、并行 WS、候选预筛 |
| M15 无人值守与预算原因 | 已修复 | 不投递系统兜底文案，final budget 原因进入 abort |
| M16 `LLM_MAX_TOKENS` 清空 | 已修复 | Web 可清空，min=1，设置与后端一致 |
| M17 测试加载真实 `.env` | 已修复 | conftest 会话级剥离 `DATABASE_URL`，PG 需显式隔离库 |
| M18 CHANGELOG 命令权限声称 | 已修复 | 仅 `/2fa`、`/skill` 的私聊限制与文档、测试一致 |
| L1–L13 | 均有对应实现或明确入档 | cache 计费、max_iterations 默认值、retry token、预算 nudge、日志、Pivot notes、HA 空 query、缓存 key、offset maximum、候选范围、env 键数、CHANGELOG、测试补强 |

### 5.2 `REVIEW-tool-permissions.md`

| 上轮项 | 本轮状态 | 依据 |
|---|---|---|
| M1 非 trusted cron 工具面按目标组合分裂 | 已修复 | 真实注册复现：cron 各目标形态统一 public/low 工具面 |
| M2 `my_group_review` 文档称群友可用但 fail-closed | 已修复 | 真实注册复现：QQ 白名单群数字成员可见，平台隔离正确 |

## 6. 修复优先级建议

1. **P2 / 可选**：修复 L1，删除 `review/AC-tool-permissions.md` EOF 多余空行，使 `git diff --check` 干净。
2. **P2 / 依赖跟踪**：跟进 `pillow` CVE-2026-137940 上游修复版本；公布后锁定升级并重跑安全审计与图像测试。
3. **P3 / 环境补验**：具备条件时补跑 PG 门控、真实 OneBot/飞书通道、外部 LLM 与 HA 真机测试；当前均为显式未验证面，不阻断本轮结论。
4. **流程提醒**：主工作区的并发 staged 删除不属于本评审改动，恢复/提交前需由相关工作会话确认，不能直接用本报告覆盖。

**交付状态**：仅新增本报告并更新 `review/REVIEW-WORKFLOW.md` 索引；未修改业务代码、配置或测试，未 commit/push，未访问生产数据库。
