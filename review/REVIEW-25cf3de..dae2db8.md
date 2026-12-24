# YunBot 增量代码评审报告

**评审范围**：`25cf3de..dae2db8`（37 个 commit；`git diff --stat`：72 files changed, 7604 insertions(+), 438 deletions(-)；`v2.0.5-7-gdae2db8`）
**评审日期**：2026-12-24
**评审方式**：5 条只读审查线（权限与管理功能 / LLM、引擎与配置更新 / 图像与 Pivot / Home Assistant / 文档与测试门禁）＋主代理逐条复核、实跑测试、纯内存复现。遵守 `review/REVIEW-WORKFLOW.md`。
**工作区状态**：`main @ dae2db8`，评审开始时及归档前 `git status` 均干净；期间未修改业务代码、配置或测试，只新增本报告并更新 `review/REVIEW-WORKFLOW.md` 索引，未 commit/push。生产数据库未连接、未查询。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **3 项 H**：OneBot 空新键导致鉴权静默关闭；群管理前导零绕过受保护目标；Pivot 维度键按展示文本分组导致静默错误聚合 |
| 发布建议 | **阻断发布**：先修 H；另有 18 项 M（含 OneBot 群管理调用契约、图片不确定结果可重放、HA 去重/分页、预算收尾语义、日志隐私与测试隔离） |
| 计数 | **H3 / M18 / L14** |
| 门禁 | `ruff check .`、CI 范围 `ruff format --check agentcore plugins tests bot.py scripts`（424 files）、`pyright agentcore`（0 errors）通过；全量 pytest 并行跑时仅 1 条 perf 用例受 CPU 争用失败，单独复跑 `1 passed in 1.60s` |
| 上轮衔接 | 上轮 M1/M2/M3/L1 均已复核修复（见 §5） |
| 未验证面 | 未跑 PG 门控测试；真实 OneBot 协议端/非标准 action 兼容性、真实 LLM 上游行为、HA 真机网络行为未验证 |

### 审查线

1. **权限与管理功能**：`plugins/qq_agent_adapter/agent_management.py`、`command_levels.py`、`admin_*.py`、`agentcore/skills/access.py`。
2. **LLM、引擎与配置更新**：`bot.py`、`agentcore/loop/engine.py`、`agentcore/llm/*`、`agentcore/budget.py`、`config_write.py`、`settings_spec.py`、`config_yaml.py`、测试隔离。
3. **图像与 Pivot**：`agentcore/pivot.py`、`agentcore/skills/{pivot_image,text_image,image_delivery}.py`。
4. **Home Assistant**：`agentcore/skills/homeassistant_skill.py`。
5. **文档与测试门禁**：`CHANGELOG.md`、README、docs、`.env.example`、发布版本、review/CI 脚本。

## 1. 已实证的问题

### H1【已复现（纯内存）】OneBot 旧键兼容把空的新键当成已配置，可静默关闭反向 WS 鉴权

**位置**：`bot.py:40-50`
**代码**：

```python
for _old_key, _new_key in _LEGACY_ONEBOT_ENV.items():
    if _old_key not in os.environ:
        continue
    if _new_key in os.environ:
        warning(...)
    else:
        os.environ[_new_key] = os.environ[_old_key]
```

**证据**：纯内存按上述分支复现：`ONEBOT_ONEV11_ACCESS_TOKEN` 有值、`ONEBOT_V11_ACCESS_TOKEN=""`（`.env.example` 新键留空或 Web 清除后即此形态）时，新键存在导致跳过旧键映射，输出 `auth_token_empty=True mapped=False`。锁定的 NoneBot OneBot v11 适配器在 token 为空时直接跳过鉴权，目标“避免已配置鉴权的部署静默变成无鉴权”被反向击穿。
**影响**：已有旧键配置的部署补入新模板空键或通过 Web 写空新键后，反向 WS 变成无鉴权。
**建议**：用 `os.environ.get(_new_key, "").strip()` 判断新键是否有实际值；新键存在但为空且旧键有值时映射旧键并明确告警；补“新键空 + 旧键有值”回归。

### H2【已复现（纯内存）】前导零用户 ID 绕过 `protected_target` 校验，可作用于超管或 bot 自身

**位置**：`plugins/qq_agent_adapter/agent_management.py:231-233,255-259,282`
**代码**：

```python
def _user_id(value) -> str:
    text = str(value or "").strip()
    return text if text.isascii() and text.isdigit() and len(text) <= 20 else ""

if target in {context.self_id, context.user_id} or acl.is_superuser_id(target):
    return None, _denied("protected_target")

params: dict[str, Any] = {"user_id": int(target)}
```

**证据**：调用真实 `_user_id("0900")` 返回 `"0900"`；把它与字面量 `"900"` 超管比较不命中（模拟 `acl.is_superuser_id` 仅认 `"900"` 时为 `protected=False`），随后发送协议端时 `int("0900") == 900`。纯内存结果：`target=0900 protected=False wire_user_id=900`。`"010001"` 同理可绕过 bot 自身保护。
**影响**：明确禁止操作 bot 自身与 `SUPERUSERS` 的安全边界失效；当前仍被 M1 缺少 `group_id` 部分掩盖，不能依赖该缺陷作为保护。
**建议**：拒绝前导零，或统一规范化为 `str(int(text))` 后再做保护比较、存储与发送；增加 `"0900"`、`"010001"` 对抗用例。

### H3【已复现】Pivot 维度分组键使用展示格式化文本，静默合并不同维度值

**位置**：`agentcore/pivot.py:262-267,415-418,425-432,447`
**证据**：主代理直接调用 `build_pivot`：

```text
precision rows=[[1.000001,10],[1.000002,20]] -> row_dimensions=(('1',),), cells=((30.0,),)
type      rows=[[1,10],["1",20]]             -> row_dimensions=(('1',),), cells=((30.0,),)
tiny      rows=[[1e-13,1],[2e-13,2]]         -> row_dimensions=(('0',),), cells=((3.0,),)
```

行、列分组都走 `_dimension_text`：数值经 `format_number` 四舍五入、`1`/`"1"` 同文本、`None` 与空白字符串都变成空标记，导致不同记录被静默合并、合计错误。
**影响**：用户拿到的透视表/图表数字静默错误，属于正确性错误导致的静默数据损坏。
**建议**：展示格式化与分组键分离；分组键保留数值精度、类型及 None/空白哨兵区别；增加上述对抗回归。

### M1 OneBot 群管理调用缺少 `group_id`，且动作名偏离标准 OneBot v11

**位置**：`plugins/qq_agent_adapter/agent_management.py:275-288`
**证据**：`params` 只有 `user_id`（及 mute 的 `duration`），从未加入 `context.group_id`；真实 OneBot 适配器不会自动补群号，仓库其他群文件调用也显式传 `group_id`。另外 `set_group_mute/unmute/unban` 并非标准 OneBot v11 action（标准主要是 `set_group_ban` 传时长、`set_group_kick` 等）；现有 `FakeBot` 与测试断言 `{"user_id": 701, "duration": 60}` 也把缺失 `group_id` 固化。
**影响**：真实协议端上群管理动作可能全部失败；即使协议端支持自定义 action，也缺少必填群号。
**建议**：所有动作显式传 `group_id=int(context.group_id)`；按实际协议端核实 action/参数语义并同步测试。

### M2 两段确认没有人工门禁，模型可同一轮自助 prepare+confirm；确认码进入历史/日志

**位置**：`plugins/qq_agent_adapter/agent_management.py:928-929,1030-1047`；`tests/test_agent_management.py:1363-1380`；`docs/features-messaging.md:125-130`
**证据**：`qq_group_confirm` 只是同一模型可见的普通工具；测试直接在同一轮依次调用 `qq_group_mute` 和 `qq_group_confirm` 并断言成功，没有管理员消息参与。文档写“管理员核对预览后，须在同一群把确认码原样提交给 qq_group_confirm 才会执行”，实际是模型自行确认；schema 写“必须同一轮”，代码却允许同操作者 180 秒内后续轮次复用。确认码也未像 `ha_control` 一样脱敏，可能进入会话历史/日志。
**影响**：提示注入或模型误判可直接触发禁言/踢人/封禁，确认步骤未提供声称的人工把关。
**建议**：最终执行改为管理员在群内提交确认码/独立命令触发（类似 `fs_delete` 门禁），或明确改称非人工确认并绑定轮次、脱敏确认码与日志；先统一文档、schema 与实现。

### M3 群管理返回的结构化 `status=uncertain` 未接入引擎 uncertain 熔断，可换码重试

**位置**：`plugins/qq_agent_adapter/agent_management.py:289-317,928-929`；`agentcore/loop/engine.py:2557-2562`
**证据**：`_call_group_action` 超时/断连返回 `{"status": "uncertain", ...}`，`confirm_action` 用 `_json_result` 包成 JSON 字符串，不以 `uncertain:` 开头；engine 只把 `uncertain:` 开头的非只读技能加入 `uncertain_skills` 并撤下 schema。模型可再次 prepare 新码再 confirm。现有超时测试只验证同一个码不能重放。
**影响**：结果不确定的副作用动作可被同轮重发，违背“结果未知不重试”。
**建议**：把群管理不确定结果输出为 `uncertain:` 前缀文本，或让 engine 识别结构化 uncertain（仅非只读）；补引擎循环级换码重试拦截测试。

### M4 群管理对 `Bot.call_api` 返回/异常契约假设错误，成功可能被报 uncertain

**位置**：`plugins/qq_agent_adapter/agent_management.py:291-307`；`tests/test_agent_management.py:45-58`
**证据**：代码要求 `isinstance(response, dict)` 且检查 `response["status"]/["retcode"]`；但 NoneBot OneBot v11 的 `call_api` 成功返回的是响应 `data`（动作常为 `None`），失败则抛 `ActionFailed`（retcode/wording 在 `.info`，`str(e)` 常不含这些字段）。测试 `FakeBot` 返回包装 dict `{"status": "ok"}`，掩盖了真实契约。
**影响**：真实适配器上成功动作可能被判 `invalid_group_action_response` / `uncertain` 并消费确认码；失败分类也基本无法命中。
**建议**：`None`/空响应按成功处理；异常读取 `ActionFailed.info`，仅断连/超时归 uncertain；测试模拟真实 `data=None` 与 `ActionFailed`。

### M5 图片不确定/部分成功结果未接入引擎 uncertain 熔断，可重复发送

**位置**：`agentcore/skills/image_delivery.py:30-31`；`agentcore/loop/engine.py:2478-2482,2543-2568`
**证据**：`IMAGE_UNCERTAIN:`/`IMAGE_PARTIAL:` 是图片发送结果前缀，engine 只识别 `uncertain:`。因此单目标超时/断连结果未知或多目标部分成功/不确定时，发送技能不会进入 `uncertain_skills`、不摘 schema，模型下一步可换参数再发，重复投递已送达目标。现有 `tests/test_image_sender.py:7` 仅测 handler 直调一次，无引擎级循环测试。
**影响**：图片可能重复发到群/私聊，违背“结果未知绝不重发”。
**建议**：engine/registry 统一将 `IMAGE_UNCERTAIN/IMAGE_PARTIAL`（以及同类 FILE_ 前缀）视作 uncertain；补引擎循环二次调用被拒回归。

### M6 多目标图片发送全部确定失败时丢弃 `fallback_text`

**位置**：`agentcore/skills/image_delivery.py:103-146`；`agentcore/skills/pivot_image.py:129-140`
**证据**：单目标分支会拼 `fallback_text`，多目标分支只返回 `summarize_image_results(results)+note`。主代理 monkeypatch `_send_image` 抛 `ValueError` 复现：`single_has_fallback=True, multi_has_fallback=False`。`pivot_image` 传入的降级文本表格因此被丢弃，与 `docs/features-skills.md:243-245`、`CHANGELOG.md:21` 的“发送确定失败降级文本表格”不符。
**影响**：多目标任务在全部确定失败时用户只收到失败摘要，拿不到应降级的文本表格。
**建议**：所有目标确定失败（无成功/无 uncertain）时附 `fallback_text`；明确部分失败契约；补多目标回归。

### M7 透视日志/历史记录原始单元格，与“不记录原始单元格”声称相反

**位置**：`agentcore/skills/pivot_image.py:9`；`agentcore/loop/engine.py:366-394,442-444,2520-2523`；`docs/features-skills.md:246-247`
**证据**：`_redact_mcp_args` 仅处理 TTS/ha_control/MCP，`_tool_args_for_log` 对 `render_pivot_image/render_text_image` 原样 repr 参数。主代理调用 `_tool_args_for_log("render_pivot_image", {"rows":[["张三","13800000000"]]})` 得到 `has_raw_cell=True`，日志内容含 `13800000000`；`_history_tool_calls` 也未脱敏这两类技能。
**影响**：单元格原文（可能含手机号、姓名等隐私）进入日志与会话历史，文档给出错误隐私保证。
**建议**：图片技能日志/历史只记规模与字段计数，或对 rows/cells/title 脱敏；补 caplog 回归测试。

### M8 向普通群成员开放渲染后，信号量等待不受超时约束且超时会累积后台线程

**位置**：`agentcore/skills/text_image.py:97-101,189`；`agentcore/skills/pivot_image.py:91-95,253`
**证据**：`async with RENDER_SEMAPHORE(2): await asyncio.wait_for(asyncio.to_thread(render), 10s)` 的超时只包住线程等待，不包含信号量排队；超时后 `to_thread` 底层线程不可取消但 `async with` 退出释放槽位，连续请求可让超过 2 个线程同时渲染。本轮新增 `group_member_allowed=True` 向白名单群普通成员开放渲染，且无配额。
**影响**：普通群员可放大 CPU/线程消耗，并发量高时阻塞事件循环与拖慢 bot。
**建议**：让排队与执行共享总超时；超时后保留槽位直到后台线程真正结束，或采用可取消执行器/独立有界进程；为普通群员加配额并对超时累积做测试。

### M9 HA `_capability_key` 对 sensor 仅按 `(domain, device_class, unit)` 分组，跨平台误合并并丢实体

**位置**：`agentcore/skills/homeassistant_skill.py:931-947`
**证据**：主代理纯内存构造 `xiaomi_home Probe1` 与 `xiaomi_miot Probe1/Probe2`，`_dedup_states` 仅保留 `sensor.home_probe1`（`merged=2, conflicts=1`），非首选平台独有 `Probe2` 被丢弃。
**影响**：多探头设备不同平台发现结果被误合并，能力列表缺实体或标错冲突。
**建议**：能力键/去重需结合实体唯一 ID 或名称等稳定标识，不能只用 domain/device_class/unit；补多平台多探头回归。

### M10 HA 去重对任意共享 key 做 union，不校验 MAC 冲突且把占位 stable 值当真

**位置**：`agentcore/skills/homeassistant_skill.py:895-947`（`_stable_keys_from_pairs`/`_dedup_states`）
**证据**：主代理构造不同 MAC、共同 `serial=unknown` 的两个 switch：`_stable_keys_from_pairs` 生成 `stable:serial:unknown`，两实体被合并仅保留 `switch.a`（`merged=1`），与 `docs/features-skills.md:220` “MAC 不同则不合并”冲突。任意 shared key union 亦未先拒绝 MAC 冲突。
**影响**：不同设备被合并，隐藏真实实体。
**建议**：过滤 `unknown`/空占位值；MAC 冲突时禁止合并；补不同 MAC 同占位 serial 用例。

### M11 HA `ha_capabilities` 截断循环先 pop 实体行，可返回“显示 0 个、剩余 N 个”且分页原地循环

**位置**：`agentcore/skills/homeassistant_skill.py:1640-1710`
**证据**：主代理构造 17 个 supported domain、每 domain 60 个 service 名，输出“匹配 17 个实体，本次显示 0 个，剩余 17 个”，footer offset=0，按 offset 再翻页仍回到同一页。截断循环先弹出所有 `shown_rows`，再弹出 `service_lines/action_lines`，未恢复实体行。
**影响**：能力查询在大 service 列表下出现空页与分页死循环。
**建议**：按条目前缀成组弹出行；保证截断至少保留可推进的条目；补分页/截断回归。

### M12 HA 长行直接切片截断，违背“按完整行边界截断（不切断单条记录）”的新文档声称

**位置**：`agentcore/skills/homeassistant_skill.py:1132-1135`；`docs/features-skills.md:221`
**证据**：整行直接 `line[:520]`，`ha_capabilities` 再 `line[:700]`；长设备名/多平台冲突后缀被切断并丢冲突标注。现有测试只覆盖短行列表弹出，未覆盖长行。
**影响**：HA 能力输出信息被截断，文档与实现不符。
**建议**：按完整条目边界截断并显式标注省略；补长设备名/多平台用例。

### M13 HA 注册表拉取串行 3 个 WS command，最坏额外约 6 秒；缓存 miss 无并发合并

**位置**：`agentcore/skills/homeassistant_skill.py` `_fetch_registries` 与 `_REGISTRY_CACHE`
**证据**：3 个独立 WS command 串行、每次外层 `wait_for(2s)`，最坏约 6 秒延迟；`check-then-await-then-set` 缓存无 in-flight 合并/锁，并发 miss 会重复拉取。
**影响**：HA 首轮发现响应慢，并发放大上游流量。
**建议**：并行拉取并共用总 deadline；缓存 in-flight Task 合并并发请求。

### M14 HA 无匹配时对全部实体同步跑 SequenceMatcher，阻塞事件循环

**位置**：`agentcore/skills/homeassistant_skill.py` `_filter_states` / `_query_suggestions`
**证据**：主代理实测 1000 实体、100 字中文 query 无匹配时约 `0.69s`；真实 2000–3000 实体推演 1.4–3s。
**影响**：事件循环被同步 CPU 计算阻塞，影响并发消息/定时任务响应。
**建议**：先用廉价预过滤/倒排缩小候选，必要时把模糊匹配移出事件循环（`to_thread`）并限制候选数。

### M15 无人值守/预算硬闸路径返回误导性系统兜底文案并丢弃预算原因

**位置**：`agentcore/loop/engine.py:2312-2317,2915-2990,2949-2950,3001-3009`
**证据**：入口预算硬闸对 `route_override=cron:*` 返回空串避免投递系统文案；但循环中途 `_abort_turn(reason)` 与收尾 blocked/reservation denied 分支不区分 unattended，丢弃 `reason`，落入“想得太久/步数已用完（上限 N 步）…调大 agent.max_iterations”兜底。正常耗尽时 `step_limit_notice` 追加到所有轮次（含 cron）：提示“可回复「继续」…或调大 agent.max_iterations”，cron 使用独立 `session_override=cron:<job_id>`，群内回复“继续”拿不到该会话历史，非管理员也无法改设置。
**影响**：cron 任务会把“系统/误诊文案”当任务结果投递到群；预算耗尽被错误归因为步数不足，且接收者无法按提示操作。
**建议**：统一在无人值守路径抑制系统兜底（返回空串/仅固定中止文案）；收尾 blocked/denied 保留并处理 `reason`，区分步数上限与当日预算；非交互轮次不要输出“回复继续/改设置”；补 cron 预算与步数上限回归。

### M16 `LLM_MAX_TOKENS` 文档承诺“留空=不发送”，但 Web 无法清空且 0 语义不一致

**位置**：`plugins/qq_agent_adapter/settings_spec.py:291-301`；`plugins/qq_agent_adapter/config_write.py:153-159,239-249`
**证据**：schema 为 `kind="int", min_value=0, default=""`，描述写“留空 = 不发送 max_tokens…Anthropic 保底 8192”；`config_write.can_clear` 只允许 `str/csv`，Web 不显示清除按钮；`validate_value` 对非 str/csv 空值抛 `empty_value`，Web 保存留空 422。另一方面 schema 允许 0，而运行时 `_env_optional_positive_int` 将 0 视作未配置/非法，UI 可写 0 与运行时语义不一致。
**影响**：管理员一旦写入该键无法在 Web 恢复“未配置”，UI 校验与运行语义脱节。
**建议**：明确 `LLM_MAX_TOKENS` 的可空类型（允许空串/清除，或改用可空 str），并统一 0 是否允许；补 Web 清除与 0 回归。

### M17 OneBot 鉴权测试子进程加载真实仓库 `.env`，违反测试隔离规则

**位置**：`tests/test_onebot_auth.py:50-65`；`bot.py:12`；`agentcore/env_snapshot.py` `prime()`
**证据**：测试子进程 import bot → `prime()` → `load_dotenv(None)`；python-dotenv `find_dotenv(usecwd=False)` 按调用栈源码路径找到仓库根 `.env`，而非 `tmp_path`。当前机器 `.env` 只有旧键所以现测试通过（`3 passed in 2.91s`）；若开发者 `.env` 已迁移新键，legacy 映射测试会因新键优先而失败；子进程还继承 `DATABASE_URL`、管理员配置等真实运行配置。这违反 `AGENTS.md` “测试环境必须在用例内显式设置，不能依赖开发者机器上的 `.env` 或运行产物”。
**影响**：测试结果依赖本机 .env，CI/本机可能分叉，且测试命令继承真实配置。
**建议**：子进程 import 前屏蔽 `load_dotenv` 或指定临时 env 文件/清空相关变量；补隔离回归。

### M18 CHANGELOG 命令权限声称与实现/测试不一致

**位置**：`CHANGELOG.md:15`；`plugins/qq_agent_adapter/admin_general.py`、`admin_skills.py`；`tests/test_command_levels.py:246-264`；`docs/features-skills.md:272`
**证据**：CHANGELOG 称 6 条命令（`/2fa`、`/export`、`/openclaw`、`/skill`、`/skill install`、`/skill uninstall`）降为 medium 后“继续保留……私聊限制”；实际只有 `/2fa` 与 `/skill` 声明 `private_only=True`，其余无该限制且测试明确断言 medium 群 456 允许写命令；`docs/features-skills.md:272` 仍称 high 档可使用 high 写/执行命令，但测试/实现中无 `min_level=HIGH` 命令。
**影响**：安全边界和权限文档失真，管理员可能按错误说明评估风险。
**建议**：按实际权限修正 CHANGELOG、docs 与测试口径；若本意保留私聊限制，则在代码补齐 `private_only=True` 与 superuser 测试。

### L 级问题（压缩列出）

| 编号 | 位置 | 问题 | 建议 |
|---|---|---|---|
| L1 | `agentcore/budget.py:630-639` | `_cache_usage` 仅在存在 `cache_read_input_tokens` 时读取两个 Anthropic 缓存字段；只有 `cache_creation_input_tokens` 的上报会漏记 | 任一字段存在即算已上报，缺省按 0 |
| L2 | `plugins/qq_agent_adapter/config_yaml.py:98-108` | YAML_SPECS `agent.max_iterations` 默认仍 `"8"`，config.yaml/engine/docs 已 20；/api/settings 会返回/预填 8 | 同步默认值为 20，补 schema 守卫测试 |
| L3 | `agentcore/loop/engine.py:2932` vs `2359-2364` | 收尾 LLM 调用未传 `retry_max_tokens`，最后一步空响应自适应提升后收尾仍用默认预算 | 收尾沿用当前自适应预算 |
| L4 | `agentcore/loop/engine.py:75-80,2329-2343` | `_STEP_BUDGET_NUDGE` 与 `require_search` 硬闸冲突（搜索未成功时写操作必被拦却要求优先写）；`max_iterations<=3` 时第 0 步就触发 | 区分 require_search 状态；低上限时避免注入 |
| L5 | `agentcore/loop/engine.py:2455-2460` | `uncertain:` 技能结果日志仍记 `ok,N chars` | 识别 uncertain 状态并标注 |
| L6 | `agentcore/skills/pivot_image.py:45-52` | 降级表格先拼 notes 再截断，超长时标题截断标注被裁掉 | 先截表再附 notes/前缀 |
| L7 | `agentcore/skills/homeassistant_skill.py` `_norm_text` | `query="..."` 归一化为空串，`startswith("")` 恒真匹配所有实体 | 空查询直接走无匹配，补用例 |
| L8 | `agentcore/skills/homeassistant_skill.py` `_REGISTRY_CACHE` | 缓存 key 仅 base_url，不含 token/权限上下文 | key 纳入权限/凭证版本或变更时清理 |
| L9 | `agentcore/skills/homeassistant_skill.py` HA schema | `offset` 仅 `minimum:0` 无 maximum；显式 `offset=0` 被当无筛选 | 声明上限并区分显式 0 |
| L10 | `agentcore/skills/homeassistant_skill.py` 候选建议 | 无匹配候选未应用 `device_class`/`area` 筛选范围 | 建议前套用同一范围 |
| L11 | `README.md:224,260`、`docs/configuration.md:68`、`docs/operations.md:26` | 仍写 `.env` 215 键，实际 `ENV_SPECS=225`；漂移守卫只查 features-interaction | 同步计数并扩大守卫范围 |
| L12 | `CHANGELOG.md` | `[2.0.4]` 漏记 #143/#137 的 `LLM_MAX_TOKENS` 行为变更；v2.0.5 后无 `[Unreleased]` 段 | 补记变更；check_review_docs 增加行为变更/未发布检查 |
| L13 | `tests/test_agent_management.py`、`tests/test_homeassistant_skill.py`、`tests/test_image_sender.py` | 群管理 FakeBot 共用动作名且断言缺 `group_id`/包装响应；HA 分页/筛选/截断/identifiers 无覆盖；图片不确定结果无引擎级测试；HA 注册表缓存并发/并行拉取缺口 | 按真实适配器契约补测试并覆盖对抗场景；补 HA/图片引擎级回归 |

## 2. 被证伪的发现与存疑项

- **已证伪：`group_member_allowed` 会让普通群员获得写技能或进入私聊/cron**。`AccessContext.allows_skill` 对普通身份同时要求 `permission=="public"`、`default_permission=="public"`、`low`、`sessions=="all"` 且 `group_allowed`；私聊、非白名单群、多目标 cron 哨兵均不会给普通身份 `group_allowed=True`。`render_text_image/render_pivot_image` handler 也仍受 low 门禁与串行 `read_only=False` 约束。
- **已证伪：缓存统计会改动原有预算/成本或让旧账本崩溃**。`record_chat_usage` 仍只把 `prompt_tokens/completion_tokens` 写入原字段；缓存字段独立累加；`_blank_day`/`_day` 为旧账本补 0，`today()` 对除零有保护。
- **已证伪：`AGENT_USAGE_SHOW_ROUTES` 对非管理员可能泄漏路由**。`admin_usage.py:153-157` 先算 `admin_view`，`show_routes = admin_view and env_bool(...)`，非管理员始终 `include_routes=False`。
- **已证伪：确认码并发可能在同事件内被确认两次**。`confirm_group_action` 在首个 `await` 之前同步 `get/pop`，同事件循环内第二次调用拿到 `None` 并返回 `invalid_confirmation_code`；跨操作者/换 bot 校验在路径上存在（测试覆盖不足见 L13）。
- **已证伪：置信度较高的 OneBot 新键/旧键映射与标注**：当前运行环境 `.env` 只有旧键，测试通过；但隔离问题（M17）和空新键问题（H1）仍成立。
- **已证伪：HA 输出/控制存在新鉴权或提示注入越权**。URL 只来自 env、无凭据 query、不跟随 redirect、`trust_env=False`、WS proxy=None；token 不进日志/返回；所有返回体经 `fence_untrusted`；权限仍 superuser 且 handler 复查；`ha_control` 白名单未放宽；`CancelledError` 不被 `except Exception` 捕获。
- **已证伪：图片/Pivot 存在 HTML/JS/公式/exec/网络/用户路径注入**。Pillow 字体固定、Markdown 转义防拆列、保留关键字经 engine 显式传参；`build_pivot`/render 输入/输出上限及超时降级存在。
- **存疑**：真实 OneBot 协议端是否实现 `set_group_mute/unmute/unban` 自定义 action；当前无协议端实测，M1 的缺少 `group_id` 对所有群动作均为独立确定问题。
- **存疑**：Anthropic 兼容端点是否总是返回 `cache_read_input_tokens`（即使为 0）；若不总是返回，L1 会漏记，建议按字段存在性兼容。

## 3. 测试与文档状况

### 实跑证据

| 命令 | 结果 |
|---|---|
| `.venv/bin/python -m ruff check .` | 通过 |
| `.venv/bin/python -m ruff format --check agentcore plugins tests bot.py scripts` | 424 files 已格式化通过（全仓含历史 review markdown 代码块，不在 CI 范围） |
| `.venv/bin/python -m pyright agentcore` | 0 errors |
| 全量 `pytest -q`（无 PG，5 只读子代理并行期间） | `1 failed, 6090 passed, 124 skipped, 1 xfailed`（收集 6216） |
| 单独复跑 `tests/test_music.py::TestSilkPerformance::test_sixty_seconds_encodes_under_two_seconds` | `1 passed in 1.60s`（并行时 2.08s 超 2.0s，判定为 CPU 争用） |
| `.venv/bin/python scripts/check_review_docs.py` | 归档前 `[ok]`；新增报告并更新索引后再次运行（见工作区状态） |

- 本轮新增/改动测试数量与收集总数与 `BACKLOG.md` 头部 DOC 统计一致（167 个测试文件）；测试矩阵仍缺 M/P/L 中标注的回归（尤其群管理真实适配器契约、图片引擎级 uncertain、HA 分页/截断/筛选、OneBot 隔离）。
- 文档一致性：2.0.5 版本号在 `pyproject.toml`、`uv.lock`、README、`CONTRIBUTING.md` 一致；tag `v2.0.4`/`v2.0.5` 指向对应 merge；OneBot 新键模板/部署目录一致；`ENV_SPECS=225`（secret=21/_DANGER=73）、`YAML_SPECS=36`、`features-interaction` 计数与 `.env.example` 集合一致（但 README/docs 仍写 215，见 L11）；live env 开关 `apply_runtime` 写 env 且读取端每次读 env；`self_update` 新条件、部署预检、eval BACKLOG 均核对。
- **未验证面（§8.3）**：PG 门控测试未运行（124 skipped 中包含 PG 相关用例）；真实 OneBot/协议端兼容性（M1/M4）、真实 LLM 上游（M16/预算语义）、HA 真机网络/WS 行为（M9–M14）无法在本环境验证。按 §8.3，存在 H 项应阻断发布；M 级未验证面须在具备协议端/PG 环境时补验，已在本报告与后续 FIX 文档显式声明。

## 4. 已验证为「无问题」的关键项

- LLM `max_tokens` 优先级：call > provider > env > protocol_default > omit；`_meta` 不进入会话历史；未配置 OpenAI 不发送 `max_tokens`，Anthropic 保底 8192。
- registry 非只读技能抛出 `None`/异常统一返回 `uncertain:`（上轮 M2 修复复核），engine 识别后加入 `uncertain_skills`、撤下 schema；group_member_allowed 权限收窄逻辑见 §2。
- `self_update` 回滚账本仅当 `schema_before == ()` 与 `current == ()` 同时成立允许回滚（上轮 M1 修复复核）；`sys.modules['loguru']=None` 测试隔离（上轮 M3）。
- HA 权限边界与网络/输出安全边界（见 §2）；HA WebSocket 整轮 deadline 在命令发出后的 TimeoutError 返回 uncertain（上轮 L1）。
- 版本/发布链路、OneBot 新键、env/yaml schema 计数、live 开关、备份/恢复相关既有守卫等均无新增回归（见 §3）。

## 5. 与在库报告的衔接复核

上一轮 `review/REVIEW-272c802..25cf3de.md`：

| 上轮项 | 本轮复核 | 状态 |
|---|---|---|
| M1 更新回滚账本从有值变 `()` 放行 | `scripts/self_update.py:685` 已改为 `no_database=current==() and schema_before==()` | **已修（关闭）** |
| M2 写技能 None/异常未进入 uncertain | `agentcore/skills/registry.py:306-311` 非只读技能异常/None 返回 `uncertain:`，engine 探测并熔断 | **已修（关闭）** |
| M3 测试全局 `__import__` 桩崩溃 | 改用 `sys.modules['loguru']=None` 的隔离方式 | **已修（关闭）** |
| L1 HA WebSocket 总时限缺失 | `homeassistant_skill.py:326` `asyncio.timeout(_TIMEOUT)` 包整轮，命令发出后 TimeoutError 返回 uncertain | **已修（关闭）** |

## 6. 修复优先级建议

1. **P0（本轮 H，先修后发布）**：H1 OneBot 空新键鉴权映射；H2 前导零保护目标校验；H3 Pivot 分组键与展示分离。
2. **P1（安全/副作用契约）**：M1/M2/M3/M4（群管理 group_id、人工确认/文档/schema、结构化 uncertain 熔断、真实适配器返回契约）；M5/M6（图片 uncertain 熔断与多目标 fallback）；M15（cron/预算收尾语义）；M16（Web 清空 `LLM_MAX_TOKENS`）。
3. **P2（资源/性能/隐私）**：M7 日志脱敏；M8 渲染并发/超时；M9–M14 HA 去重、分页、性能；M17 测试隔离；M18 文档权限声称。
4. **P3（L 收敛）**：L1–L13 下轮修复或按规则显式遗留；新增回归放入对应主题测试文件（不新开批次文件）。
