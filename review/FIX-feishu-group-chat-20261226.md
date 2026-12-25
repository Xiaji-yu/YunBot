# 飞书群聊评审修复记录

**对应评审**：[REVIEW-fe52b46..workdir.md](REVIEW-fe52b46..workdir.md)（H0 / M1 / L3）
**修复日期**：2026-12-26
**基准 commit**：`fe52b46598a8788074a0413b13be9a9e81fbfc79`
**结论**：M1、L1、L2 已修复；L3 经复核后有意保留，与 QQ 平台行为保持一致。

## 1. M1 跨平台群统计文档与实现失配

**原问题**：实现默认统计 `ALLOWED_GROUPS ∪ FEISHU_ALLOWED_GROUPS`，统计黑名单支持 `feishu:<open_id>`，词云参数为 QQ/飞书共用；通用文档与 `.env.example` 仍按 QQ-only 描述。

**修复方式**：

- `docs/features-community.md` 与 `.env.example` 明确默认取 QQ/飞书白名单并集，`AGENT_GROUP_STATS_ALLOWED_GROUPS` 只能收窄到该并集。
- 飞书群标识明确为 `feishu-group:<chat_id>`；统计黑名单明确支持 QQ 号与 `feishu:<open_id>`。
- `AGENT_GROUP_STATS_WORDS` 明确为 QQ/飞书共用；`AGENT_GROUP_STATS_WEEKLY_GROUPS` 明确仍只控制 QQ 自动周报推送。

**验收（verified）**：定向测试 `tests/test_feishu_group_stats.py` 覆盖并集、收窄、越界忽略与飞书黑名单；`git diff --check` 通过。

**状态**：已修复。

## 2. L1 跨平台同名技能合并静默采用首次元数据

**原问题**：`merge_platforms=True` 时，同名技能第二次注册的描述、schema、权限若不同，会被静默忽略，继续采用第一次的权限声明。

**修复方式**：

- `agentcore/skills/registry.py` 在合并前比较 `description`、`params_schema`、`permission`、`read_only`、`low_readonly`、`group_member_allowed`、`min_level` 与有效 `sessions`。
- 任一元数据不一致即抛 `ValueError`，保持 fail-closed；比较失败时原技能的平台集合不被修改。
- 新增 `tests/test_registry.py::test_platform_merge_rejects_metadata_drift`，证明漂移被拒绝且原平台集合不变。
- `tests/test_feishu_image_render.py` 的 QQ handler 替身改用与飞书注册一致的描述/schema/权限，继续验证同名技能按平台分发。

**验收（verified）**：`tests/test_registry.py tests/test_feishu_group_stats.py tests/test_feishu_image_render.py` → `66 passed, 1 warning in 6.12s`。

**状态**：已修复并回归通过。

## 3. L2 飞书词云文本降级未过滤停用词

**原问题**：图片渲染失败后的文本 fallback 重新读取原始词频并直接取前 N，会显示“的”等虚词。

**修复方式**：

- `plugins/feishu_agent_adapter/group_stats.py::_cloud_png` 返回 `(png, why, filtered_words)`，文本 fallback 复用同一份已过滤词列表。
- 新增 `tests/test_feishu_group_stats.py::test_cloud_text_fallback_reuses_filtered_words`：图片渲染失败时保留“服务器”，排除高频虚词“的”。

**验收（verified）**：同上述 66 条定向测试通过。

**状态**：已修复并回归通过。

## 4. L3 数据不足也消耗命令/点评冷却（有意保留）

**复核结论**：冷却标记在数据门槛前写入，数据不足也会消耗冷却；但 QQ 既有实现采用相同顺序，飞书与 QQ 的行为一致。为避免平台分叉，本轮有意保留。

**后续建议**：如要改善新群体验，应作为 QQ/飞书共同的产品决策另开改动，不在本轮混入。

## 5. 最终门禁

权威环境为完整锁定依赖隔离副本 `/tmp/opencode/yunbot-review-git/.venv/bin/python`，通过 `PYTHONPATH=.` 指向主仓库工作区；未设置 `TEST_DATABASE_URL`，未连接生产库。

```bash
env -u TEST_DATABASE_URL PYTHONPATH=. \
  /tmp/opencode/yunbot-review-git/.venv/bin/python -m pytest -q

.venv/bin/ruff check .
.venv/bin/ruff format --check agentcore plugins tests bot.py scripts
/tmp/opencode/yunbot-review-git/.venv/bin/pyright agentcore
env -u TEST_DATABASE_URL PYTHONPATH=. \
  /tmp/opencode/yunbot-review-git/.venv/bin/python scripts/check_review_docs.py --check-stats
git diff --check
```

- 修复前全量：`6280 passed, 124 skipped, 1 xfailed, 272 warnings in 143.12s`。
- 修复后定向：`66 passed, 1 warning in 6.12s`。
- 修复后最终全量：`6282 passed, 124 skipped, 1 xfailed, 272 warnings in 148.17s`，退出码 0。
- 修复后 `ruff check .` 通过；`ruff format --check agentcore plugins tests bot.py scripts` → 451 files already formatted；`pyright agentcore` → 0 errors / 0 warnings；`git diff --check` 通过。
- `scripts/check_review_docs.py --check-stats` 全部 `[ok]`；BACKLOG 已同步为 174 文件 / 6407 收集 / 6282 通过。

## 6. 未验证面

- 本轮未再次部署生产实例；此前真实飞书测试群已验证长连接、文字卡与透视表端到端发送。
- 真实飞书群成员发送 `/发言榜`、`/词云` 与个人点评仍需真机成员消息验证。
- PG 门控用例未在本次会话执行；本轮未改存储双实现。
- 未连接、查询或修改生产数据库。
