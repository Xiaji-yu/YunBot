# FIX-25cf3de..dae2db8

对应评审：[REVIEW-25cf3de..dae2db8.md](REVIEW-25cf3de..dae2db8.md)（H1 / M12 / L12，阻断发布）

**分支**：`fix/review-25cf3de-dae2db8`（从 `main @ dae2db8` 切出）
**范围**：H1 + M1–M12 + L1–L6 / L11 / L12；L7–L10 显式遗留；**M11 未修**（本机无运行时）
**验证**：本机无 Python / uv / ruff / pytest / pyright / node 运行时——**未运行任何测试、lint、pyright、eval 或 `scripts/check_review_docs.py`**。全部改动为静态编辑 + 静态复核；新增回归用例**未实际执行过**，按仓库规范不记为通过。`git diff --check` 干净（无空白/行尾问题）。真实门禁结果待 PR 的 CI。

---

## H（1 条）

| # | 修复方式 | 改动 / 回归 |
|---|---|---|
| H1 | `bot.py` 旧键映射改为「只有**非空**新键才优先」：空串新键回退映射旧键并告警；新旧键都为空时明确告警「反向 WS 不做鉴权」 | `bot.py`、`tests/test_onebot_auth.py`（`test_empty_new_key_falls_back_to_legacy` / `test_empty_new_and_legacy_keys_mean_no_auth`）；commit `78227df` |

## M（12 条）

| # | 修复方式 | 改动 / 回归 |
|---|---|---|
| M1 | 群管写动作 `params` 增加 `group_id=int(context.group_id)` | `plugins/qq_agent_adapter/agent_management.py`；既有断言改为要求 `("set_group_kick", {"group_id": 555, "user_id": 701})` 等。**动作名未核实**：五个 action 中只有 `set_group_kick` / `set_group_ban` 是 OneBot v11 标准动作，其余沿用原实现，不支持时由 `action_unsupported` 分支如实回报；需在真实协议端（SnowLuma）核验 |
| M2 | `response is None` 判成功（无返回体写动作以「无异常即成功」判定，与 `_delete_one` 同口径）；非 dict 仍 uncertain | `agent_management.py`；`test_group_action_none_response_is_success` |
| M3 | `_user_id()` 规范化为 `str(int(text))`，全零返回空串（拒绝）；受保护目标比较改用规范化后的 `self_id` / `user_id` | `agent_management.py`；`test_group_action_normalizes_leading_zero_target` |
| M4 | 引擎新增 `_UNCERTAIN_RESULT_PREFIXES`（`uncertain:` / `IMAGE_UNCERTAIN:` / `IMAGE_PARTIAL:` / `FILE_UNCERTAIN:` / `FILE_PARTIAL:`）与 `_result_is_uncertain()`（含结构化 `{"status": "uncertain"}`），两处熔断分支与 TTS 分支统一改用；群管侧同一 `(bot, 群, 操作者, 动作, 目标)` 上次 uncertain 时 TTL 内拒绝重新签发确认码（`_uncertain_group_actions`，上限 64、过期清理） | `agentcore/loop/engine.py`、`agent_management.py`；`test_group_action_timeout_is_uncertain_and_never_retried` + 引擎级 `tests/test_engine_tools.py::TestUncertainNoReexec`（前缀与结构化各一条，断言 handler 只执行一次） |
| M5 | `turn_context()` 每次安装轮次身份生成 `_turn_seq`；prepare 记录签发轮；`confirm_group_action(code, user_message="")` 要求 ① 确认轮 ≠ 签发轮（否则 `denied/same_turn_confirmation`）② 确认码必须出现在**引擎注入的本轮用户原文**里（否则 `denied/confirmation_code_not_in_user_message`）③ 原有 bot/群/操作者绑定与 superuser 校验不变。引擎 `func_args.pop("user_message")` 后注入真实原文，registry 同样丢弃模型自带的同名参数；工具描述与 `next_step` 改为「必须由操作者在签发之后的群消息里原文回传」 | `agent_management.py`、`engine.py`、`agentcore/skills/registry.py`；`test_group_confirmation_requires_code_in_user_message`。`docs/features-messaging.md` 原本就写「管理员核对预览后把确认码原样提交」，本轮实现与之对齐，未改文档 |
| M6 | registry 在注入参数后做 `sig.bind(**params)`，`TypeError` → `Error: skill {name} invalid parameters: {exc}`（不进 uncertain、不熔断整轮）；`inspect.signature` 失败时 `sig=None` 不再吞掉后续注入；引擎 `_REGISTRY_ERROR_RE` 增加该模板 | `registry.py`、`engine.py`；新增 `tests/test_registry.py::test_extra_parameter_is_invalid_not_uncertain` / `test_missing_required_parameter_is_error_not_uncertain`（既有 `test_execute_error_sanitized` 仍断言 handler 执行期异常 → `uncertain:`） |
| M7 | 单目标分支同样过闸并记回执：`target = f"group:{group_id}" if group_id else f"private:{user_id}"`；发送前 `delivery_allowed(target)`，撤销则 `record_delivery(target, "blocked", "target_revoked")` 且零投递；发送后按 sent / failed / uncertain 记回执 | `plugins/qq_agent_adapter/image_delivery.py`；`tests/test_image_sender.py` 新增 4 条（私聊撤销、群撤销、sent 回执、uncertain 回执）。**注意**：target 用未规范化的原始 ID 拼装，与 `job.delivery_targets()` 规范化不一致时（如前导零）会 fail-closed 判为撤销 |
| M8 | 步数耗尽后的收尾强制回答在 `retry_max_tokens is not None` 时传 `max_tokens=retry_max_tokens` | `engine.py`；**未新增断言**（无运行时）。`tests/engine_support.py::FakeLLM.chat(messages, tools=None, max_tokens=None)` 签名兼容，但既有断言未实跑复核 |
| M9 | HA 去重改为桶内按名称一对一配对：新增 `_pair_name()`（`original_name` → `entity_name` → `friendly_name`）；配不上或无名称的非首选实体**保留**、不计入 `merged`、计入 `stats["unpaired"]`；`_dedup_note` 支持 merged=0 且 unpaired>0 并标注「可能重复」 | `agentcore/skills/homeassistant_skill.py`；`tests/test_homeassistant_skill.py::test_m9_unpaired_entities_in_same_bucket_are_kept`；`docs/features-skills.md` 去重段同步 |
| M10 | CHANGELOG 5 条（HA 移除实体登记表、HA 控制安全边界、超管群聊权限放开、cron 降 medium、多目标 cron 工具面回归）从 2.0.2 段移入 2.0.3 段（新增 `### 变更`）；还原 v2.0.2 原文；删除 2.0.2 段里 2.0.4 才有的 `group_member_allowed` 追述；2.0.5 措辞精确化 | `CHANGELOG.md`。核实：`git log v2.0.2..v2.0.3` 含 `f4a3582` / `c86e7c9`；`git show v2.0.2:CHANGELOG.md` 的 2.0.2 段确无该 5 条 |
| M11 | **未修** | BACKLOG DOCS-STATS 在 `bc7aad4` 后新增 11 个 `def test_` 未刷新；需 `uv run --no-sync python scripts/check_review_docs.py --write-stats`，本机无运行时无法执行。**CI docs job 预计仍红**，须由有环境者补 |
| M12 | 权限段改为「QQ 写/执行命令统一为 medium 档（low 档纯只读）；high 档只影响 Agent 的 high 专属写/执行技能」 | `docs/features-skills.md` |

## L（本轮关闭 8 条：L1–L6 / L11 / L12）

- **L1（缓存边界）** `agentcore/budget.py::_cache_usage` 重写：任一 Anthropic 缓存键非 None 即视为已上报；读/写独立读取；`None` 不算已上报；`input_tokens` 按 anthropic 风格相加。回归 `tests/test_budget.py` 新增 3 条（含直接写缺 `cache_*` 键的旧 JSON 断言 `today()/total()`）。
- **L2（设置写面/默认值）** `plugins/qq_agent_adapter/config_write.py` 新增 `_numeric_empty_ok()`（`kind in {int,float}` 且 `default == ""` 且不在 `_NO_CLEAR` → 可写空/清除，`normalized=None`）；`config_yaml.py` 的 `agent.max_iterations` 默认 `"8"` → `"20"`。回归 `tests/test_config_write.py` 2 条 + `tests/test_config_yaml.py::TestSpecDefaults`。
- **L3（工具循环预算/文案）** ① `docs/configuration.md` 自适应预算措辞改为「本轮后续所有调用（含步数耗尽后的收尾强制回答）沿用该预算」；② 轮首快照 `step_limit`（热更新不再出现负数/矛盾文案）；③ 无人值守轮次使用独立耗尽文案（cron 会话隔离、无法续聊）；④ 步数提示改为 `step > 0` 才注入。**⑤ 未补测试**（`tests/test_engine_history.py` 的 `source=adaptive` 与收尾 `max_tokens` 断言未加）。
- **L4（群管测试/审计/脱敏）** ① `tests/test_agent_management.py` 新增绑定拆分用例 `test_group_confirmation_rejects_other_operator_and_bot` 等；② `_audit_group_action` 追加持久 WARNING 日志行（仅标识符与状态，不含昵称/正文），回归 `test_group_action_audit_writes_persistent_log`；③ 新增 `_redact_group_confirm_result`，群管确认码落历史前占位替换（`engine.py` 对 `qq_group_*` 前缀技能生效）。
- **L5（透视/图表）** ① `agentcore/render/charts.py` y 刻度按左侧预留宽度 `_fit_text` 截断、x 标签按实际文本宽度向内夹紧（`available` 不超过画布内边距间宽度）；`format_axis_number` 扩到 k/M/B/T；② `agentcore/pivot.py` 新增 `_flatten_text()` 归并内部换行/空白，`agentcore/render/table.py::_parse_rows` 首个表格行按表头保留（列名全 `---` 不再被 `_SEP_LINE` 剔除）；③ 饼图改为按聚合结果判缺失（sum/count 全空分组 = 0，avg/min/max 仍 None）；④ 删除不可达的 `MAX_SERIES`。回归：`tests/test_pivot.py`（饼图断言改 `avg` + 新增 `test_pie_all_null_group_counts_as_zero`）、`tests/test_table_render.py::TestDashOnlyHeaderKept`、`tests/test_pivot_render.py::test_long_labels_and_huge_values_stay_inside_canvas`。
- **L6（日志状态与关键断言）** ① `skill done` 对不确定结果记 `uncertain`（不再 `ok, N chars`），`tests/test_engine_tools.py` 断言同步改写；② 新增引擎级「uncertain 不重放」用例 2 条；`test_l14_render_has_concurrency_gate` 由 `_value <= 2` 改为实测同时在跑的渲染数必须正好是 2（改 1 / 改 3 都会红）。`tests/test_pivot_image.py` 的同类弱断言 `_value <= 2` **未改**（评审只点名 `test_l14`）。
- **L11（CHANGELOG/部署检查）** ① `scripts/deploy.py::cmd_check` 新增只读告警（旧 `ONEBOT_ONEV11_*` 存在时区分「新键未填→回退映射旧键」与「新键已填→删除旧键」；`ONEBOT_V11_ACCESS_TOKEN` 为空/占位时告警「反向 WebSocket 不鉴权」），只告警不阻断，回归 `tests/test_deploy.py::TestOneBotKeyCheck` 3 条；② CHANGELOG 新增 `## [Unreleased]`（`_changelog_sections()` 只认 `## [x.y.z] - 日期`，不影响 `check_changelog`）；③ 2.0.5 措辞改为「继续保留 superuser 与群白名单限制；其中 `/2fa` 与 `/skill` 仍限定 superuser 私聊，`/export`、`/openclaw`、`/skill install`、`/skill uninstall` 无私聊限制」。
- **L12（测试隔离与留痕）** ① 探针子进程加 `PYTHON_DOTENV_DISABLED=1`（已在 `78227df`）；② `review/REVIEW-WORKFLOW.md` 索引标签改为「v2.0.1–v2.0.2 增量；报告头写 21 个 commit，实为 24」（`rev-list --count 272c802..25cf3de` = 24，`--no-merges` = 17）。

**显式遗留（L7–L10，理由同评审报告）**：L7（HA 去重/摘要/分页低频边界，需真实 HA 实体数据）、L8（HA 只读 WS 非超时异常与事件循环阻塞/错误码围栏，需真实 HA 与性能基准）、L9（HA 边界测试随 L7/M9 补齐）、L10（「无 high 命令」反向门禁是否保留属产品权限策略决定）。

## 行为变更（有意，需知会）

1. 群管确认码必须由操作者在**签发之后的群消息**里原文回传；签发当轮自确认被拒（`same_turn_confirmation`）。
2. 群管写动作无返回体（`None`）判成功，不再报 uncertain。
3. 群管目标 QQ 前导零被规范化、全零被拒（`invalid_user_id`）。
4. 同一 (bot, 群, 操作者, 动作, 目标) 上次结果不确定时，TTL 内不再签发新确认码。
5. 单目标图片投递新增撤权闸门与回执：撤销目标零投递；raw target 与 `delivery_targets()` 规范化不一致时 fail-closed。
6. HA 跨平台去重不再整平台丢弃；配不上的实体保留并在提示里标注「可能重复」。
7. 饼图：sum/count 的全空分组按 0 处理（不再报缺失）；avg/min/max 仍报缺失。
8. `agent.max_iterations` 的 YAML 默认 8 → 20；默认值为空的数值键（`LLM_MAX_TOKENS` 等）可在 Web 写空/清除。
9. `skill done` 日志对不确定结果记 `uncertain`。
10. 步数提示只在 `step > 0` 注入；无人值守轮次使用独立耗尽文案。
11. 表格首个表格行按表头保留（列名全 `---` 时不再被剔除）。

## 未验证面（unknown，本轮无法在本机验证）

- pytest / ruff check / ruff format / pyright / eval / `scripts/check_review_docs.py` / `--check-stats` 全部未运行；新增与改写的回归用例**未实际失败过**，其「改坏必红」性质未复核。
- M1 五个动作名与参数未对真实协议端（SnowLuma）核实；本轮只补 `group_id`。
- M8 收尾 `max_tokens` 对 `tests/test_engine.py` / `tests/test_engine_history.py` 既有断言与调用序列的影响未实跑。
- M5 门禁依赖引擎注入 `user_message`（已静态核对 `engine.py` 与 `registry.py` 注入路径）；若模型在回复里回显确认码，仍需操作者本人在后续群消息里发出才能确认（确认绑定同一 bot/群/操作者且操作者须为 superuser），因此不构成模型自确认，但「操作者未读预览即照抄」不在门禁范围内。
- L6② 渲染并发闸门用例依赖线程调度（4 个并发渲染、0.05s 渲染耗时），未实跑。
- M11 未修：CI docs job（`--check-stats`）预计仍红。
