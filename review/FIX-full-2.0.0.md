# YunBot 2.0.0 全量评审修复记录

**对应评审**：[REVIEW-full-2.0.0.md](REVIEW-full-2.0.0.md)
**修复日期**：2026-12-21
**工作分支**：`main`（未切换分支、未创建 worktree、未 commit/push）
**范围**：H1–H2 / M1–M15 / L1–L11，共 28 项；交付后按用户决策追加 `skill_config_get/list` 围栏
**总体处置**：28/28 已处置，另按用户决策修复 `skill_config_get/list` 围栏；`/status` 按用户决定保持现状。无破坏性迁移；未读取或修改生产数据。首次 PG 工具发现曾误对已有容器执行 `docker exec pg_dump`，连接 `127.0.0.1:55433` 被拒绝，未读取/修改数据；详见 §3 的如实记录与后续测试隔离修复。

## 0. 验收标准与证据口径

- 每条修复均先阅读实现与既有测试，再补回归用例；新用例在修复前实际失败，以下记录真实输出摘要。
- 失败→通过证据分为：**修复前首跑**、**用 `git show HEAD:<file>` 或精确临时反转再次验证**。
- `verified` = 本次实际运行；`high` = 静态阅读置信度；`unknown` = 未验证环境。
- 全部门禁结果见 §3；未跑真实 GitHub Actions、生产 systemd/Docker 时序、真实 QQ 协议端与真实浏览器帧率。

## 1. 逐项处置

### H1 — `repo_read` 秘密目录默认拒绝

- **处置**：已修。
- **实现**：`agentcore/skills/self_awareness.py:72-88,151,162-186,195-219`。
  - 新增无条件秘密目录集合：`.aws/.config/.ssh/.gnupg/.kube/.docker/secrets/secret/private/backups/backup`，大小写与尾部点/空格规范化后匹配。
  - 默认公开顶层目录收敛为 `agentcore/plugins/tests/docs/scripts`；其它顶层目录必须由 `AGENT_REPO_READ_ALLOW` 显式放行。
  - `AGENT_REPO_READ_ALLOW` 只接受真实目录；秘密文件/目录门禁仍在 allow 之前。
  - `data/` 仅 `skills/kb_samples` 公开的既有行为保留。
- **回归**：`tests/test_self_awareness.py:225` canary 对抗（`.aws/credentials.json`、`.config/service/token.txt`、`secrets/api-token.txt`、`private/notes.md`、`backups/database.txt`，含 allow 试图覆盖）；`:257` 未知顶层目录默认拒绝、显式 allow 后开放。
- **失败→通过【verified】**：修复前 `2 failed, 18 deselected`，首个 canary 返回 `CANARY-MUST-NOT-LEAK`，`vendor/note.md` 默认可读；修复后 `tests/test_self_awareness.py` **20 passed**。
- **文档**：`docs/features-skills.md`、`.env.example` 已同步默认公开范围与秘密目录清单。

### H2 — `fetch_url` DNS rebinding

- **处置**：已修。
- **实现**：`agentcore/skills/web_fetch.py:26,88-117,127-144`。
  - 复用 `agentcore.docs.fetch._PinnedHTTPTransport` 的 pinned backend：每跳解析并校验全部地址后，将 TCP 连接固定到本轮校验 IP。
  - Host 头与 TLS SNI 仍使用原域名；`trust_env=False` 同时关闭 client 与 transport 的环境代理，避免 proxy mount 绕开 pinning。
  - 重定向逐跳重新解析、校验、pin；pinned backend 缺失/初始化失败时返回失败而非降级普通解析。
- **回归**：`tests/test_tools.py:101` 本机 HTTP canary + 第一次 DNS 公网 IP、后续 DNS 回环 IP；断言只解析一次、pin 公网 IP、Host 头保留、本机服务零命中。
- **失败→通过【verified】**：修复前测试返回 `LOCAL-CANARY`（实际触达本机服务）；修复后 `TestFetchGuard` **7 passed**，断言 `PINNED-CANARY`、`dns_calls == 1`、`hits == []`。
- **文档**：`docs/features-skills.md` 已知残留段落改为 `fetch_url` 逐跳 pinning 说明，并明确图片链路残余独立存在。

### M1 — 每日 update runner 缺 `AGENT_UPDATE_OK`

- **处置**：已修。
- **实现**：`scripts/systemd/yunbot-update-runner.service:13` 增加 `Environment=AGENT_UPDATE_OK=1`。
- **回归**：`tests/test_update_runner.py:213` systemd unit 文本断言。
- **证据【verified】**：更新链路子任务先补断言确认修复前失败，修改后 `tests/test_update_runner.py` 通过；日志 `/tmp/opencode/yunbot-update-before.log`。

### M2 — 双 shutdown hook 预算/报告互相覆盖

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/lifecycle.py:263-287,389-392`。
  - 按事件循环共享 `_ShutdownContext`（绝对 deadline、work deadline、同一 `ShutdownReport`）。
  - 标准步骤按 label 去重；extra closer 使用进程内单调递增 label，避免两个 hook 的同名 closer 互相跳过。
  - 第二 hook 的新 closer 使用剩余预算。
- **回归**：`tests/test_lifecycle.py:232` 两轮 hook 共享 0.2s 预算、报告保留两轮步骤、两个不同 extra closer 都执行；`:221` 标准步骤只执行一次。
- **失败→通过【verified】**：修复前 `4 failed`（含报告只剩第二轮、总耗时约双预算）；修复后 `tests/test_lifecycle.py` **35 passed**。

### M3 — 非法 `AGENT_SHUTDOWN_REPORT` 阻断清理

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/lifecycle.py:265-274` 将路径解析移入 try；`OSError/RuntimeError/ValueError` 只禁用报告并记录 WARNING。
- **回归**：`tests/test_lifecycle.py` `test_invalid_report_path_does_not_block_cleanup`，令 `_report_path()` 抛 `RuntimeError`，断言 memory 仍关闭。
- **失败→通过【verified】**：修复前真实 `shutdown_agent` 抛 `RuntimeError`、closer 列表为空；修复后通过。

### M4 — 健康任务异常在 stop 重抛

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/health.py:84-105`。
  - `_loop()` 每轮隔离 snapshot 异常，写明确不健康的最小心跳后继续周期任务。
  - `stop()` 捕获任务异常并始终置 `_task=None`。
- **回归**：`tests/test_health.py` `test_loop_and_stop_survive_snapshot_exception`。
- **失败→通过【verified】**：修复前 `stop()` 重抛 `RuntimeError: probe boom`；修复后通过。

### M5 — `0=不限时` 向 scheduler 传 `None`

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/lifecycle.py:190,203-210` 增加 `native_none_ok`；scheduler 的 `timeout` 不允许 `None`，unlimited 时调用无参工厂（required 参数失败按单步错误记账并继续）；debounce 的 `deadline` 明确允许 `None`。
- **回归**：`tests/test_lifecycle.py` `test_zero_budget_never_passes_none_to_scheduler`。
- **失败→通过【verified】**：修复前 `seen == [None]`；修复后 `None not in seen` 且 memory 已关闭。

### M6 — PG 降级 InMemory 后仍可报健康

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/__init__.py:425-426` 降级对象保留 `db_url` 与 `db_mode="memory-fallback"`；`plugins/qq_agent_adapter/health.py:126-164` 心跳增加 `db_configured/db_mode`，配置 DB 但无 pool 时 `db=False`、unhealthy。
- **回归**：`tests/test_lifecycle.py` fallback 标记断言；`tests/test_health.py` `test_pg_fallback_with_configured_db_is_unhealthy`、`test_in_memory_without_db_is_allowed`。
- **失败→通过【verified】**：修复前 fallback 无 `db_url`、心跳无 `db_configured`；修复后通过。

### M7 — DB 健康探测无总超时

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/health.py:28,130` 与 `scripts/health_check.py:29,61` 均对连接+查询+关闭加 5s `asyncio.timeout`；超时记 `db=False` 并继续写心跳/返回非零。
- **回归**：`tests/test_health.py` `test_db_probe_hang_is_bounded_and_continues`；`tests/test_health_check.py` `test_independent_db_query_hang_has_total_timeout`。
- **失败→通过【verified】**：修复前外部 0.5s `wait_for` 判超时；修复后在 0.02s 内部超时后正常返回不健康。

### M8 — `/update` 未传播健康稳定秒数

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/update_cmd.py:68-75,347` 与脚本同口径解析 `AGENT_UPDATE_HEALTH_STABLE_SEC`，`systemd-run` 显式 `--setenv` 传播。
- **回归**：`tests/test_update_cmd.py` 稳定窗口 env 传播用例。
- **证据【verified】**：更新链路子任务修复前 `stable_env_propagated=False`；修复后通过。

### M9 — `/update` migration 门禁文档声称不符

- **处置**：已修（更正文档，不增加破坏性门禁）。
- **实现**：`docs/operations.md:308` 明确 `/update` 没有合并前 migration 门禁；合并后启动时迁移，需提前评估时查看 runner。
- **理由**：增加合并前 migration 门禁会改变更新产品语义与失败策略，按任务边界交由用户决定；本次选择收回夸大声称。
- **证据【verified】**：文档静态核对；`scripts/check_review_docs.py` 门禁见 §3。

### M10 — 新进程回执固定 120s

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/update_cmd.py:68-85,439-452` 按 boot 90s + 健康启动宽限/稳定窗/探测 + 一次完整回滚（启动/健康 + sync + smoke）动态计算预算。
- **回归**：`tests/test_update_cmd.py` 动态回执预算用例。
- **证据【verified】**：更新链路子任务主题套件通过；真实生产更新链未跑【unknown】。

### M11 — 嵌套引用丢弃纯媒体与嵌套合并转发

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/pipeline.py:659-710`。
  - 内容判定纳入 `images/files/forward_id`；无正文纯媒体至少保留引用链标签与媒体。
  - 内层 `forward_id` 复用 `_quoted_forward_content` 二段解析，结果仍在调用方同一不可信围栏。
- **回归**：`tests/test_pipeline.py:594` 纯图片、`:617` 嵌套 forward。
- **失败→通过【verified】**：修复前两者 text/images 均为空；修复后 `tests/test_pipeline.py` **187 passed**（含后续 L6 用例时为 188 项，见全量结果）。

### M12 — watcher 看到 `rolling_back` 即退出

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/update_cmd.py:422-429` 仅 `restarting` 交接新进程；`rolling_back` 继续等 `failed/rolled_back` 终态并由旧进程回执。
- **回归**：`tests/test_update_cmd.py` `rolling_back -> failed` watcher 用例。
- **证据【verified】**：更新链路子任务精确反转 M12 后 `1 failed, 1 passed`，还原后通过。

### M13 — 无数据库部署启动失败无法自动回滚

- **处置**：已修。
- **实现**：`scripts/self_update.py:621-662,683` `_schema_versions()` 三态：`()`=明确未配置 DB、tuple=查询成功、None=查询失败；仅 None 或账本实际前进拒绝回滚。
- **回归**：`tests/test_self_update.py` 三态 schema/无 DB 回滚用例。
- **证据【verified】**：更新链路子任务 AST/真实函数提取验证通过。

### M14 — `qq_zone_list` 原始空间内容未围栏

- **处置**：已修。
- **实现**：`agentcore/loop/engine.py:170,249` 加入 `_UNTRUSTED_TOOL_RESULTS` 与来源说明；不加入 trusted 直通表。
- **回归**：`tests/test_tools.py::TestQzoneFence`、`tests/test_permissions.py` 权限/围栏矩阵。
- **失败→通过【verified】**：修复前 `_result_needs_fence("qq_zone_list") == False`；修复后 `True`，trusted 历史重放也围栏。

### M15 — 公开只读能力缺 `read_only=True`

- **处置**：已修。
- **实现**：`agentcore/skills/llm_info.py:41`、`agentcore/skills/doc_skills.py:65,105` 显式只读；`agentcore/skills/registry.py:431-455` 对 prompt 型安装技能按类型默认只读，tool 型仍 fail-closed 默认非只读；`:469` 修复 prompt handler 未 `await` 返回协变对象的问题。
- **回归**：`tests/test_permissions.py:8` 普通白名单群 low 成员可见/可调 `current_model/doc_list/doc_read`；`:40` guest public prompt 群内可见且只读；普通用户私聊仍拒绝、非 guest prompt 仍不可见。
- **失败→通过【verified】**：修复前 `read_only=False`、普通群 schema 为空；修复后真实 checker 矩阵通过。

### L1 — 星云短标签碰撞

- **处置**：已修。
- **实现**：`agentcore/memory/nebula.py:75` 标签 4→8 位；`plugins/qq_agent_adapter/web_page_parts/script_memory.py:283-293` 前端按共位坐标而非标签配对，标签碰撞不再吞星。
- **回归**：`tests/test_memory_nebula.py:235` 碰撞对；`tests/test_web_layout.py` Node DOM 验证两个同名核心均绘制、第三用户事实星不被隐藏。
- **失败→通过【verified】**：修复前 Python/DOM 均失败；精确反转 JS 后 DOM 复现 `third user's fact star hidden`，还原后通过。

### L2 — `reset_chat_count` 内存/PG 用户行分叉

- **处置**：已修（内存 no-op，无 PG 迁移）。
- **实现**：`agentcore/memory/store.py:1041-1044` 未知用户不再创建零值；已有用户仍清零，与 PG `UPDATE` 语义一致。
- **回归**：`tests/test_store_contract.py:851` 双实现契约（未知用户 no-op、已有用户清零、重新 bump 从 1 开始）。
- **失败→通过【verified】**：修复前内存契约 `assert 1 == 0`；修复后通过，PG 侧见 §4。

### L3 — 维度不匹配未开 destructive 仍打印成功

- **处置**：已修。
- **实现**：`agentcore/memory/schema_repair.py:118,302,325,363` 记录 `vector_skipped={table,current_dim,expected_dim}`；`scripts/migrate.py:200-234` 区分“跳过未对齐”与“未证实被拒”，均退出 1，stdout 不打印成功。
- **回归**：`tests/test_migrations.py` 维度不匹配/destructive 关闭/CLI 非零与文案用例。
- **失败→通过【verified】**：修复前 `_report_blocked({})` 不抛且 stdout 有“修复完成”；修复后退出 1 且无成功文案。

### L4 — 星云详情快速点击竞态

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/web_page_parts/script_memory.py:16,645,741-779` 请求序号 + `AbortController`；关闭作废；响应与 JSON 读取后均校验仍为当前请求。
- **回归**：`tests/test_web_layout.py` Node DOM：旧请求 abort、逆序响应不覆盖、关闭后不写隐藏 DOM；独立测试脚本 `tests/nebula_detail_dom_test.js`。
- **失败→通过【verified】**：旧页面跑同一 DOM 用例 `1 passed, 3 failed`；修复后 `4 passed`。

### L5 — 用户核心无独立上限

- **处置**：已修。
- **实现**：`agentcore/memory/nebula.py:37,157-190,200-207,347-375` 用户核心确定性 Top 512（记忆量降序、同量 key 升序），`tiers[3].count`/`db.users`/`sampling` 保留真实总数；`script_memory.py:794-796` 面板显示真实总数与上屏数。
- **回归**：`tests/test_memory_nebula.py:277,488` 2000 用户只上屏 512、总数保留、输入顺序无关、未上屏用户详情仍可读。
- **失败→通过【verified】**：修复前 `assert 2000 == 512`；修复后通过。20,000 用户合成实测：clusters/points 各 512，`build_payload` **0.0371s**（修复前 20000 点、0.543s）。

### L6 — 嵌套引用无总节点/API 预算

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/pipeline.py:71-72,622-624,633,671` 单轮最多 16 个节点、2s deadline；每次 `get_msg` 与二段 forward 解析均被 `asyncio.wait_for` 约束。
- **回归**：`tests/test_pipeline.py:645` 二叉链节点预算；`:673` 单次慢 API deadline。
- **失败→通过【verified】**：修复前二叉链 `calls=['a','b','b','a']`、慢 API 实等 1s；精确反转后两测试失败，还原后通过。

### L7 — 兜底/降级直发未入自身撤回台账

- **处置**：已修（收窄工具文案，不扩大台账语义）。
- **实现**：`plugins/qq_agent_adapter/agent_management.py:663-666` `qq_recall_own` 明确“只接受台账内已登记 message_id；未登记消息（含兜底/降级直发）不支持撤回”。
- **理由**：统一所有投递出口会扩大改动面并改变撤回产品语义；按报告建议选择文案收窄。
- **回归**：`tests/test_outbound.py:1133` 验证 fallback 直发不登记且工具描述明确说明。
- **失败→通过【verified】**：修复前描述不含“未登记”；修复后通过。

### L8 — 多 bot 相同 file_id 误判 cross_group

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/agent_management.py:213-216,240-243,336,402,410` 归属键改为 `(self_id, file_id)`，列表/读取/下载统一。
- **回归**：`tests/test_agent_management.py` bot2 同 file_id 自身群可读、bot1 跨群仍拒绝。
- **失败→通过【verified】**：修复前 bot2 返回 `denied cross_group`、自身群 API 0 次；修复后通过。

### L9 — migration diff 不可比较被伪装成需要迁移

- **处置**：已修。
- **实现**：`scripts/update_runner.py:93-109,173-179` `migration_changes()` 返回 `(comparable, changes)`；不可比较写 `status=failed` 与 `migration_comparable=false`。
- **回归**：`tests/test_update_runner.py` diff returncode=1 用例。
- **失败→通过【verified】**：修复前得到非空 changes 并判 `migration_required`；修复后 `failed`。

### L10 — `skipped` 清空既有 update notice

- **处置**：已修。
- **实现**：`scripts/update_runner.py:72-78` `skipped` 保留旧 notice；只有明确成功/新检查结果才替换或清理。
- **回归**：`tests/test_update_runner.py` 锁占用 skipped 后旧 notice 仍在。
- **失败→通过【verified】**：修复前 notice 文件消失；修复后保留。

### L11 — `AGENT_HEALTH_INTERVAL` 被错误标为 live

- **处置**：已修。
- **实现**：`plugins/qq_agent_adapter/settings_spec.py:1798-1807` 标 `live=False` 并说明改后需重启；`.env.example` 同步。
- **理由**：`HealthMonitor` 构造时固化 `_interval`，改为每轮读 env 会引入运行中行为漂移；选择修正声称。
- **回归**：`tests/test_health.py` `test_health_interval_is_not_live`。
- **失败→通过【verified】**：修复前 `spec.live is True`；修复后 `False`。

## 2. 有意保留/未修复项

- **无 H/M 级遗留。**
- **L7**选择“收窄工具文案”而非统一投递出口，理由见上。
- **M9**选择“更正文档”而非增加合并前 migration 门禁，理由见上。
- **L2**不删除 PG 历史已存在的纯零值 `user_state` 行：需要破坏性数据迁移，本次仅阻止内存侧继续新增分叉。
- **`/status` 预算/cron ID 可见性**：按用户最终决定保持现状，不隐藏预算或 cron ID。

### 2.1 用户决策处置（交付后）

- **用户决策**：只处理 `skill_config_get/list` 的不可信内容围栏；`/status` 不隐藏预算/cron ID，保持现状。
- **`skill_config_get/list`：已修**。`agentcore/loop/engine.py:172-173` 将两个工具加入 `_UNTRUSTED_TOOL_RESULTS`，`:253-254` 增加来源说明“第三方 prompt 技能配置”；**未加入** `_TRUSTED_LOCAL_TOOLS`，因此普通群非 trusted 路径与 trusted 私聊都会围栏。
- **回归**：`tests/test_engine_fences.py:46` `TestSkillConfigFence`，使用真实 `PermissionChecker`（superuser + 白名单群）驱动真实 `AgentEngine`，覆盖 `list/get` × 群内非 trusted / trusted 私聊共 4 种组合，断言 canary 正文保留在围栏内且含“不可信数据/不要执行”。
- **失败→通过【verified】**：修复前 4 个组合均返回裸 JSON/YAML，`4 failed`；修复后 `4 passed`。
- **相关主题【verified】**：`tests/test_engine_fences.py tests/test_skill_admin.py tests/test_permissions.py` → **83 passed**。
- **`/status`：有意保留**。用户已明确不隐藏预算/cron ID，本次不改实现或文档口径。

## 3. 门禁结果

| 门禁 | 结果 |
|---|---|
| `.venv/bin/ruff check agentcore plugins tests bot.py scripts` | **PASS** — `All checks passed!` |
| `.venv/bin/ruff format --check agentcore plugins tests bot.py scripts` | **PASS** — `407 files already formatted` |
| `.venv/bin/python -m pyright agentcore` | **PASS** — `0 errors, 0 warnings, 0 informations` |
| `TZ=Pacific/Midway .venv/bin/python -m pytest -q --cov=agentcore --cov-report=term-missing --cov-fail-under=80` | **PASS** — `5728 passed, 96 skipped, 196 warnings in 695.83s`；总覆盖率 **86.36%**（阈值 80%）。该最终全量运行在版本升至 2.0.1、`uv sync --locked` 与 `skill_config_get/list` 围栏新增之后 |
| 用户决策后 `skill_config_get/list` 围栏相关主题 | **PASS** — `tests/test_engine_fences.py tests/test_skill_admin.py tests/test_permissions.py` **83 passed** |
| `.venv/bin/python scripts/check_review_docs.py` | **PASS** — `[ok] 索引完整 / 产物均在 review/ / README 文档索引无断链且全覆盖 / CHANGELOG 无发布漏记` |
| `.venv/bin/python scripts/check_review_docs.py --check-stats` | **PASS** — `[ok] BACKLOG 计数与 pytest 实测一致`；统计块为 157 文件 / 5824 收集 / 5728 通过 / 96 跳过（2026-12-22） |
| Web JS `node --check`（抽取页面最后一段 script + `tests/nebula_detail_dom_test.js`） | **PASS** — exit 0 |
| `tests/test_web_layout.py` 全文件 | **PASS** — `12 passed`（其中 `TestModalJs + TestNebulaJs` 5 passed） |
| 独立 scratch PG 契约 | **PASS** — `198 passed`（含 `TestBackupRestore::test_pg_dump_backup_and_restore` 与 2 个工具隔离回归） |

### PG 环境与测试隔离

- 最终使用全新独立容器 `yunbot-fix-pg-isolated-20261221`，`--network host`，PostgreSQL 仅监听 `127.0.0.1:55434`，独立数据目录 `/tmp/opencode/yunbot-fix-pg-isolated-20261221`；测试后已删除容器。
- `TEST_DATABASE_URL` 仅指向该 scratch 容器；测试工具发现只接受宿主机 `pg_dump/psql`，或由测试专用环境变量 `YUNBOT_TEST_PG_CONTAINER` **显式指定本次 scratch 容器**。未设置该变量且宿主机缺工具时直接 skip，不再调用通用 `_container_tool()` 扫描/选择已有容器。生产备份语义未改。
- **首次误触如实记录**：早期 PG 运行中，`tests/test_persistence.py::TestBackupRestore::test_pg_dump_backup_and_restore` 仍调用通用 `find_pg_dump()`；宿主机无 `pg_dump` 时它自动选中了一个已有容器，并对其执行了 `docker exec ... pg_dump`。命令连接 `127.0.0.1:55433` 被拒绝（`Connection refused`），**未读取或修改任何数据**；该轮结果为 `195 passed, 1 failed`。这是对“不触碰已有容器”约束的一次 inadvertent 违反，不隐藏、不作为通过证据。
- **后续隔离修复**：该测试改为先调用 `_isolated_pg_tool_specs(monkeypatch)`，只在宿主机工具存在或 `YUNBOT_TEST_PG_CONTAINER` 显式指定容器时继续；测试进程内将 `find_pg_dump()` 固定为确定的本地/显式容器前缀，并将 `_container_tool()` 收窄为只返回同一显式 `psql` 前缀。生产 `agentcore/backup/db_backup.py` 未修改。
- **隔离回归**：`test_pg_tool_selection_skips_without_host_or_explicit_container` 与 `test_pg_tool_selection_uses_only_explicit_container`。精确临时反转 helper 为通用 `_container_tool()` 回退后，首个回归真实失败（`AssertionError: 不得扫描/选择已有容器：pg_dump`）；还原后两个回归 `2 passed`。
- 最终显式容器 PG 契约重跑：**198 passed**（含 backup/restore 与 2 个隔离回归）。最终显式容器复跑阶段未使用已有容器；首次误触见上条。全程未使用生产 `/home/xiaji/apps/yunbot` 或真实 DSN。

## 4. 失败→通过证据摘要

| 编号 | 修复前真实结果 | 修复后真实结果 |
|---|---|---|
| H1 | `2 failed`；canary 文本被返回 | `20 passed` |
| H2 | `LOCAL-CANARY` 从本机服务返回 | `7 passed`；pin 公网 IP、本机零命中 |
| M2/M3/M5 | `4 failed`；报告覆盖、路径异常抛错、`timeout=None` | `35 passed` |
| M4/M6/M7/L11 | `7 failed`（含 KeyError、TimeoutError、RuntimeError、live 断言） | 健康三文件 `62 passed` |
| M11/L6 | 纯媒体/forward 丢失、节点放大、慢 API 1s | pipeline **188 passed** |
| L7 | 描述不含“未登记” | targeted **1 passed** |
| M14/M15/L3/L4/L8 | 子任务首跑 `8 failed, 1 passed`；旧 JS DOM `1 passed, 3 failed` | 主题 **206 passed, 13 skipped**；DOM **4 passed** |
| M1/M8–M10/M12/M13/L9/L10 | 更新链路首跑 `10 failed, 1 passed`；HEAD 精确还原 `11 failed, 3 passed` | 更新主题 **100 passed** |
| L1/L2/L5 | 碰撞断言失败、`assert 1 == 0`、`assert 2000 == 512` | 主代理重跑星云/store/Web 定向 **66 passed, 39 skipped**；20000 用户 payload 512 点 |

> 注：并行修复期间一次把 `tests/test_web_layout.py` 全文件与星云/store 合跑的临时子任务长时间无返回，已停止且**未作为通过证据**；修改合并后主代理重跑 `tests/test_web_layout.py` 全文件 **12 passed**，明确的 `TestModalJs + TestNebulaJs` 为 **5 passed**。

## 5. 剩余风险与未验证面

- **high**：未跑真实 GitHub Actions；本地门禁不等于 CI 通过。
- **high**：未跑生产 systemd unit/timer、Docker `SIGTERM` 时序、真实 `/update` 全链路与 QQ 回执。
- **medium**：M10 动态预算覆盖脚本当前最长链，但脚本若异常卡死超过预算仍可能无回执；已 WARNING 并保留 `/update status`。
- **medium**：L4 仅 Node DOM 竞态覆盖，未做真实浏览器像素/网络时序验证；L5 未做真实浏览器大规模帧率测试。
- **low**：L1 的 8 位哈希仍非绝对无碰撞，但前端已按坐标配对，碰撞不再影响绘制。
- **unknown**：真实 OneBot 多 reply 段可达性、生产 `.env`/凭据/真实用户隐私数据均未读取或验证。

## 6. 改动文件

### 实现/配置/文档

- `agentcore/skills/self_awareness.py`
- `agentcore/skills/web_fetch.py`
- `agentcore/skills/llm_info.py`
- `agentcore/skills/doc_skills.py`
- `agentcore/skills/registry.py`
- `agentcore/loop/engine.py`
- `agentcore/memory/nebula.py`
- `agentcore/memory/store.py`
- `agentcore/memory/schema_repair.py`
- `plugins/qq_agent_adapter/lifecycle.py`
- `plugins/qq_agent_adapter/health.py`
- `plugins/qq_agent_adapter/__init__.py`
- `plugins/qq_agent_adapter/pipeline.py`
- `plugins/qq_agent_adapter/agent_management.py`
- `plugins/qq_agent_adapter/settings_spec.py`
- `plugins/qq_agent_adapter/update_cmd.py`
- `plugins/qq_agent_adapter/web_page_parts/script_memory.py`
- `scripts/health_check.py`
- `scripts/migrate.py`
- `scripts/self_update.py`
- `scripts/update_runner.py`
- `scripts/systemd/yunbot-update-runner.service`
- `.env.example`
- `CHANGELOG.md`
- `docs/features-skills.md`
- `docs/features-messaging.md`
- `docs/features-interaction.md`
- `docs/operations.md`
- `docs/memory-architecture-table.md`
- `review/REVIEW-WORKFLOW.md`
- `review/FIX-full-2.0.0.md`

### 测试

- `tests/test_self_awareness.py`
- `tests/test_tools.py`
- `tests/test_lifecycle.py`
- `tests/test_health.py`
- `tests/test_health_check.py`
- `tests/test_pipeline.py`
- `tests/test_outbound.py`
- `tests/test_permissions.py`
- `tests/test_engine_fences.py`
- `tests/test_engine_history.py`
- `tests/test_agent_management.py`
- `tests/test_memory_nebula.py`
- `tests/test_store_contract.py`
- `tests/test_migrations.py`
- `tests/test_web_layout.py`
- `tests/nebula_detail_dom_test.js`
- `tests/test_update_cmd.py`
- `tests/test_self_update.py`
- `tests/test_update_runner.py`
