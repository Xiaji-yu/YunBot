# YunBot 工具权限专题评审报告

**评审范围**：`e01eefa`（当前 HEAD）工具权限链路专题；覆盖 cron/scheduler → `AccessPolicy`/`SkillRegistry` → engine，以及插件技能注册声明
**评审日期**：2026-12-25
**评审方式**：当前模型只读审查 + 主代理实跑复现（内存注册真实 `PermissionChecker`/`SkillRegistry`）+ 全量 pytest、ruff、pyright
**工作区状态**：不干净。`feat/llm-protocols` 上存在与本次评审无关的 LLM 多协议/Web 设置未提交改动（`.env.example`、`AGENTS.md`、`README.md`、`agentcore/llm/*`、`docs/configuration.md`、Web 文件/测试及 3 个未跟踪测试文件）；本轮未修改业务代码、配置或测试，只新增本报告并更新评审索引。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | 无 H；发现 M×2，均为功能/声明不一致，未发现权限提升或越权 |
| 工具可见性与执行一致性 | `get_schemas()` 与 `execute()` 共用 `_is_allowed()`，未发现“ schema 可见但执行可越权”或反向泄漏 |
| 非 trusted cron | 仅群/私混合或多群目标走 `__cron_multi_group__` 哨兵时保留 public low 工具面；单群、同群多目标、纯私聊目标仍为空工具列表（M1，已复现） |
| 普通群成员技能面 | `render_text_image`/`render_pivot_image` 显式例外正常；`my_group_review` 实际 fail-closed，但文档声称群友可直接唤醒（M2，已复现） |
| 声称核对 | `CHANGELOG.md` 对多目标 cron 的恢复范围小于代码/文档暗示，且与 2.0.0 安全声明并存矛盾 |
| 测试 | 全量 `6210 passed, 124 skipped, 1 xfailed`；ruff check 通过；CI 范围 ruff format 通过；pyright 0 errors |
| 门禁结论 | 无 H；M1/M2 均已在本地复现其机制，不涉及需生产库或真机才能判断的代码缺陷。产品是否要求开放某能力仍需产品语义确认 |

## 1. 已实证的问题

### M1：非 trusted cron 的工具面仍按目标组合分裂，单群/同群多目标/纯私聊目标为空

**位置**

- `agentcore/scheduler/agent_turn.py:474-512`
- `agentcore/skills/access.py:200-243`
- 对照测试：`tests/test_permission_integration.py:276-301`、`tests/test_scheduler_jobs.py:2039-2105`

**证据（已复现）**

`agent_turn.py` 对非 trusted cron 始终使用伪身份，并按目标组合选择 where 轴：

```python
context = {
    "user_id": f"cron:{job.id}",
    "group_id": None,
    # ...
}
if multi_target:
    context["group_id"] = (
        next(iter(group_ids))
        if len(group_ids) == 1 and not has_private
        else "__cron_multi_group__"
        if group_ids
        else None
    )
else:
    kind, ident = parsed
    context["group_id"] = str(ident) if kind == "group" else None
```

但 `AccessPolicy.evaluate()` 只给“cron 伪身份 + group 场景 + `__cron_multi_group__` 哨兵”开放 `identity_allowed`：

```python
cron_multi_public_allowed = (
    bool(identity)
    and identity.startswith("cron:")
    and (scene == "group" and group_id == CRON_MULTI_GROUP)
)
identity_allowed = bool(identity) and (
    (is_superuser and (scene == "private" or group_allowed))
    or ordinary_group_allowed
    or cron_multi_public_allowed
)
```

用真实 `SkillRegistry` 与 `PermissionChecker(superusers=set(), allowed_groups={"20002", "20005"})`，注册 `public_read(read_only=True)` 和 `render_text_image(group_member_allowed=True)`，经 `AgentTurnRunner` 生成上下文后结果如下：

| 非 trusted 目标组合 | 实际 `group_id` | schemas |
|---|---|---|
| 单群 | `20002` | `[]` |
| 单私聊 | `None` | `[]` |
| 同群多目标 | `20002` | `[]` |
| 纯私聊多目标 | `None` | `[]` |
| 群 + 私 | `__cron_multi_group__` | `public_read`, `render_text_image` |
| 多群 | `__cron_multi_group__` | `public_read`, `render_text_image` |

**影响**

单群、同群多目标、纯私聊等非 trusted `agent_turn` 没有任何可用工具，模型无法搜索、汇总或渲染，与本次线上“资讯摘要轮次工具为空”的问题同源。现有测试 `test_non_trusted_cron_gets_no_skill_in_allowed_group` 明确锁定了单群空工具面，而 `test_mixed_target_where_axis_keeps_public_skills` 又要求混合目标非空，说明权限契约本身不一致。

这不是越权：错误方向是 fail-closed 误拒。修复时不能只放开 cron 私聊的 `identity_allowed`；`allows_skill()` 的 private 分支（`access.py:104-112`）当前不检查 `permission`，非 superuser 可能借此获得 `permission=private` 的 low 只读技能。若统一 cron 工具面，必须同时把 private 分支收窄为 public，并保留 public + low + sessions 边界。

**文档矛盾**

- `CHANGELOG.md:90`（2.0.2）只声称恢复“非 trusted 的群/私混合目标 cron”。
- `CHANGELOG.md:121`（2.0.0 安全）仍称“非 trusted cron 伪身份不能借此获得任何技能”。

两者与当前混合目标行为、以及与本次修复意图均未完全对齐。

**建议**

1. 明确产品契约：非 trusted cron 是否应在所有目标形态下保留 public low 工具面；建议是“是”，否则单群资讯任务仍不可用。
2. 若统一开放，以 `identity.startswith("cron:")` 作为唯一额外准入，不依赖目标组合；同时收窄 private 分支为 public，禁止写、medium/high、private、superuser/restricted。
3. 补参数化测试覆盖 single-group、single-private、same-group-multi、all-private-multi、mixed、two-groups，并删除/改写与目标组合不一致的旧断言。

### M2：`my_group_review` 文档声称群友可用，实际注册形态对普通群成员不可见

**位置**

- 注册：`plugins/qq_agent_adapter/stats_route.py:350-382`
- 权限：`agentcore/skills/access.py:114-141`
- 文档：`docs/features-community.md:85-87`、`docs/features-skills.md:61`
- 测试说明：`tests/test_group_stats_route.py:716-719`
- 历史能力声明：`review/FIX-group-guest-mode.md:72-73`

**证据（已复现）**

实际注册只声明 `permission="public"`，未声明 `read_only`、未声明 `group_member_allowed`：

```python
@registry.register(
    "my_group_review",
    "查看/生成自己的群发言周点评（LLM 锐评，渲染成卡片图）。"
    "用户说『点评我一下』『我这周表现如何』『锐评我』『我的群周报』时调用。"
    "仅群聊可用；默认上一个完整周；上周发言不足 10 条不评。",
    {"type": "object", "properties": {}},
    permission="public",
)
async def my_group_review_skill(window: str = "", user_id: str = "", group_id: str | None = None) -> str:
    return await _handle_review(store, llm, window, user_id, group_id)
```

普通白名单群成员路径只允许 public low 只读，或显式 `group_member_allowed=True` 的窄例外。用真实注册加载后：

- 普通成员 `20002` 在群 `999`：`schemas=[]`
- superuser `111`：可见 `my_group_review`

但文档明确写：

> 群友唤醒机器人说「点评我一下 / 我这周表现如何 / 锐评我」时，由 LLM 自行判断是否调用该 skill……

`docs/features-skills.md` 也把它列为 public。测试注释则明确称“生产对普通群成员 fail-closed 是正确的”，并通过把测试身份设为 superuser 绕开权限。

**影响**

这是“声称与实现不符”（M），不是安全漏洞。普通群友按文档使用该能力不会触发；管理员可用，因此影响局限于文档承诺的社区功能。该技能会生成卡片、写缓存并可能发消息，不能简单补 `group_member_allowed=True`；需先确认产品语义。

**建议**

二选一并同步文档/测试：

1. 若群友可用：将副作用边界（冷却、只评自己、缓存、发送）纳入显式例外设计，并增加普通群成员端到端测试；
2. 若仅管理员可用：把文档改为管理员能力，并从“群友唤醒”示例中移除，保留 fail-closed 回归测试。

## 2. 被证伪的发现

| 怀疑 | 结论与证据 |
|---|---|
| trusted cron 的 handler 内 `is_superuser()` 可能丢失 owner 身份 | 未发现。`registry.py:294-301` 在 handler 调用期间设置 `permission_identity(perm_user_id)`；`agentcore/workspace/utils.py` 的 ContextVar 承接 owner。数据身份、会话与预算仍为 cron 伪用户，设计一致。 |
| `get_schemas()` 可见但 `execute()` 可越权，或执行层另有一套权限 | 未发现。两者共用 `_is_allowed()`；未知与拒绝同文案；多目标拒绝只有 singular delivery 参数的 handler。 |
| `AGENT_GROUP_EXTRA_SKILLS` 或 grant 可突破群白名单/开放写技能 | 未发现。仅能加开 public low readonly，不能改变身份、群准入或写/执行边界。 |
| MCP 动态工具可能落入普通群成员 | 未发现。动态工具统一 superuser；read_only 只来自管理员显式名单，非只读调用需确认；cron 不可用。 |
| `xiaoheihe_post` 名字含 post，实际可能发送 | 未发现。实现为匿名只读抓取，集中 `mark_read_only` 合理。 |
| `summarize_url` 单独注册路径未标只读会造成生产权限不一致 | 未列为问题。单独注册路径确实未传 `read_only`，但生产只经 `register_builtin_skills` 注册，尾部 `mark_read_only` 会修正；当前无实际生产路径差异。 |
| `doc_read` 的配额消费与 `read_only=True` 冲突导致越权/并发超扣 | 未发现越权。群聊读取会消费配额，但 `agentcore/docs/quota.py` 有进程锁、原子 check-consume 与失败 refund；这是“只读”与“计量副作用”的契约描述问题，不是权限提升。 |
| `low_readonly` 未参与 engine 并行/熔断判定会造成重发 | 未发现。engine 只把 `is_read_only()` 当并行/熔断/强制搜索闸依据；`low_readonly` 只会更保守（串行、不熔断、搜索先执行），不会扩大并发或重试。 |

## 3. 测试与文档状况

### 实跑结果

| 检查 | 结果 |
|---|---|
| `.venv/bin/pytest -q` | `6210 passed, 124 skipped, 1 xfailed, 201 warnings in 142.51s` |
| `.venv/bin/ruff check .` | All checks passed |
| `.venv/bin/ruff format --check agentcore plugins tests bot.py scripts` | 426 files already formatted |
| `.venv/bin/pyright` | 0 errors, 0 warnings, 0 informations |

说明：全量 pytest 计数高于上一轮已归档报告的 6154，因为当前工作区包含未提交的 LLM 多协议功能及其 3 个未跟踪测试文件；不是本报告对应代码的回归失败。`ruff format --check .` 会因 14 个既有 `review/*.md` 的 fenced Python 代码块报格式化差异，超出 CI 精确范围，故以 CI 范围结果为准。

### 未验证面与门禁

- 生产实际 cron 目标组合未逐条枚举；本报告复现的是代码对六类目标组合的行为，不依赖生产库。
- 未做真机 QQ 端到端发送验证；`my_group_review` 的可见性结论来自真实注册形态与真实权限层的纯内存复现。
- M1/M2 的产品语义（非 trusted cron 是否全形态开放、群友点评是否保留）需要人工定夺，但代码行为本身已实证，不构成环境盲区。
- 按 §8.3：无 H；M 已本地复现，不降级为“无法验证”；未验证项仅涉及产品意图与真机投递，不阻断代码层结论归档。

## 4. 已验证为「无问题」的关键项

1. **可见/执行同判据**：`SkillRegistry.get_schemas()` 与 `execute()` 均走 `_is_allowed()`，未发现工具先可见后执行越权。
2. **权限身份与数据身份分离**：trusted cron 的权限身份为 owner，handler 数据身份仍为 cron 伪用户；`permission_identity` 只在 handler 调用期间生效。
3. **多目标投递收窄**：多目标只接受支持多 delivery 参数的 handler；写操作不确定结果不会重试。
4. **渲染工具显式例外**：`render_text_image`/`render_pivot_image` 为 public + `group_member_allowed=True`，普通成员仅能在真实白名单群或 cron 多目标哨兵中使用；不伪装成只读，仍串行执行。
5. **授权不可穿透**：grant/extra 只能加开 public low readonly，不能获得 superuser、绕过群白名单或开放写技能。
6. **MCP 与 TTS**：MCP 动态工具 superuser-only；TTS 在 unattended 路径被过滤；未见 cron 泄漏面。
7. **不确定结果熔断**：`IMAGE_UNCERTAIN`/`IMAGE_PARTIAL`/`FILE_UNCERTAIN`/`FILE_PARTIAL` 已在引擎熔断前缀中，图片不确定结果不会因非只读标记而重发。
8. **渲染并发与超时**：`render_with_gate()` 的总超时覆盖排队与执行，超时后等线程真正结束再释放槽位；此前评审的 M6/M8 修复仍成立。

## 5. 与在库报告的衔接复核

| 上轮/历史项 | 本轮状态 |
|---|---|
| `REVIEW-25cf3de..dae2db8.md` 中工具权限/渲染相关问题 | 本轮重点复核；长图 cron 哨兵修复已落入 `e01eefa`，但只覆盖 mixed/two-group，派生 M1 |
| `FIX-group-guest-mode.md` P1 的 `my_group_review` guest=True 历史声明 | 当前 registry 已无 guest 字段，实际注册为 public 非只读且无 group 例外；派生 M2 文档/能力漂移 |
| 上轮图片不确定重试、渲染并发闸门 | 本轮静态复核仍成立，未回退 |
| 上轮“未验证面” | 上一轮报告未新增需跨环境验证的权限项；本轮补做六类 cron 目标组合与真实插件注册形态复现 |

## 6. 修复优先级建议

1. **P1（M1）**：统一非 trusted cron 的 public low 工具面，或在文档中明确“仅群/私混合目标可用”。优先修代码，因为单群资讯任务是真实使用形态；必须同时收窄 private 分支并补六类目标参数化测试。
2. **P2（M2）**：确认 `my_group_review` 的产品定位。若保留管理员限定，修文档；若开放群友，补显式窄例外与副作用边界测试。
3. **P3（文档/测试）**：统一 `CHANGELOG.md` 中 2.0.0 与 2.0.2 的 cron 权限表述，避免同一安全边界出现互相矛盾的声称。
