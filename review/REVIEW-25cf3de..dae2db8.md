# YunBot 近期 Commit 评审报告

**评审范围**：`25cf3de..dae2db8`（37 个 commit；`git diff --stat`：72 files changed, 7604 insertions(+), 438 deletions(-)）
**评审日期**：2027-01-02
**评审方式**：5 条只读审查线（verifier 子代理，按文件不重叠）＋主代理逐条静态复核/证伪。本机无 Python/pytest/ruff/pyright/uv/node 运行时，未运行测试或复现脚本；以下结论除 git/文件静态核对外的运行行为均为【推演】，并按静态置信度标注。
**工作区状态**：`main @ dae2db8`；评审开始时 `git status` 干净。评审阶段未修改业务代码、配置、测试或其他受版本控制文件，只新增本报告并更新 `review/REVIEW-WORKFLOW.md` §9 索引；未 commit/push；未连接、查询或修改生产数据库。

### 审查线

1. **用量统计与群管理**：`agentcore/budget.py`、`agentcore/llm/protocols.py`、`plugins/qq_agent_adapter/{admin_general,admin_skills,admin_usage,cron_cmd,export_route,agent_management}.py` 及相关测试。
2. **透视表图片与群成员图片**：`agentcore/pivot.py`、`agentcore/render/{charts,pivot_report}.py`、`agentcore/skills/{access,local,permissions,registry}.py`、`plugins/qq_agent_adapter/{__init__,image_delivery,pivot_image,text_image}.py` 及相关测试。
3. **LLM max tokens 与工具循环**：`agentcore/llm/client.py`、`agentcore/loop/engine.py`、`config.yaml` 及相关测试。
4. **Home Assistant 与 2.0.3 修复**：`agentcore/skills/homeassistant_skill.py`、`scripts/self_update.py`、相关测试与 `eval/*`。
5. **配置/部署/发布/文档**：`.env*`、`settings_spec.py`、`config_write.py`、`config_yaml.py`、`bot.py`、`scripts/deploy.py`、`pyproject.toml`、`uv.lock`、`README.md`、`CHANGELOG.md`、`BACKLOG.md`、`CONTRIBUTING.md`、`docs/**`、`tests/test_{onebot_auth,deploy}.py`、`review/` 旧产物。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **H1**：OneBot 旧键兼容映射被「空值新键」遮蔽，反向 WebSocket 鉴权静默失效（配置态触发；静态高置信推演，未运行复现） |
| 发布建议 | **阻断发布/需修改**：H1 按 §8.3 不可降级；另有群管协议参数/成功判定/前导零绕过/确认门禁/不确定熔断未闭环、HA 去重丢独有实体、收尾预算缺失、CI 统计门禁过期等 M |
| 新增/存量 | H1、M1–M6、M8–M12 为本轮增量引入或本轮门禁暴露；M7 为存量单目标图片投递缺陷经共享层抽取保留并被新技能继承 |
| 计数 | **H1 / M12 / L12**（L 已按主题压缩，原始子项 30+） |
| 测试与门禁 | 本机无运行时：pytest/ruff/pyright/eval/node/`scripts/check_review_docs.py` 均未执行（unknown）；静态核对 `check_changelog`（v2.0.5 vs v2.0.4）通过，但 BACKLOG `--check-stats` 计数在 `bc7aad4` 后已过期，预计 CI docs job 失败（M11） |
| 上轮衔接 | `REVIEW-272c802..25cf3de.md` 的 M1/M2/M3/L1 修复静态复核有效（M2 修复引入过宽异常归类 M6）；上轮未验证面在本机仍 unknown；另发现 FIX 文档复述 CHANGELOG 错归属（M10）与上轮报告 commit 数/索引标签偏差（L12） |

### 各审查线结论

| 审查线 | 主要结论 |
|---|---|
| 1 用量统计与群管理 | M5（群管 M1–M5）；群管动作缺 `group_id`/动作名未证实、成功判定要求 dict、前导零绕过受保护目标、确认实为模型同轮自确认、结构化 `uncertain` 不触发引擎熔断；缓存边界与测试门禁 L |
| 2 透视表与群成员图片 | M2（M6 参数错误误标 uncertain、M7 单目标投递无回执/撤权；M4 图片不确定前缀未熔断与线 1 合并）；图表布局/换行/饼图校验/日志与测试缺口 L |
| 3 LLM 与工具循环 | M1（收尾强制回答未传自适应 `retry_max_tokens`）；自适应提升持续整轮与文档不符、YAML 默认 8 漂移、热更新负数文案、cron/群成员不可执行提示、低步数首步 nudge、测试与 `_meta` 脱节 L |
| 4 HA 与 2.0.3 修复 | M1（同能力桶整平台丢弃丢独有实体，与文档/commit 声称不符）；WS 非超时异常/摘要不去重/分页 0 行/回退键/区域子串/事件循环阻塞/错误码未围栏/测试缺口 L；上轮 4 项修复静态有效 |
| 5 配置/部署/发布/文档 | **H1**（空值新键遮蔽旧键致鉴权静默失效）；M3（M10 CHANGELOG 版本错归属、M11 BACKLOG 统计过期、M12 权限文档残句）；设置写面/测试隔离/部署检查文案/未发版 CHANGELOG L |

## 1. 已实证的问题

> 本章「已实证」指经主代理逐条对照 HEAD 代码、文档、测试与 git 图谱确认成立；因本机无运行时，均未执行动态复现，证据等级按规范标为【推演】。

### H1（安全/配置迁移）旧键兼容映射被「空值新键」遮蔽，反向 WS 鉴权静默失效

**位置**：`bot.py:36-49`（判定在 `:43`）；`docker-compose.yml:82-83`；上游 `nonebot-adapter-onebot 2.4.6` 的 `adapter.py::_check_access_token`。

```python
_LEGACY_ONEBOT_ENV = {
    "ONEBOT_ONEV11_ACCESS_TOKEN": "ONEBOT_V11_ACCESS_TOKEN",
    "ONEBOT_ONEV11_SECRET": "ONEBOT_V11_SECRET",
}
for _old_key, _new_key in _LEGACY_ONEBOT_ENV.items():
    if _old_key not in os.environ:
        continue
    if _new_key in os.environ:          # 空串也判定为「已存在」
        logging.warning("环境变量 %s 已废弃（NoneBot 不读取）；已采用 %s，请删除旧键", ...)
    else:
        os.environ[_new_key] = os.environ[_old_key]
```

**触发条件**：`.env`（compose `env_file` / systemd `EnvironmentFile` 同理）同时含非空旧键 `ONEBOT_ONEV11_ACCESS_TOKEN=<token>` 与新模板空行 `ONEBOT_V11_ACCESS_TOKEN=`（升级时追加新模板行但未迁值即可触发）。`prime()` 的 `load_dotenv()` 先把空串写入 `os.environ`，于是 `_new_key in os.environ` 为真，旧键不映射；NoneBot 读到空 `onebot_v11_access_token`，适配器 `if access_token and ...` 把空串视为**不鉴权**，反向 WS 接受任意客户端连接。`ONEBOT_V11_SECRET` 同理丢失 HTTP 回调签名。

**影响**：`docker-compose.yml:82-83` 默认以 `0.0.0.0:8080` 发布 bot 端口；鉴权关闭时能访问该端口的客户端可伪装协议端注入 OneBot 事件/伪造任意 `user_id` 的私聊事件并截获出站调用，可能触发 superuser 命令或 Agent 工具（越权/隐私泄漏）。即使改为仅回环或防火墙隔离，鉴权静默关闭本身仍违反「权限边界只能收紧」且与 commit「避免已配置鉴权的部署静默变成无鉴权」的目标相反。

**证据等级**：【推演·high 置信度】（`bot.py`/`env_snapshot.py`/`docker-compose.yml` 静态核对；上游适配器 `_check_access_token` 空 token 判定来自子代理读取的 2.4.6 公开源码；**未运行复现**）。

**最小修复**：判定改为「新键有非空值才优先」：`if (os.environ.get(_new_key) or "").strip():` 才告警采用新键，否则映射旧键并告警；补 `test_onebot_auth.py` 用例：新键空+旧键有值 → 映射旧键；新键空+旧键空 → 明确指出无鉴权。可在 `deploy.py check` 增加旧键/空新键检查（见 L11）。**本轮增量引入：是**（`2e7c520`）。

### M1（群管理协议）动作调用缺少 `group_id`，且动作名未见于标准 OneBot v11，核心功能很可能不可用

**位置**：`plugins/qq_agent_adapter/agent_management.py:272-284`（映射与 `params`）。

```python
api = {"mute": "set_group_mute", "unmute": "set_group_unmute",
       "kick": "set_group_kick", "ban": "set_group_ban", "unban": "set_group_unban"}[action]
params: dict[str, Any] = {"user_id": int(target)}
if action == "mute":
    params["duration"] = duration
```

**触发条件/影响**：任何一次 `qq_group_confirm` 实际执行都只传 `user_id`（加 `duration`），从未传当前群 `group_id`。OneBot v11 标准 `set_group_kick` / `set_group_ban` 要求 `group_id`+`user_id`；`set_group_mute`/`set_group_unmute`/`set_group_unban` 非 OneBot v11 标准动作，仓库内除本文件/docs/测试外无其他出处（未核实 SnowLuma 自定义 schema）。协议端无法定位当前群，预期参数错误/失败（未知实现下还有作用到错误群的未知风险，未断言）。测试 `FakeBot` 接受任意动作且只断言参数不含 `group_id`（`tests/test_agent_management.py:50-58,1209-1220`），把错误契约固化。

**证据等级**：【推演】。**最小修复**：`params["group_id"] = int(context.group_id)`；以真实协议端/schema 核实五个动作名及参数（标准 OneBot 下解禁为 `set_group_ban` + `duration=0` 等）；测试断言请求含 `group_id`。**本轮增量引入：是**（`fe7024f`）。

### M2（群管理协议）写操作成功判定要求响应必须是 dict，真实协议端空 data 成功会被误报为 uncertain

**位置**：`agent_management.py:302-303`；对照 `:674-690` 注释/实现与 `:153-165` `_delete_one`。

```python
if not isinstance(response, dict):
    return _uncertain("invalid_group_action_response", action=api, retryable=False)
```

**触发条件/影响**：仓库自身约定 `bot.call_api` 返回 data 负载（`_call_onebot` 注释 `:674-676`；`_delete_one` 以「无异常即成功」判定）。协议端成功执行踢出/封禁/禁言等无返回体写动作时 data 为 `None`，本函数把**已成功**操作报成 `uncertain`。叠加 M4 模型可能换新确认码重试，形成重复副作用。`FakeBot` 固定返回 `{"status":"ok"}`，未覆盖 `None`。

**证据等级**：【推演】。**最小修复**：无异常时接受 `None`/空 dict 为成功，仅对显式失败状态/非零 `retcode` 判失败；补 `response is None` 成功用例。**本轮增量引入：是**（`fe7024f`）。

### M3（群管理自保护）目标 QQ 号前导零可绕过「机器人自身 / 操作者 / SUPERUSERS 受保护」校验

**位置**：`agent_management.py:231-233, 258, 282`。

```python
return text if text.isascii() and text.isdigit() and len(text) <= 20 else ""
...
if target in {context.self_id, context.user_id} or acl.is_superuser_id(target):
    return None, _denied("protected_target")
...
params: dict[str, Any] = {"user_id": int(target)}
```

**触发条件/影响**：传 `target_user_id="000900"`（操作者/超管 `900`）或 `"010001"`（bot `10001`）：字符串保护比较与 `is_superuser_id("000900")` 均不命中，随后 `int()` 变成真实 QQ 号，可对超管或 bot 自身禁言/踢出/封禁；预览仍显示 `000900` 误导管理员。现有测试只覆盖 `"900"`/`"10001"`（`tests/test_agent_management.py:1226-1231`）。

**证据等级**：【推演】。**最小修复**：规范化为 `str(int(text))`（或显式拒绝前导零/全零）后再做保护校验与确认码绑定；补前导零/全零/超长用例。**本轮增量引入：是**（`fe7024f`）。

### M4（语义/重放）引擎 uncertain 熔断只识别 `uncertain:` 前缀，群管 JSON 状态与图片前缀均未接入

**位置**：`agentcore/loop/engine.py:2549-2566`；`agent_management.py:289-303, 924-929`；`plugins/qq_agent_adapter/image_delivery.py:29-32, 71-75, 175`。

```python
# engine.py:2549-2566（两处分支均只认前缀）
if str(raw_result or "").startswith("uncertain:"):
    uncertain_skills.add(func_name)
    active_schemas = [s for s in active_schemas if ... != func_name]
```

**触发条件/影响**：群管工具返回 `_json_result(_uncertain(...))`（JSON 以 `{` 开头，无 `uncertain:` 前缀）；图片发送返回 `IMAGE_UNCERTAIN:`/`IMAGE_PARTIAL:`。两者都不会进入 `uncertain_skills`、不会移除 schema、不注入 `_UNCERTAIN_NUDGE`。模型收到 `{"status":"uncertain","retryable":false}` 后仍可在同一轮重新 prepare 取新码并 confirm；图片同理可能再次调用技能重发（单目标回执甚至无「不重发」提示）。违背「不确定不得重发」。测试 `tests/test_agent_management.py:1307-1309` 还演示超时后 `kick_group_member` 仍返回 `ok`。

**证据等级**：【推演】。**最小修复**：统一不确定回执协议（让工具返回 `uncertain:` 前缀或让引擎识别结构化 status/`IMAGE_UNCERTAIN:`/`IMAGE_PARTIAL:`；非只读技能均加入熔断）；对同一 `(action,target)` 的 uncertain 状态 TTL 内拒绝重签；补引擎级重放用例。**本轮增量**：群管部分新引入（`fe7024f`）；图片前缀行为此前存在于 `text_image.py`，本次共享层抽取与新技能继承。

### M5（确认门禁/声称）群管理「两段确认」实为模型同轮自确认；文档声称管理员核对与实现不符

**位置**：`agent_management.py:321-392`；`docs/features-messaging.md:128-131`。

**触发条件/影响**：prepare 只把 `confirmation_code` 返回给模型，`qq_group_confirm` 是同一模型同轮可调用的工具；模型可在同一轮连续 prepare→confirm，用户从未看到预览、无需回复确认。`tests/test_agent_management.py:1354-1381` 正是同一 `turn_context` 内完成两段调用。文档称「管理员核对预览后，须在同一群把确认码原样提交给 `qq_group_confirm` 才会执行」，与实现不符；superuser 在白名单群被唤醒时群聊其他成员不可信文本会进入上下文（`plugins/qq_agent_adapter/pipeline.py:1354-1386`），提示注入可能诱导模型自确认执行踢人/禁言/封禁。仓库同级 `fs_delete` 走用户回复确认码门禁（`agentcore/workspace/confirm.py`、`workspace_skills.py:212`），本工具弱于此；既有 `ha_control`/`proc_kill` 也采用模型二次调用，故本轮记 M（若复现注入成功应升 H）。

**证据等级**：【推演】。**最小修复**：二选一：真正强制用户侧确认（要求 prepare 后下一条用户消息含确认码，或确认只能由独立用户交互触发并禁止同轮工具链）；或修改文档/产品口径为模型二次确认并加缓解（例如确认前向当前会话输出预览并要求用户回复码、检测同轮自确认）。**本轮增量引入：是**（`fe7024f`）。

### M6（技能执行契约）参数签名错误/校验异常被误标为 `uncertain:` 并熔断整轮工具

**位置**：`agentcore/skills/registry.py:299-312`；`engine.py:2438-2439, 2527-2535, 2558-2566`。

```python
result = await skill.handler(**params)
...
except Exception:
    logger.exception("skill execution failed: %s", name)
    if not skill.read_only:
        return f"uncertain: {name} 执行结果不确定，本轮不再重试。"
```

**触发条件/影响**：`params = dict(kwargs)` 未在 try 前做签名绑定；LLM 多传未定义键（schema 无 `additionalProperties:false`）时 `handler(**params)` 抛 `TypeError`，落入外层 `except`：非只读技能被标 `uncertain:`、引擎移除 schema 并注入不重试提示。实际什么都没执行/没发送，却被标为「结果不确定」，模型也不能在同轮改正参数；只读技能返回通用 `Error:` 同样不合理。此为上一轮 M2 修复时的过宽异常归类。

**证据等级**：【推演】。**最小修复**：进入 try 前用 `inspect.signature(skill.handler).bind(**params)` 预绑定，`TypeError`/校验错误返回 `Error: skill ... invalid parameters`（不熔断）；仅 handler 执行期异常归 `uncertain:`；补多余参数/校验错误回归。**本轮增量引入：是**（`e25bf97`）。

### M7（图片投递，存量继承）单目标分支不过 `delivery_allowed`/不记 `record_delivery`

**位置**：`image_delivery.py:148-180`（多目标分支 `:103-146` 有门禁与回执）；`agentcore/scheduler/agent_turn.py:506-512, 598, 656-665, 683`。

**触发条件/影响**：单目标 cron 注入 `delivery_user_id`/`delivery_group_id`（`agent_turn.py:506-512`），`parsed_targets is None` 走单目标分支。已装 `DeliverySession` 却：① 运行中被撤销的目标不经 `delivery_allowed` 复核，图片仍发出（与 `agent_turn.py:683` 注释「媒体在技能内部发送前同样过闸」不符）；② 不写回执，若模型最终正文为空，`agent_turn` 因 receipts 为空记目标 `failed/empty_output` 并回滚预算，而媒体实际已送达；`/cron run` 失败重跑可能重复投递。旧 `text_image.py` 单目标即如此，本次抽取原样保留并扩散到 `render_pivot_image`。

**证据等级**：【推演】。**最小修复**：单目标分支同样在发送前调 `delivery_allowed(target)`（按 `group:`/`private:` 组装 key），并按结果 `record_delivery`；撤销记 `blocked/target_revoked` 并跳过；补真实 `DeliverySession` 单目标用例。**本轮增量引入：否（存量随抽取保留，新技能继承）**。

### M8（LLM 预算）步数耗尽后的收尾强制回答未沿用自适应 `retry_max_tokens`

**位置**：`engine.py:2250, 2857-2878, 2931-2932`。

```python
messages.append({"role": "user", "content": _FINAL_ANSWER_NUDGE})
final = await self.llm.chat(messages, tools=None)   # 未传 max_tokens
```

**触发条件/影响**：同轮已出现空正文+`finish_reason=length`，`:2871` 已将 `retry_max_tokens` 提升（至少 4096、最多 32768）；循环步数耗尽时收尾调用未传 `max_tokens`，回落到 env/provider/协议默认（可能省略）。若收尾再次 length 空正文，`final_content` 为空落入兜底文案而非使用提升预算拿到正文——#137 症状在最需要预算的终局路径仍复现。测试未断言收尾调用 `max_tokens`。

**证据等级**：【推演】。**最小修复**：`final_kwargs` 在 `retry_max_tokens is not None` 时加 `max_tokens=retry_max_tokens`；补「循环耗尽且此前已提升」用例断言最后一次调用 `max_tokens`。**本轮增量引入：是**（自适应机制未覆盖终局调用）。

### M9（HA 正确性/声称）跨平台去重同能力桶整平台丢弃，丢失独有实体

**位置**：`agentcore/skills/homeassistant_skill.py:935-938, 1039-1044`；`docs/features-skills.md:220`。

```python
if domain == "sensor":
    return ("sensor", dc, unit)   # 能力键不含名称
...
for platform, platform_ids in by_platform.items():
    if platform == best:
        continue
    for index in platform_ids:
        keep.discard(index)          # 整平台非首选实体全部丢弃
        stats["merged"] += 1
```

**触发条件/影响**：同一物理设备（MAC/稳定标识相同）在两个集成平台暴露同一 `(device_class, unit)` 桶内实体数不等，首选平台实体更少且至少一个可用。例：三相电表 3 个 `device_class=power, unit=W` 传感器在 `xiaomi_home`、1 个在 `xiaomi_miot`，优先 `xiaomi_miot` 时其 1 个保留、`xiaomi_home` 3 个全部丢弃，其中 2 个独有传感器从 `ha_state` 列表/查询与 `ha_capabilities` 消失（仅精确 `entity_id` 可找回）；`stats["merged"]` 把独有实体误报为重复。与 commit c08671e「保留独有实体」及 `docs/features-skills.md:220`「某平台独有实体保留」不成立。

**证据等级**：【推演】。**最小修复**：桶内按 `original_name`/名称配对合并，未配对实体保留并标注可能重复；至少在 `len(best_ids)!=len(platform_ids)` 时禁止整桶替换；补「2 vs 1 同 dc/unit 保留额外实体」回归。**本轮增量引入：是**（`c08671e`）。

### M10（发布记录）CHANGELOG 把实际在 2.0.3 发布的 5 项变更错记入 2.0.2 段并事后改写已发布内容

**位置**：`CHANGELOG.md:44-62`（当前 2.0.2 段）、`:35-42`（2.0.3 段）；`review/FIX-272c802..25cf3de.md:69`。

**证据**：`v2.0.2` tag = `ef8bfbc`；`git log v2.0.2..v2.0.3` 中 `f4a3582`（HA 移除实体登记表/控制安全边界）与 `c86e7c9`（恢复群 cron/工具面）等都在 v2.0.2 之后；`git show v2.0.2:CHANGELOG.md` 的 2.0.2 段没有当前 HEAD 2.0.2 段的 5 条（HA 移除登记表、HA 控制安全边界、超管群聊权限放开、cron 降 medium、多目标 cron 回归）。这些条目在 `e25bf97`（2.0.3 发布提交）被写进 2.0.2 段；`2357e3b` 又在已发布的 2.0.2 段插入 2.0.4 才有的 `group_member_allowed` 例外说明。

**影响**：从 v2.0.2 升级的用户在 2.0.3 notes 看不到真实修复，2.0.2 notes 却宣称该版本不具备的安全/权限行为；`FIX` 文档复述错误归属。

**证据等级**：【推演】（git tag/CHANGELOG 静态比对）。**最小修复**：把 5 条移回 2.0.3 段或标注「v2.0.2 后合入，2.0.3 起生效」，删除 2.0.2 段的 2.0.4 追述；可加脚本对比每个 tag 的 CHANGELOG 段与 `prev_tag..tag` 新增面。**本轮增量引入：是**（`e25bf97`/`2357e3b` 在范围内）。

### M11（门禁/统计）BACKLOG DOCS-STATS 在 `bc7aad4` 后新增 11 个测试函数未刷新，CI `--check-stats` 预计失败

**位置**：`BACKLOG.md:6`；`scripts/check_review_docs.py:308-334`；`.github/workflows/ci.yml:180-181`。

**证据**：BACKLOG 块记录 `167 个文件（6216 收集：6091 通过 + 124 跳过 + 1 xfailed + 0 xpassed）` 实测 2026-12-24；最后一次刷新是 `bc7aad4`；其后 `c08671e`（`tests/test_homeassistant_skill.py` +598 行）与 `8501115`（`tests/test_engine_prompt.py` +127 行）等，`git diff bc7aad4..HEAD -- tests/` 新增 `def test_` **11 个**、删除 0 个；文件数仍 167。因此收集数至少 6227+（参数化还会更多），与块内 6216 不符。CI docs job 运行 `check_review_docs.py --check-stats`，`check_stats()` 跑默认 pytest 并精确比较 `(files, collected, passed, skipped, xfailed, xpassed)`，预计报「计数漂移（M13 类）」使 main 变红，与 `CONTRIBUTING.md`「main 始终保持可发布（CI 绿）」冲突。

**证据等级**：【推演】（未实跑 pytest，具体新计数 unknown）。**最小修复**：在 HEAD 有运行时环境执行 `uv run --no-sync python scripts/check_review_docs.py --write-stats` 并提交块更新。**本轮增量引入：是**。

### M12（文档/权限口径）`docs/features-skills.md:272` 仍称「high 档可使用 high 写/执行命令」

**位置**：`docs/features-skills.md:272`；对照 `tests/test_command_levels.py:125-126`（无 high 命令）、`docs/features-messaging.md:58-61`（QQ 写/执行命令统一 medium，high 仅 Agent 工具）。

**影响**：管理员按此理解 `AGENT_PERMISSION_LEVEL`，可能以为 `/cron`、`/export`、`/openclaw` 等需 high；把级别调高会同时开放 Agent 的 `run_shell`/`run_command` 等 high 专属能力，扩大权限面，与 2.0.5 恢复默认 medium 可用的意图相悖。

**证据等级**：【推演】（文档与测试/姊妹文档静态对照）。**最小修复**：改为「QQ 写/执行命令统一 medium（low 纯只读）；high 档只影响 Agent 的 high 专属写/执行技能」。**本轮增量引入：是**（2.0.5 改级别时漏改）。

### L 级问题（压缩列出，共 12 条）

**L1（用量缓存边界与旧账本测试）** `agentcore/budget.py:623-640`：Anthropic usage 只有 `cache_creation_input_tokens`（无 `cache_read_input_tokens` 键）时 `reported=False`，缓存读/写与计数被整体丢弃；OpenAI `prompt_tokens_details={"cached_tokens": None}` 因键存在被当作已上报 0%（与「缺失不误报 0%」意图相悖）。`tests/test_budget.py:263-277` 名为旧账本兼容但先 `record()` 写出新格式，不经过缺 `cache_*` 键的旧 JSON 读取路径（既有 `:510` 只覆盖缺 `by_model/by_route`）。建议任一缓存键存在即已上报、read/write 独立读取、`None` 不算已上报；直接写旧 JSON 断言 `today()/total()`。

**L2（设置写面/默认值漂移）** `settings_spec.py:291-303` + `config_write.py:153-167, 242-246` + `web_page_parts/script_settings.py:738`：`LLM_MAX_TOKENS` 为 `kind="int"`, `default=""`, `min_value=0`，Web 保存空串触发 `empty_value` 422，且 `can_clear` 只允许 str/csv，无清除按钮；设过值后只能写 `0`（启动时 `_env_optional_positive_int` 告警按未配置处理），无法回到文档推荐的「留空=省略」。`plugins/qq_agent_adapter/config_yaml.py:98-105` 的 `agent.max_iterations` YAML_SPECS 默认仍 `"8"`，与 `config.yaml:9`/engine 默认 20 不一致，Web UI schema 默认展示 8。建议允许 `default==""` 的 int 写空或改 str 校验，YAML 默认改 `"20"` 并加断言。

**L3（工具循环预算/文案/测试与文档）** ① `engine.py:2857-2878` 自适应 `retry_max_tokens` 持续整个轮次并覆盖显式 `LLM_MAX_TOKENS`/provider `max_tokens`（至少 4096、可翻倍至 32768），而 `docs/configuration.md:94-95` 只称「下一次重试」；需行为/文档对齐或尊重显式上限。② `engine.py:2329-2347` `remaining_steps` 读实时 `self.max_iterations`，轮首 `range`/`step_limit_notice` 已快照；热更新（`config_yaml.py:642-654`）调小可出现负数提示、调大则文案矛盾；改为轮首局部快照。③ `engine.py:89-92, 2950, 2978-2990` 耗尽提示建议「回复继续/在设置中调大」，但 cron 会话隔离（`agent_turn.py:479`）无法续聊、普通群成员无设置入口；无人值守文案需区分。④ `max_iterations<=3` 时 `step=0` 即满足 `remaining<=3` 注入步数提示，可能抑制唯一一次工具调用（测试只覆盖 5/8）；改 `step>0`/边界并补测。⑤ `tests/test_engine_history.py` 的 `source=adaptive` 只在 FakeLLM 无 `_meta` 时出现，真实 client 走 `_meta` 来源为 `call`（`engine.py:118-128,2840-2851`）；缺收尾 `max_tokens` 断言与「收尾仍空」分支文档/测试对齐。

**L4（群管理测试/审计/脱敏）** ① `tests/test_agent_management.py:50-58, 1209-1220, 1294-1310, 1354-1381`：`FakeBot` 返回 ok 且断言不含 `group_id`；超时用例真实 `asyncio.sleep(10)` 对 8 秒超时（约 8 秒慢测，未 monkeypatch 超时）；注释称禁止换码重放但断言 `kick_group_member` 仍 `ok`；绑定测试未拆分操作者/bot 不匹配；缺前导零、None 成功、审计、引擎级熔断用例。② `agent_management.py:236-243` 的 `_audit_group_action` 仅写 `diagnostics.record` 进程内 50 条环形缓冲（`agentcore/diagnostics.py::_MAX_EVENTS=50`），每个动作 2 条约 25 次覆盖，重启即失且无持久日志行；建议追加结构化日志/审计文件（仅标识符/状态）并补断言不含昵称/正文。③ 确认码未做历史脱敏：`agent_management.py:344-349` 返回 `confirmation_code` 与后续工具参数进入会话历史，`engine.py:2624-2627` 只对 `ha_control` 脱敏；建议同样占位替换（当轮模型仍可见原文）。

**L5（透视/图表输入与布局）** ① `agentcore/render/charts.py:515-536` 行标签过长超过 `plot_w` 时 `max_ticks=1`、首标签居中落到画布左侧被裁；聚合值可达 2e17，`format_axis_number` 输出如 `200000000000M` 超出左侧约 58px 预留；建议截断/换向内对齐、使用 B/T 短格式。② `agentcore/pivot.py:159-168, 129-135, 231-237` 单元格/列名内部 `\n/\r` 未归一化（仅 strip），Pillow 多行文本会越出预留标签高度；列名/指标名全 `---` 时表头可能被 `render/table.py:167-174` 的 `_SEP_LINE` 当分隔行剔除；建议归并空白并防 `---` 表头。③ `pivot.py:498-513` 饼图预检对「存在但全空」分组一律报缺失值，而 `count/sum` 语义应为 0（文档/`test_pivot.py:104-118`），属保守语义不一致；改为按聚合结果判 None 或文档/错误文案明示。④ `pivot.py:478-480` 的 `MAX_SERIES=6` 不可达（列头最 6 或 3 指标），删/对齐。

**L6（图片/注册表日志与测试）** ① `engine.py:141-149, 2455-2460` + `tests/test_engine_tools.py:338`：`uncertain:` 不在 `_REGISTRY_ERROR_RE`，`skill done` 日志仍记 `ok, 31 chars`，运维无法区分不确定副作用；单独输出 uncertain 状态并改断言。② 测试缺口/弱断言：pytest 无「引擎 uncertain 第二次同名调用被跳过且 handler 只执行一次」用例（仅 `eval/cases/batch3.yaml`）；`group_member_allowed` 未覆盖 `default_permission!="public"`、非 ASCII 身份、grant 边界；`tests/test_pivot_render.py` 未覆盖全负值、单点、全 0、交叉表 avg 全 None、长标签/大数值、30×6；`test_l14_render_has_concurrency_gate` 用 `_value <= 2`（改 1 仍过）。

**L7（HA 去重/摘要/分页边界）** ① `homeassistant_skill.py:1358-1361` 无筛选摘要 `_state_summary(states,total)` 未去重，「共 N 个实体」与筛选/去重路径不一致；加载注册表去重或标注未去重。② `:561-573, 993-1000` 回退键 `manufacturer|model|area|device_name` 可能把两台无稳定标识的同名同型号同区域设备并为一台；收紧条件或仅标注不丢弃。③ `:858-865` 区域子串双向包含且静默（无 `area_note`），会扩大/合并范围；单向或输出提示。④ `:1657-1711` `ha_capabilities` 极端截断可弹光所有行后输出 0 行并提示同一 `offset`（无进展）；`shown==0 && remaining>0` 应提示缩小 query/domain 或优先截断服务清单。⑤ `:1358` `limit=""` 解析为默认 20 但 `limit is not None` 为真被当已筛选；按解析后/显式标志判定。

**L8（HA 连接/性能/围栏）** ① `homeassistant_skill.py:346-368` `command_sent=True` 后非 `TimeoutError` 异常（ConnectionClosed/OSError）返回普通失败而非 `uncertain:`；虽仅只读 recorder 命令，也应对已发命令统一 uncertain。② `:613-630, 518-528, 773-836, 880-917` 同步 `SequenceMatcher`/评分/建议在事件循环内，实体数百~千级预计数百 ms 阻塞（未实测）；注册表 WS 不可用时每次 `wait_for(2s)`+`close_timeout` 清理，且失败缓存仅 30s；建议缓存/限流/`to_thread` 与更长失败 TTL。③ `:355-359` HA 返回的 `error.code` 未围栏直接进入错误串（`25cf3de` 已存在，本轮 `_ws_call` 重写未修）；建议白名单截断或围栏。

**L9（HA 测试缺口）** `tests/test_homeassistant_skill.py:315-662, 1490-1759`：缺 `limit/offset` 非法值（0、负、>100、>1e6、非整数、bool）、`ha_capabilities` offset/超界/字符截断、去重首选/非首选实体数不等（M9）、`_ws_call` 认证阶段超时不标 uncertain、`_state_summary` 超 4000 截断断言；随 M9/L7 修复补齐。

**L10（命令权限测试反向门禁）** `tests/test_command_levels.py:125-126` 断言「不存在 high 命令」，把一次策略放宽锁成 CI 反向门禁（未来收紧回 high 会红），并删除逐命令集合断言；改为显式期望表或把「QQ 命令统一 medium」写成产品决定并保留逐命令断言。注意：`/2fa`、`/skill`（market）仍 `private_only=True`，`/export`、`/openclaw`、`/skillinstall`、`/skilluninstall` 无 `private_only` 且 superuser 在允许群可用（见 L11 措辞）。

**L11（CHANGELOG/部署检查声称与未发版记录）** ① `CHANGELOG.md:29` 称「同步模板、文档与部署检查」，但 `scripts/deploy.py:291-380` `cmd_check` 只查 LLM 三项、`SUPERUSERS`、`DATABASE_URL`，全文件无 ONEBOT 键校验（只有 `:829` 提示文案改动）；要么在 `cmd_check` 检出旧键/空新键，要么收窄措辞。② `CHANGELOG.md:1-7` 无 `[Unreleased]`，v2.0.5 tag 之后 7 个提交（`00a36bc`/`bc7aad4`/`73b4073`/`c08671e`/`eb3f031`/`8501115`/`dae2db8`）含新用户面 env `AGENT_HA_PLATFORM_PRIORITY`、HA 去重/发现分页、默认 `max_iterations` 20 与耗尽提示，均未入 CHANGELOG；`check_changelog` 只比较 tag..prev_tag 不会报警，建议恢复 Unreleased 或下一发版前补齐。③ `CHANGELOG.md:15` 称 6 个命令「继续保留 superuser、群白名单与私聊限制」，实际仅 `/2fa` 与 `/skill` 为 `private_only`（`admin_general.py:65`、`admin_skills.py:69`）；`/export`、`/openclaw`、`/skillinstall`/`/skilluninstall` 无该限制，措辞不精确。

**L12（测试隔离与评审留痕）** ① `tests/test_onebot_auth.py:48-63` 子进程 `cwd=tmp_path` 且 env 精简，但 `bot.py:12` `prime()`→`load_dotenv()` 的 `find_dotenv` 从调用方文件路径（`agentcore/env_snapshot.py`）向上找仓库根 `.env`，不随 cwd；开发机 `.env` 含 `ONEBOT_V11_*` 会污染探针导致 `test_legacy_keys_are_mapped_with_warning` 失败（不会假通过但违反测试环境显式设置要求）；给子进程加 `PYTHON_DOTENV_DISABLED=1` 或可控 `dotenv_path`。② `review/REVIEW-272c802..25cf3de.md:3` 写「21 个 commit」，`git rev-list --count 272c802..25cf3de` 实为 24（`--no-merges` 17 / first-parent 14）；`REVIEW-WORKFLOW.md:233` 的「2.0.1 增量」实际覆盖 v2.0.1–v2.0.2；本报告未改动历史产物，仅记录留痕偏差。

### L 级批量关闭计划（单轮 L=12 > 10）

- **下一修复周期关闭（8 条）**：L1（缓存边界+旧 JSON 测试）、L2（设置写面/默认值）、L3（步数文案/文档/测试）、L4（群管脱敏/审计/测试，关键测试随 M1–M5 同修）、L5（图表布局/输入/饼图/死检查）、L6（日志状态+关键断言）、L11（CHANGELOG/部署检查/Unreleased）、L12（测试隔离+留痕纠错）。
- **显式遗留（4 条，附理由）**：L7（HA 去重/摘要/分页低频边界，除 M9 主缺陷外仅影响候选/提示，需真实 HA 实体数据验证后与下轮 HA 专项处理）、L8（HA 只读 WS 非超时异常与事件循环阻塞/存量错误码围栏，无副作用重放风险，需真实 HA 与性能基准实测）、L9（HA 边界测试随 L7/M9 修复一并补齐，单列遗留避免重复排期）、L10（「无 high 命令」测试是否保留是产品权限策略决定，确认后改显式集合，本轮只记录不阻塞）。

## 2. 被证伪的发现

**已证伪（排除的怀疑）**

- **「HIGH→MEDIUM 命令降级会让普通用户绕过」**：证伪。普通用户/伪身份/非白名单群/私聊均按 `command_levels.action_allowed` 拒绝；`/2fa`/`/skill` 仍 `private_only` 且 handler 二次校验 superuser；未发现普通用户拿管理命令路径。确实是一次策略放宽（`/2fa`、`/skill` 等默认 medium 即可用），是否接受由产品安全策略判断；反向门禁见 L10。
- **「新增 `AGENT_USAGE_SHOW_CRON` 默认开是新隐私回归」**：证伪（行为未变）。`/status` 一直对白名单群普通成员展示定时任务摘要；新增开关只是允许 Web 关闭，默认 1 保持原行为。
- **「缓存指标改变预算/输入口径或成本计费错误」**：证伪为本轮声称范围；文档明确独立统计维度，不改变原输入/预算口径。Anthropic 缓存 token 不计预算、成本未折抵缓存属存量口径，不列本轮缺陷。
- **「`admin_view` 与 ACL superuser 双来源不一致可泄露路由」**：未发现新增风险；非管理员始终 `include_routes=False`，两源在正常配置同源，非本轮引入。
- **「普通群员可借 `delivery_targets`/`delivery_group_id` 把图片发到其他群/私聊」**：证伪。引擎先 `func_args.pop` 再显式注入，模型同名参数会触发 `TypeError`（被捕获不执行 handler），无发送路径。
- **「`group_member_allowed` 外溢到私聊/非白名单群/cron 伪群/写技能；manifest/安装技能可开启」**：证伪。默认 False；仅白名单群普通数字成员可见公开只读面；`SkillRegistry.install` 不传该参数；`explicit_group_tool` 仅在非 superuser 分支求值；`default_permission != "public"` 更严格拒绝。
- **「`text_image` 抽取改变回执/降级/并发语义」**：证伪。与原实现等价搬迁；单目标缺口为存量（M7）。
- **「HA 去重会误删无 platform/同平台实体、`_available_areas`/精确 entity_id/`ha_control` 受影响」**：证伪。无 platform 实体不进 `by_platform`，同平台不合并，最佳平台内部实体保留；精确 entity_id 在过滤前返回，`ha_control` 无 diff；去重 M9 仅针对同能力桶不同平台数量不等。
- **「HA M2 修复会让正常 `None` 写技能被误报 uncertain」**：静态扫描未见以 `None` 表示成功的已注册 handler（只读 None 仍转 `""`）；无法静态排除间接辅助函数路径，运行时全量测试待验。
- **LLM 侧**：步数 nudge 非新增提示注入面（静态可信文本、每轮一次，不改变工具权限/不确定集合）；Anthropic 同 role user 会合并（不会 400）；长回复分片不截断末尾提示；自适应 boost 有界（`max_empty_turns=2`、上限 32768）且工具重放仍受 `uncertain_skills` 约束；空/脏 `LLM_MAX_TOKENS` 不会启动失败；记账不双计；测试对 `_CFG` 替身用 monkeypatch 还原。
- **配置/部署侧**：`ONEBOT_V11_*` 键名经上游 2.4.6 别名确认为 NoneBot 实际读取；新键缺失时旧键映射在 `.env`/compose/systemd 路径有效；警告不泄露密钥；`test_deploy` 全路径重定向 `tmp_path` 不碰仓库真文件；`deploy.py` 的 `config.yaml` 目录预检在 docker 调用前失败；镜像名/加速说明与 workflow/README 一致（静态）；`settings_spec.ENV_SPECS` 225 键与 `.env.example` 双向一致、`.env.minimal.example` 为子集、secret 21 与文档一致；版本 2.0.5 五处齐平，依赖仅版本号变化无增删。

**存疑/待运行验证**

- H1 的最小复现（NoneBot/适配器实际加载空串行为、端口可达性）未执行；M1/M2 依赖 SnowLuma 自定义 action/schema 与 `call_api` 空 data 的真实契约，未连接协议端实证。
- M5 提示注入实际能否驱动模型同轮自确认未构造复现；结构性缺口已确认。
- `fonts._cover_cache`（`agentcore/render/fonts.py:132-142`）多线程无锁访问为存量、未在本轮 diff，不单独计入；新图表路径调用频次增加可能放大静默回退风险。
- `asyncio.wait_for` 只包 `to_thread` 不含信号量排队时间（`pivot_image.py:91-95`、`text_image.py:97-101`）为存量模式，未实测。
- 历史评审/修复文档中的 pytest/ruff/数字（如 5916 passed、12 passed）无法在本环境复核，均 unknown。
- `docs/deploy-nas.md` 第三方镜像源可达性/digest 时点性外部声称未联网核实。

## 3. 测试与文档状况

### 3.1 实跑与未验证面

本机环境探测：无 `.venv`；`Get-Command python,py,uv,ruff,pytest,node` 均缺失（`python` 仅 WindowsApps 别名），因此**未执行**：完整 pytest、ruff check/format、pyright agentcore、eval、`scripts/check_review_docs.py`、`--check-stats`、任何 JS/Node 用例、任何真实协议端/HA/PG/docker 验证。测试收集/通过数均 unknown；本报告未编造任何测试输出。仅执行了只读 git 检查（`rev-list`=37、`diff --stat` 72 files/+7604/-438、tag 图谱、diff 统计）。

未验证面清单（环境具备时补验）：

1. H1 的 NoneBot 2.5.0 + adapter 2.4.6 空 token 行为与最小连接复现（含端口暴露面）。
2. 真实 OneBot 协议端（SnowLuma）对 `set_group_*` 五个动作名、缺失 `group_id`、空 `None` data 的处理；M1/M2 修复后的真实契约。
3. 完整 pytest（含 PG 套件、CI `--check-stats` 实际失败文本/新收集数）、ruff、pyright、eval 全量；`check_review_docs.py` 归档闸与 `--check-stats`。
4. Home Assistant 真实实例下的去重/分页/摘要/WS 超时/性能；M9 复现。
5. 真实 NAS/docker/systemd/镜像拉取与前端 Web 设置页交互（LLM_MAX_TOKENS 保存/清除、默认值展示）。
6. Windows 与 Linux CI 差异（脚本统计口径见 BACKLOG 注记，本机无运行时无法核对）。

### 3.2 文档与声称核对

| 声称来源 | 核对结论 |
|---|---|
| `a032396` 缓存用量指标 + 管理命令恢复 | 缓存字段/展示开关/命令级别与实现一致；边界 L1、反向门禁 L10 |
| `fe7024f` 群管理工具与两段确认 | 确认状态机骨架/上限/TTL/一次性存在；但缺 `group_id`/动作名未证实（M1）、dict 成功判定（M2）、前导零（M3）、JSON uncertain 不熔断（M4）、管理员核对未强制（M5）——「可用的带确认群管理」声称夸大 |
| `2357e3b` 透视表图片 + 群员开放 | 输入校验/渲染限额/权限默认 fail-closed 与实现基本一致；单目标投递存量缺口（M7）、异常过宽（M6）、图表边界 L5/L6 |
| `e25bf97` 2.0.3 修复 + 发布 | 代码修复静态有效（M1/M2/M3/L1 复核见 §5）；CHANGELOG 把 2.0.3 内容写入 2.0.2 段（M10），测试日志修复真实 |
| `2e7c520` OneBot env 键名 | 新键名/别名/映射/告警基本正确；空值新键遮蔽旧键（H1）、`deploy.py check` 未同步（L11）、测试隔离 `.env`（L12） |
| `2585c1d` NAS 文档/镜像/config.yaml 目录修复 | 静态属实（文档/预检/docker 调用前失败/测试断言）；第三方源可达性存疑 |
| `00a36bc` HA 实体发现与分页 | 参数/筛选/注册表缓存大部分属实；摘要不去重（L7）、capabilities 0 行分页/边界（L7）、测试缺口 L9 |
| `c08671e` HA 跨平台去重 | 稳定标识/优先级/回退实现存在；「保留独有实体」不成立（M9）、回退键/区域子串 L7 |
| `8501115` 工具循环步数预算 | 默认 20/剩余提示/耗尽文案与文档基本一致；YAML 默认 8（L2）、收尾预算 M8、文案/热更新/测试 L3 |
| `cb0d30e` LLM max_tokens 修复 | 解析优先级/省略/Anthropic 8192/自适应上界与日志基本一致；终局调用 M8、文档持续整轮偏差 L3 |
| `2.0.4`/`2.0.5` 发布 | 版本五处齐平、依赖无增删、`check_changelog` v2.0.5 vs v2.0.4 静态通过；但 2.0.2/2.0.3 归属错（M10）、v2.0.5 后 7 提交未记（L11）、BACKLOG 统计过期（M11）、权限文档残句（M12） |
| `docs/features-messaging.md:128-131` | 「管理员核对预览」与实现不符（M5）；`:58-61` 命令级别口径较准确 |
| `docs/features-skills.md:220/272` | 去重「独有实体保留」不成立（M9）；「high 档可使用 high 写/执行命令」与 2.0.5 命令级别不符（M12） |
| `scripts/check_review_docs.py` 静态模拟 | 225 env 键一致、15 篇 docs README 链接无断链、索引/位置/发布检查（v2.0.5 vs v2.0.4）静态通过（审查时 102 份产物；未执行脚本） |

### 3.3 §8.3 Quality Gate 结论

- 本范围存在 **H1** 级风险路径（即使为静态推演，尚待运行时复现）：按 §8.3 对无法本地复现的 H 级路径**一律阻断合并/发布，不可降级**。在最小复现确认前，**阻断发布/需修改**；若复现证伪该链路，可降级记录。
- M 级中 M1/M2（真实协议端）、M5（提示注入）、M9（HA 真实数据）、M11（CI 实际 `--check-stats`）属无法在本机完全复现的环境面：已在本报告显式声明为「未验证面」，具备环境时补验后才可释放门禁。
- 上轮 `REVIEW-272c802..25cf3de.md` 的未验证面（完整套件退出码/真实环境）本轮仍 unknown；其中 M1/M2/M3/L1 修复已做静态复核（§5），不能替代实跑。
- 归档闸 `scripts/check_review_docs.py` 未执行（无 Python），报告位置与索引链接按同目录相对链接人工核对；需在有运行时环境补跑（并注意 M11 的 `--check-stats` 会失败，应先修 BACKLOG 计数）。

## 4. 已验证为「无问题」的关键项

（均为静态阅读/对照，方法注明；运行行为未实测。）

1. **命令降级后的权限门禁**：`admin_general.py:57-66`（`/2fa`）、`admin_skills.py:60-69`（`/skill` market）、`cron_cmd.py:46-56`、`export_route.py:36-46` 与 `admin_general.py:189-199` 等 handler 均有 `is_allowed`/`is_superuser_id` 复查；普通用户只能走 low+read_only 白名单群路径，未发现普通群员借降级获得管理命令。
2. **群管理双层门禁与确认状态机基本性质**：五个动作与 `qq_group_confirm` 注册为 `permission="superuser"`、`min_level="medium"`、`read_only=False`；handler 内 `_group_action_context` 再校验 superuser/白名单群/目标/时长；确认码 `secrets.token_urlsafe(24)`、`time.monotonic()` 180s TTL、取出即 pop、绑定 bot/群/操作者/动作/目标/时长、待确认上限 32 FIFO、prepare 不 await 协议端；相关测试覆盖过期/重放/跨群/上限等基本路径。
3. **缓存用量主路径**：OpenAI `prompt_tokens_details.cached_tokens` 不改变 `prompt` 原口径；Anthropic `parse()` 透传 cache 字段；`min(read, input_tokens)` 防命中率 >100%；`_token_count` 拒绝 bool/str/负数；`record()` 仅累计正值并递增计数；旧账本 `_day()` 补齐四个缓存键、`total()` 缺键按 0；`/usage` 未上报不显示且有除零保护；缓存读/写/计数为独立字段不改原预算字段。
4. **展示开关隐私边界**：`AGENT_USAGE_SHOW_ROUTES` 只在 `admin_view` 为真生效、非管理员始终 `include_routes=False`；`AGENT_USAGE_SHOW_CRON` 只控制 `/status` 定时摘要行；均用 `env_bool` 脏值告警回退默认；新键在 `settings_spec` 登记且测试调用真实 handler。
5. **`max_tokens` 解析与记账**：优先级 call > provider > `LLM_MAX_TOKENS` > 协议默认；OpenAI 全未设置省略 `max_tokens`；Anthropic 默认 8192；`probe_body` 显式 16；非法/非正 env 告警按未配置；`_meta` 记录来源/值不参与记账；失败响应无 usage 不双计；自适应上限 32768 且有界。
6. **透视表渲染安全/资源边界**：`pivot.py` 校验列数（≤12）、行数（≤200）、row_fields（1–2）、指标（1–3）、列组（≤6）、字符上限；不读文件/不联网/不执行公式/HTML/JS；渲染固定 900 宽、高 ≤4000、PNG ≤5MB、10s 超时+信号量 2；`render_table_png` 上限保证 pivot 不会触发 `None→no_font` 误报；日志仅规模/结果/异常类型不含单元格；无除零/无界循环。
7. **图片权限模型**：`group_member_allowed` 默认 False，仅 `render_text_image`/`render_pivot_image` 显式 True；普通数字成员仅在真实白名单群可见/可调；私聊/非白名单群/`__cron_multi_group__` 拒绝；`SkillRegistry.install` 不传该参数；`explicit_group_tool` 仅非 superuser 分支；参数注入受引擎 pop + 签名约束。
8. **HA 去重主路径与缓存**：规范化 MAC、`connections/identifiers`（mac/serial/imei/uuid/sn）、状态属性 mac、平台优先级解析/不可用回退、冲突数值标注、同名能力键（非同桶）保留、空/缺失平台不合并、精确 entity_id 查询与 `ha_control` 未改；`_REGISTRY_CACHE` 按 base URL 键控、成功 300s/失败 30s TTL、响应 2MB 上限、结果 4000 字符；注册表失败回退并提示，area 过滤 fail-closed。
9. **HA WS 总时限与取消**：`async with asyncio.timeout(_TIMEOUT)` 覆盖连接/认证/命令；`command_sent` 后超时返回 `uncertain:`；`CancelledError`（BaseException）不被 `except Exception` 吞；`_registry_command` 超时返回 None；`tests/test_homeassistant_skill.py` SlowWS 用例对旧实现会失败。
10. **上轮修复三项 + L1**：`self_update.py:685-686` 仅 `current == () and schema_before == ()` 放行（两条拒绝回归有效）；`registry.py:302-312` 非只读 None/异常返回 `uncertain:`（但见 M6 过宽）；`tests/test_logging_setup.py:236-242` 改 `sys.modules["loguru"]=None` 且全测试无 `__import__` 补丁，`logging_setup.py:66-96` 捕获 ImportError；HA WS 总 deadline 已修（非超时异常残余 L8）。
11. **OneBot 环境/config 部署路径**：上游 2.4.6 `Config` alias 为 `onebot_v11_access_token`/`onebot_v11_secret`，新键名正确；`compose env_file: .env`、systemd EnvironmentFile、宿主 `prime()` 均能把旧键带入进程环境；警告不打印值，测试断言 token/secret 不入日志；`test_onebot_auth` 断言真实 WS 1008 关闭码；`test_deploy` 新用例全部重定向 `tmp_path` 且断言 docker 调用列表为空；`deploy.py` `config.yaml is_dir()` 预检在任何 docker 调用前失败并给修复提示。
12. **配置键与版本/依赖**：`settings_spec.ENV_SPECS` 与 `.env.example` 均 225 个唯一键双向一致、`.env.minimal.example` 为子集、secret 21 与文档一致；`AGENT_USAGE_SHOW_ROUTES/CRON`、`AGENT_HA_PLATFORM_PRIORITY` 的类型/默认值/读取逻辑一致，`live=True` 因 `apply_runtime` 回写 `os.environ` 保存即生效；`pyproject.toml`、`uv.lock`、README 徽章、CONTRIBUTING `release/2.0.5`、CHANGELOG 2.0.5 五处版本一致；`pyproject`/`uv.lock` diff 仅项目版本号，无依赖增删。
13. **默认步数 20 与文档一致性**：`config.yaml:9`、`AgentEngine` 默认 20、`docs/PITFALLS.md:46`、`docs/features-messaging.md:242-249`、`tests/test_engine.py:1453,1462-1464` 一致；热更新入口仍存在（`config_yaml.py:642-654`，测试 `test_config_yaml.py:152-163`）；文档 `eval/README.md`/`batch3.yaml` XFAIL 处理与 `tests/test_agent_eval.py:142` 机制一致。
14. **评审产物结构静态核对**：审查时 `review/` 102 份 REVIEW/FIX/AC/INSTRUCTION/PR 产物均在 `REVIEW-WORKFLOW.md` 索引且相对链接无断链，`review/` 外无同名产物散落；README 15 个 `docs/*.md` 链接无缺失；`check_changelog` 静态模拟 v2.0.5 vs v2.0.4 通过；`@registry.register` 计数 57 与 BACKLOG「57 个内置工具」一致（但 BACKLOG 测试计数见 M11）。

## 5. 与在库报告的衔接复核

上轮报告：`review/REVIEW-272c802..25cf3de.md`；修复记录：`review/FIX-272c802..25cf3de.md`。

| 上轮项 | 本轮静态核验 | 状态 |
|---|---|---|
| M1 回滚账本从有值变 `()` 仍可回滚 | `scripts/self_update.py:685-686` 仅 `current == () and schema_before == ()` 放行；`tests/test_self_update.py` 两条拒绝回归对旧逻辑会失败，允许用例改为空 `schema_before` | **已修复（静态有效）**【推演】 |
| M2 写技能 None/异常被重放 | `registry.py:302-312` 非只读 None/异常→`uncertain:`，只读保持语义；`engine.py:2478-2482,2549-2566,2787-2789` 消费；`tests/test_permissions.py:81-103`、`test_engine_tools.py:321-341`；`eval/cases/batch3.yaml` 去 XFAIL、`eval/README.md` 同步 | **已修复（静态有效）**，但外层 `except` 过宽（本轮 M6）且引擎前缀识别遗漏（M4）【推演】 |
| M3 全局 `__import__` 桩致 pytest 崩溃 | `tests/test_logging_setup.py:236-242` 改 `monkeypatch.setitem(sys.modules,"loguru",None)`；全测试无 `__import__` 补丁；`logging_setup.py` 捕 ImportError | **已修复（静态有效）**；真实 pytest 退出码 unknown【推演】 |
| L1 HA WS 无整体 deadline | `homeassistant_skill.py:326-368` `asyncio.timeout(_TIMEOUT)` 覆盖全过程；命令已发超时返回 `uncertain:`；新增 SlowWS 用例旧实现必失败 | **超时路径已修复（静态有效）**；非超时异常残余本轮 L8【推演】 |

补充衔接结论：

- `FIX-272c802..25cf3de.md:69` 复述了把 2.0.3 内容写入 2.0.2 段的错误归属（本轮 M10）。
- 上轮报告头部「21 个 commit」实为 24（`git rev-list --count 272c802..25cf3de`），索引标签「2.0.1 增量」实际覆盖 v2.0.1–v2.0.2（本轮 L12 记录，未改历史产物）。
- 上轮 FIX §3 的测试/lint/eval 数字本机无法复跑，全部 unknown；上轮未验证面（完整套件退出码等）仍未销项。
- 上轮 M13 类统计漂移在本轮再次出现（M11），说明仅依赖发布 tag 门禁无法防止 main 分支统计过期。

## 6. 修复优先级建议

**P0（阻断发布，先修或补验）**

1. **H1**：`bot.py` 映射改为空值新键不遮蔽旧键（仅非空新键优先）；补新键空+旧键非空/两者空回归；`deploy.py check` 可加对应预检；在有环境时做最小复现确认空 token 反向 WS 行为。
2. **M1/M2**：群管 `_call_group_action` 增加 `group_id` 并核实 SnowLuma 五个 action 名/参数；`_call_onebot`/`_call_group_action` 对无返回体成功（None）判成功；更新 `FakeBot` 契约并补真实形状测试。
3. **M3/M4/M5**：目标 QQ 规范化后再做 protected_target 校验；统一工具不确定回执协议（`uncertain:` 前缀或引擎识别 JSON/`IMAGE_*` 前缀）并补引擎级重放测试；群管确认必须由用户侧参与/禁止同轮自确认，否则修改文档口径并在注入复现后评估升 H。
4. **M6**：`registry.execute` 在 try 前 `inspect.signature.bind`，参数错误返回 `Error:` 不熔断；补多余参数/校验异常用例。
5. **M7**：单目标 `deliver_image` 发送前 `delivery_allowed`、发送后 `record_delivery`（撤销跳过、状态回执），补真实 `DeliverySession` 单目标用例。
6. **M8**：收尾 `self.llm.chat` 传入自适应 `retry_max_tokens`，补「中途空正文提升+步数耗尽」断言。
7. **M9**：HA 去重改为桶内配对保留独有实体（或数量不等不整桶替换），补 2-vs-1 同 dc/unit 回归，并修正 docs/commit 声称。
8. **M10**：修正 CHANGELOG 2.0.2/2.0.3 归属，删除 2.0.2 段的 2.0.4 追述；同步修正 FIX 文档引用或在后续 FIX 说明。
9. **M11**：在有运行时环境执行 `uv run --no-sync python scripts/check_review_docs.py --write-stats` 刷新 BACKLOG；随后跑完整 `check_review_docs.py --check-stats`。
10. **M12**：更新 `docs/features-skills.md:272` 权限描述与 features-messaging 一致。

**P1（健壮性/测试/文档，随修复周期关闭）**

- L1–L6、L11、L12 按批量计划在下一修复周期关闭（测试隔离 `PYTHON_DOTENV_DISABLED=1`、CHANGELOG Unreleased、缓存旧账本用例、Web 设置清除语义、YAML 默认 20、步骤文案快照/场景化、图表换行/布局、群管脱敏/审计持久日志等）。
- 修复验收要求：每条 M/L 修复带回归测试（放进对应主题测试文件，文件头注明来源评审），跑完整 pytest + `ruff check`/`ruff format --check` + `pyright agentcore` + eval + `scripts/check_review_docs.py --check-stats`；PG 只用隔离 scratch 库，禁止生产库；Web JS 若改动跑 Node 语法/DOM 用例；产出 `review/FIX-25cf3de..dae2db8.md` 逐条列修复/遗留/降级。

**P2（显式遗留）**

- L7、L8、L9、L10 按 §1 批量关闭计划显式遗留，理由已列；下轮评审必须逐项销项或给出修复/保留理由（同条 L 不得连续两轮遗留）。
- 未验证面（真实 OneBot 协议端、HA、PG/CI、NAS/Docker/前端交互）在具备环境时补验；尤其 M11 的 CI 统计与 H1 复现优先。

---

**评审结论**：**阻断发布/需修改**（H1 + M12 + L12；H1 为静态推演，未运行复现；全部测试/lint/pyright/eval/归档闸在本机 unknown）。
