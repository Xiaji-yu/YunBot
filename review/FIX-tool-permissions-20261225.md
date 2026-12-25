# 工具权限评审修复记录

**对应评审**：[REVIEW-tool-permissions.md](REVIEW-tool-permissions.md) M1/M2；[REVIEW-dae2db8..3be94e3.md](REVIEW-dae2db8..3be94e3.md) L1
**修复日期**：2026-12-25
**基准 commit**：`3be94e3afc43f4a2ab5b6e60b46dc057943bfa26`
**结论**：M1、M2、L1 均已处置；无需追加业务代码修改。M1/M2 已由现有提交 `b2726d3`、`5024857` 修复，本次逐条复核并补齐回归证据；L1 为文档 EOF 空行，本次直接修复。

## 1. M1 非 trusted cron 工具面按目标组合分裂

**原问题**：同一非 trusted cron 任务按私聊、白名单群、多目标哨兵等不同目标形态，看到的技能工具面不一致，存在权限组合遗漏。

**修复机制**：

- `agentcore/skills/access.py` 将非 trusted cron 的私聊目标、白名单群与多目标哨兵统一准入 public/low 只读工具面。
- `cron_public_allowed` / `explicit_group_tool` 对已准入 cron 群目标放行显式群工具，但非 superuser 仍强制 public、default public、read_only、required low。
- `5024857` 进一步修正 cron 伪身份的 `platforms_match`：cron 伪身份不再被真实平台 ID 规则误伤。

**验收（verified）**：

```bash
.venv/bin/pytest -q \
  tests/test_access_policy.py \
  tests/test_permission_integration.py \
  tests/test_scheduler_jobs.py \
  tests/test_group_stats_route.py \
  tests/test_platform_ids_and_feishu_acl.py
```

- 主工作区：`303 passed, 1 failed`；唯一失败为主 venv 缺少 `lark_oapi`，非权限回归。
- 完整锁定依赖隔离副本：`304 passed, 27 warnings in 12.43s`，退出码 0。

**状态**：已修复并回归通过。

## 2. M2 `my_group_review` 文档称群友可用但实际 fail-closed

**原问题**：文档声称白名单群普通成员可查看/执行个人点评，但注册与权限判定实际将普通群成员拒绝。

**修复机制**：

- `plugins/qq_agent_adapter/stats_route.py:350-386` 将 `my_group_review` 注册为 `permission="public"`、`group_member_allowed=True`、`platforms={"qq"}`。
- schema 不暴露 `user_id`，当前用户由 `SkillRegistry` 注入；冷却、群门槛、缓存与发送边界仍由 handler 执行。
- `agentcore/skills/registry.py` 对群普通成员强制 public/low 只读工具面，同时保留真实白名单群与 QQ 平台隔离。

**验收（verified）**：上述同一组测试覆盖普通成员可见/执行、非白名单群拒绝及飞书平台隔离；完整依赖隔离副本 `304 passed`。

**状态**：已修复并回归通过。

## 3. L1 `review/AC-tool-permissions.md` EOF 多余空行

**原问题**：`git diff --check dae2db8..3be94e3` 报 `review/AC-tool-permissions.md:39: new blank line at EOF.`。

**修复方式**：删除文件末尾多余空行，保持单个换行结尾；未修改正文内容。

**验收（verified）**：

```bash
git diff --check
# 退出码 0，无输出
```

**状态**：已修复。

## 4. 未验证面

- 真实 OneBot 协议端与真实飞书通道未做手工端到端验证。
- 生产 cron 任务未执行；权限结论来自单元/集成测试与真实注册判定复现。
- 本轮未连接、查询或修改生产数据库。

## 5. 交付说明

- 业务代码未新增修改；M1/M2 复用已有修复提交。
- 本记录与两份评审报告均已登记进 `review/REVIEW-WORKFLOW.md`。
- `review/REVIEW-tool-permissions.md` 已按要求加入 Git 跟踪；未 commit/push。
