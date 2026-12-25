# YunBot 增量代码评审报告

**评审范围**：`fe52b46..workdir`（未提交改动；上一份 REVIEW 终点为 `3be94e3`，`fe52b46` 为已评审的工具权限 PR #173 合并提交）
**评审日期**：2026-12-26
**评审方式**：5 条互不重叠审查线（群统计配置与采集 / 飞书入站与 ACL / 飞书出站与图片渲染 / SkillRegistry 平台分发 / 文档测试与发布门禁）＋主代理逐条复核、实跑测试、纯内存复现。遵守 `review/REVIEW-WORKFLOW.md`；按用户要求未启用子代理或 Workflow。
**工作区状态**：**非干净**。分支 `feat/feishu-group-chat`，HEAD=`fe52b46`；14 个 tracked 文件修改（`+263/-80`），另有 6 个新文件（共享渲染闸门、飞书群统计、飞书图片渲染、AC、两份测试）。评审阶段未修改业务代码；未 commit/push，未连接生产数据库。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **无 H**；**1 项 M**（跨平台群统计文档与实现失配）；3 项 L |
| 发布建议 | **需修改**：先修复 M1 并复跑门禁；L1/L2 建议同批修复，L3 可显式保留 |
| 计数 | **H0 / M1 / L3** |
| 测试 | 完整依赖隔离环境：`6280 passed, 124 skipped, 1 xfailed, 272 warnings in 143.12s` |
| 静态门禁 | `ruff check .` 通过；CI 范围 `ruff format --check agentcore plugins tests bot.py scripts`（451 files）通过；`pyright agentcore` 0 errors / 0 warnings |
| 归档门禁 | `check_review_docs.py --write-stats/--check-stats` 通过；BACKLOG 已同步为 174 文件 / 6405 收集 |
| 声称核对 | 飞书群统计、/发言榜、/词云、个人点评、文字卡与透视图均有实现与测试；通用群统计文档与 `.env.example` 未同步，构成 M1 |
| 真机证据 | 此前已在真实飞书测试群验证长连接、文字卡与透视表端到端发送；本轮未再次部署生产实例 |
| 上轮衔接 | `REVIEW-dae2db8..3be94e3.md` 的 L1 与 `REVIEW-tool-permissions.md` 的 M1/M2 均已修复并有 FIX 记录 |

### 审查线

1. **群统计配置与采集**：`agentcore/groupstats/{config,collector,review}.py`、`plugins/qq_agent_adapter/stats_route.py`。
2. **飞书入站与 ACL**：`plugins/feishu_agent_adapter/{inbound,handler}.py`、`docs/feishu.md`。
3. **飞书出站与图片渲染**：`plugins/feishu_agent_adapter/{outbound,image_render,group_stats}.py`、`agentcore/render/gate.py`、QQ 图片投递兼容层。
4. **SkillRegistry 平台分发**：`agentcore/skills/registry.py` 及各同名技能注册点。
5. **文档、测试与发布门禁**：`.env.example`、`docs/features-community.md`、`docs/feishu.md`、`tests/test_feishu_*.py`、BACKLOG 与 CI 口径。

## 1. 已实证的问题

### H 级

无。

### M1【已复现】跨平台群统计文档与实现失配

**位置**：`docs/features-community.md:13,38-44,53-59`；`.env.example:871-879,893,897-907`；实现见 `agentcore/groupstats/config.py:206-230`。

**代码**：

```python
# agentcore/groupstats/config.py:206-208
def allowed_groups() -> frozenset[str]:
    """统计采集范围：QQ ``ALLOWED_GROUPS`` 与飞书 ``FEISHU_ALLOWED_GROUPS`` 并集。
    ``AGENT_GROUP_STATS_ALLOWED_GROUPS`` 可收窄到该并集的子集；越界条目告警后
    忽略。
```

```text
# docs/features-community.md:38-44
# 采集群白名单（逗号分隔）：留空 = 继承 ALLOWED_GROUPS；
# 只能收窄到 ALLOWED_GROUPS 的子集，越界群号告警后忽略。
AGENT_GROUP_STATS_ALLOWED_GROUPS=
AGENT_GROUP_STATS_WORDS=80        # 词云词数上限（仅 QQ 链路...）

# .env.example:871-879
#  隐私口径：只统计 ALLOWED_GROUPS 白名单群（可用
#  AGENT_GROUP_STATS_ALLOWED_GROUPS 进一步收窄）...
# 统计采集群白名单（逗号分隔群号）：留空 = 继承 ALLOWED_GROUPS。
# 只能收窄、不能越界——不在 ALLOWED_GROUPS 的群会被忽略并告警。
```

**证据**：实跑 `allowed_groups()` 的定向测试 `test_allowed_groups_unions_feishu_and_can_narrow` 证明默认范围为 `ALLOWED_GROUPS ∪ FEISHU_ALLOWED_GROUPS`，且收窄后可包含 `feishu-group:oc_ok`；`test_blocked_users_accepts_feishu_ids` 证明统计黑名单接受 `feishu:<open_id>`。飞书 `/词云` 实现读取 `groupstats.words()`，并非“仅 QQ 链路”。

**影响**：运维按通用文档配置会误判飞书统计白名单、收窄边界与词云参数，也可能遗漏飞书统计黑名单；属于文档/实现声称不符，按规范记 M。飞书专属文档 `docs/feishu.md` 已正确，不构成功能故障。

**建议**：同步 `docs/features-community.md` 与 `.env.example`：默认取 QQ/飞书白名单并集；统计收窄不能跨出该并集；`BLOCKED_USERS` 支持 QQ 与 `feishu:` 身份；`WORDS` 为跨平台参数；明确 `WEEKLY_GROUPS` 仍仅 QQ 周报推送。

### L1【已复现】`merge_platforms` 静默保留首次注册元数据

**位置**：`agentcore/skills/registry.py:132-143`。

**代码**：

```python
existing = self.skills.get(name)
if (
    merge_platforms
    and existing is not None
    and existing.platforms is not None
    and normalized_platforms is not None
):
    existing.platforms = existing.platforms | normalized_platforms
    for platform in normalized_platforms:
        existing.platform_handlers[platform] = handler
    return handler
```

**证据**：纯内存复现依次以 `description="first", permission="public", platforms={"qq"}` 与 `description="second", permission="superuser", platforms={"feishu"}` 注册同名技能，最终技能保留 `description="first"`、`permission="public"`，却同时暴露 `qq`/`feishu` 两个平台。

**影响**：当前 QQ/飞书六处调用点的描述、schema 与权限元数据一致，未发现实际越权；但未来平台扩展若误写不同权限/schema，合并会静默采用首次值，形成契约漂移。

**建议**：合并前校验 `description`、`params_schema`、`permission`、`read_only`、`low_readonly`、`group_member_allowed`、`min_level`、`sessions` 一致；不一致时抛 `ValueError`， fail-closed。

### L2【已复现】飞书词云图片失败时文本降级未过滤停用词

**位置**：`plugins/feishu_agent_adapter/group_stats.py:83-96,126-138`。

**代码**：

```python
words = [
    (word, counts[word])
    for word in gs_tokenize.filter_words(
        counts, groupstats.extra_stopwords(), limit=limit
    )
]
# ...
fallback = (
    _cloud_text(
        [
            (word, count)
            for word, count in sorted(
                dict(await store.word_freq(group_id, start, end, 180)).items(),
                key=lambda item: (-item[1], item[0]),
            )[: groupstats.words()]
        ]
    )
    if png is None
    else ""
)
```

**证据**：`_cloud_png` 生成图片前调用 `filter_words`；图片渲染失败后的文本 fallback 重新读取原始 `word_freq` 并直接取前 N，未再过停用词/词性过滤。

**影响**：图片通道异常时文本降级可能显示虚词，与采集/读取既定口径不一致；不涉及隐私泄漏，属轻微产品瑕疵。

**建议**：让 `_cloud_png` 同时返回过滤后的词列表，文本 fallback 复用同一结果；或提取共享的“查询+过滤”函数。

### L3【推演】数据不足也会消耗命令/点评冷却

**位置**：`plugins/feishu_agent_adapter/group_stats.py:32-44,118-121`；个人点评路径同理。

**代码**：

```python
if _cooling_down(group_id):
    return f"榜图每 {groupstats.cooldown()}s 最多刷新一次。"
# 之后才查询数据并判断人数/条数门槛
```

**证据**：冷却标记在查询数据与判断“人数太少/条数太少”之前写入；QQ 侧现有实现采用相同顺序。

**影响**：新群数据不足时，用户即使立刻补充发言，也要等冷却才能再次生成；行为与 QQ 一致，未构成功能故障。

**建议**：可有意保留为防刷策略并在文档说明；若希望改善体验，仅在成功取到可展示数据后写冷却。本轮建议**有意保留**，避免平台行为分叉。

## 2. 被证伪的发现

- **飞书群命令必须 @ 机器人**不成立：`inbound.py` 对 `/发言榜`、`/词云` 提供免 @ 触发，测试覆盖无 @ 命令。
- **非白名单/黑名单用户会进入群统计**不成立：`collector.record` 先校验 `group_id in _allowed`，再按 `blocked_users` 过滤；配置测试覆盖跨平台白名单与飞书黑名单。
- **群上下文在 ACL 前写入是新增隐私缺陷**不成立：`docs/feishu.md` 明确记录“所有非自身群消息（含未@、未授权、黑名单）先写入”，且裸唤醒内容进入模型时使用不可信围栏；这是已文档化设计。
- **飞书图片 skill 缺少 cron 多目标参数会导致误投**不成立：当前 `agentcore/scheduler/push.py` 只解析 QQ `group:/private:` 目标，尚不支持飞书定时目标；该缺口不构成本轮飞书群聊缺陷。
- **共享渲染闸门会造成并发槽位泄漏**不成立：`agentcore/render/gate.py` 在 future 完成回调中释放信号量，超时也等待后台线程结束后释放；QQ 旧 import 路径通过重导出保持兼容。
- **同名技能合并会覆盖 QQ handler**不成立：`platform_handlers` 按平台分发，`execute` 选择当前平台 handler；测试验证 QQ handler 保留且飞书 schema/执行走飞书 handler。
- **图片发送失败会重复投递**不成立：`outbound.send_image` 单次调用，三态分类；`uncertain` 明确不重发并有定向测试。
- **真实飞书图片通道不可用**不成立：此前真实测试群已完成文字卡与透视表的 LLM 调用→图片通道→发送端到端验证；生产实例测试后已恢复。

## 3. 测试与文档状况

### 3.1 实跑数据（verified）

权威环境：完整依赖隔离环境 `/tmp/opencode/yunbot-review-git/.venv/bin/python`，通过 `PYTHONPATH=.` 指向主仓库工作区；未设置 `TEST_DATABASE_URL`，未连接生产库。

```bash
env -u TEST_DATABASE_URL PYTHONPATH=. \
  /tmp/opencode/yunbot-review-git/.venv/bin/python -m pytest -q
# 6280 passed, 124 skipped, 1 xfailed, 272 warnings in 143.12s

.venv/bin/ruff check .
# All checks passed!

.venv/bin/ruff format --check agentcore plugins tests bot.py scripts
# 451 files already formatted

/tmp/opencode/yunbot-review-git/.venv/bin/pyright agentcore
# 0 errors, 0 warnings, 0 informations

env -u TEST_DATABASE_URL PYTHONPATH=. \
  /tmp/opencode/yunbot-review-git/.venv/bin/python \
  scripts/check_review_docs.py --write-stats
# 索引/README/CHANGELOG [ok]；BACKLOG 重写为 174 文件 / 6405 收集

env -u TEST_DATABASE_URL PYTHONPATH=. \
  /tmp/opencode/yunbot-review-git/.venv/bin/python \
  scripts/check_review_docs.py --check-stats
# 全部 [ok]
```

### 3.2 文档与声称

- `docs/feishu.md` 对群统计、命令、个人点评、图片 skill、权限与真机清单的说明与实现一致。
- `docs/features-community.md` 与 `.env.example` 仍按 QQ-only 描述统计白名单/黑名单/词云参数，**与实现不一致，见 M1**。
- `BACKLOG.md` 测试计数已由脚本重生成，与当前默认套件一致。
- `pyproject.toml` 仍为 `2.0.7`；本报告不构成 2.1.0 发布内容，版本/CHANGELOG/README 徽章需在 release 分支更新。

### 3.3 未验证面与 Quality Gate

| 未验证面 | 原因 | 门禁结论 |
|---|---|---|
| 本轮再次真机部署飞书测试群 | 生产实例已恢复，避免重复停服与临时凭据 | 此前文字卡/透视表端到端已验证；群命令本轮仅自动化替身覆盖，记未验证但不阻断 |
| 真实飞书群命令 /发言榜、/词云、my_group_review | 需要真实群成员在测试群发送命令 | 未验证；数据、渲染、投递均有单测，风险为 L/观测项 |
| PG 门控用例与真实存储迁移 | 本会话禁止连接生产库，未创建独立 PG 测试库 | 未验证；本轮未改存储双实现，按降级记录 |
| 真实 QQ OneBot 多目标图片回执 | 仅有标准 API 静态核对与替身测试 | 未验证；本轮仅重构共享闸门，QQ 行为有既有回归 |

本轮无 H；M1 为可在本地修复的文档失配，不涉及环境盲区。修复并复跑门禁前不建议合并/发布。

## 4. 已验证为“无问题”的关键项

- **平台隔离**：QQ 数字、飞书 `feishu:`/`feishu-group:` 身份与群白名单匹配正确；跨平台调用被拒绝。
- **统计 fail-closed**：未启用、非白名单群、黑名单用户均不采集；合并转发不采集。
- **权限边界**：`my_group_review` 为 public + `group_member_allowed`，schema 无 `user_id`，只能评当前会话用户；非白名单群与普通私聊不可见。
- **图片资源上限**：文字 12000 字、标题 100 字、渲染 10s、PNG 5MiB、共享并发 2；超时覆盖排队。
- **投递三态**：sent/uncertain/failed 分类清晰；uncertain 不重发，失败才降级文本。
- **QQ 兼容**：`image_delivery.py` 重导出共享闸门，旧 import 路径与多目标投递逻辑保留。
- **注册表分发**：同名技能按平台选择 handler，QQ/飞书注册顺序不影响结果。
- **文档真机清单**：`docs/feishu.md` 列出长连接、权限、事件与图片通道验收步骤，与实测路径一致。

## 5. 与在库报告的衔接复核

| 在库结论 | 本轮状态 |
|---|---|
| `REVIEW-dae2db8..3be94e3.md` L1：AC 文档 EOF 空行 | 已修复，`git diff --check` 通过 |
| `REVIEW-tool-permissions.md` M1：非 trusted cron 工具面分裂 | 已由 `b2726d3` + `5024857` 修复，定向权限测试通过 |
| `REVIEW-tool-permissions.md` M2：`my_group_review` 群友不可用 | 已修复；本轮飞书同名技能合并未破坏 QQ 行为 |
| `FIX-tool-permissions-20261225.md` | 与当前实现一致，无新增回归 |

## 6. 修复优先级建议

1. **P0 / 发布前必改**：M1 同步 `docs/features-community.md` 与 `.env.example`，消除跨平台统计配置误判。
2. **P1 / 建议同批**：L1 为 `merge_platforms` 增加元数据一致性校验并补回归；L2 让词云文本 fallback 复用过滤后的词。
3. **P2 / 有意保留**：L3 冷却先于数据门槛，与 QQ 现有策略一致；如需改善，另开产品决策，避免平台分叉。
4. 修复后跑全量 `pytest`、`ruff check`、`ruff format --check`、`pyright agentcore`、`check_review_docs.py --check-stats`，并产出 `review/FIX-*.md` 记录逐条处置。
