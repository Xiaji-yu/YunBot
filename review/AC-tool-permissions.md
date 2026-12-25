# AC：修复工具权限 M1/M2

来源：工具权限专题评审的 M1/M2（非 trusted cron 目标组合工具面分裂、`my_group_review` 对普通群成员不可达）。

## M1 非 trusted cron 工具面

- 非 trusted `agent_turn` 在单群、单私聊、同群多目标、纯私聊多目标、群私混合、多群六类目标组合下，都能看到 public low 只读工具（如 `search_web`）。
- 白名单群目标仍可使用显式 `group_member_allowed=True` 的 public low 工具（如 `render_text_image`）；非白名单群仍不可用。
- 写/执行、medium/high、`permission=private/superuser/restricted`、`sessions=private` 的普通群面技能仍不可见、不可执行。
- trusted cron 仍由 owner 的权限身份决定能力，不因本次放宽而扩大。

## M2 `my_group_review`

- 白名单群内的普通数字成员能看到并可以调用 `my_group_review`。
- 非白名单群、普通用户私聊仍不可见/不可调用。
- schema 仍无 `user_id` 参数；只能评价当前会话用户自己。
- 冷却、发言门槛、周缓存、卡片发送与 uncertain 不重发等 handler 边界不变。

## 验收命令

```bash
.venv/bin/pytest -q tests/test_access_policy.py tests/test_permission_integration.py tests/test_scheduler_jobs.py tests/test_group_stats_route.py
.venv/bin/ruff check agentcore/skills/access.py plugins/qq_agent_adapter/stats_route.py tests/test_access_policy.py tests/test_permission_integration.py tests/test_scheduler_jobs.py tests/test_group_stats_route.py
.venv/bin/ruff format --check agentcore/skills/access.py plugins/qq_agent_adapter/stats_route.py tests/test_access_policy.py tests/test_permission_integration.py tests/test_scheduler_jobs.py tests/test_group_stats_route.py
.venv/bin/pyright
```

新增回归用例必须先在未修复代码上失败，再在修复后通过。

## 实测结果（verified）

- 修复前新增回归节点：`9 failed, 2 passed`，确认测试能捕获原缺陷。
- 修复后定向四个测试文件：`292 passed`。
- 引擎拒绝边界调整后：`tests/test_engine.py::TestEngineSkillAccessDenied` → `6 passed`。
- 完整套件：`6164 passed, 124 skipped, 1 xfailed, 201 warnings in 148.12s`。
- 修改文件 `ruff check` / `ruff format --check` 通过。
- `pyright --pythonpath /home/xiaji/code/yunbot/.venv/bin/python`：`0 errors, 0 warnings, 0 informations`；独立 worktree 无 `.venv` 时会有 venv 提示，但类型检查结果有效。
- 测试未连接生产库。

