# YunBot 未提交工作区评审报告

**评审范围**：`410762e..workdir`（当前未提交改动）
**评审日期**：2026-12-19
**评审方式**：3 条只读审查线（记忆删除/查看、embedding 维度迁移安全、测试与文档）＋主代理逐条实证（纯内存替身、`httpx.MockTransport`、CLI 输出捕获、静态控制流复核）
**工作区状态**：评审开始时分支 `feat/memory-delete`、HEAD `410762e`，工作树 dirty：17 个 tracked 文件修改（806 insertions / 61 deletions）＋未跟踪 `review/REVIEW-c24a808..410762e.md`。评审期间未修改业务代码/配置/测试；只新增本报告并更新 `review/REVIEW-WORKFLOW.md` 索引，未 commit/push。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **H1：畸形远程 embedding 响应可被标记为 `probe`，从而绕过本 diff 新增的“维度未证实禁止破坏性迁移”闸门** |
| 发布建议 | **需修改后发布/合入**；按项目评审规范，存在 H 级问题时 Quality Gate 阻断 |
| embedding 安全 | 状态机方向正确，但 probe 响应缺少类型/维度/有限数校验；H1 是本轮最重要的回归缺口 |
| 迁移语义 | “被拒时库保持原样/未执行任何 DDL”声称不成立；实际仍会去重会话/事实、建唯一索引和 HNSW |
| CLI 可观测性 | 被拒时 stdout 先打印成功；且未开 `--allow-destructive` 时退出码仍为 0，与文档“退出码 1”不符 |
| 记忆列表 | offset 分页在机器人持续写入新事实时会漂移，旧事实可能永久从用户视角漏掉 |
| 审计 | 4 位无密钥哈希可离线枚举且碰撞，与“不可逆短标识”声称不符；且审计仅保存在进程内最近 50 条 |
| clear 确认 | 校验与消费跨 `await`，同一确认码可并发执行两次；存量缺陷被本 diff 的审计/一次性文案放大 |
| 其他脚本 | KB 导入/Wiki 同步等脚本探测成功后仍未传 `dim_verified`，授权破坏性迁移会被默认值拒绝 |
| 测试 | `5416 collected`；定向 147 passed / 49 skipped；ruff check/format、pyright、`git diff --check`、文档结构检查通过；默认全量在 67% 处超时，见 §3 |
| 与上轮报告 | 上轮 `REVIEW-c24a808..410762e.md` 的 M1–M11 未被本 diff 触及，全部保持待修 |

计数：**H1 / M6 / L4**。

## 1. 已实证的问题

### H1（embedding/数据安全，已复现）畸形远程 embedding 响应可被当作已验证维度，放行破坏性迁移

**位置**：`agentcore/embedding/client.py:178-180`、`:485-487`

```python
# _remote_embed 响应解析
items = data.get("data") or []
ordered = sorted(items, key=lambda it: it.get("index", 0))
return [list(it["embedding"]) for it in ordered]

# probe_dim
if vecs:
    self.dim = len(vecs[0])
    self.dim_source = DIM_SOURCE_PROBE
```

**证据【已复现】**：使用真实 `EmbeddingClient` ＋ `httpx.MockTransport` 构造畸形响应：

| 服务端响应 | 实际结果 |
|---|---|
| `{"data":[{"index":0,"embedding":"abcdefgh"}]}` | `dim=8, dim_source=probe, dim_is_verified=True` |
| `{"data":[{"index":0,"embedding":{}}]}` | `dim=0, dim_source=probe, dim_is_verified=True` |
| `{"data":[{"index":0,"embedding":[]}]}` | `dim=0, dim_source=probe, dim_is_verified=True` |
| `{"data":[]}` | `dim=4, dim_source=fallback, dim_is_verified=False`（正确回落） |

【已复现】此前已用替身连接验证：一旦 `dim_verified=True`，`_ensure_vector_dim(..., dim=8, allow_destructive=True)` 的控制流会执行：

```text
SET LOCAL lock_timeout='30s'
TRUNCATE TABLE facts
ALTER TABLE facts ALTER COLUMN embedding TYPE vector(8)
```

真实 PG 清库**未执行**；已复现的是解析与授权控制流。

**影响【推演】**：当库中已有 `vector(4)`、运维又显式启用 `allow_destructive` 时，一个返回字符串/对象/空向量的错误 provider 响应会把 8（或 0）标成“已探测验证”，从而让按错误维度清空 facts/kb_chunks 的路径被放行。该问题正好绕过本 diff 试图新增的安全闸门。

**建议**：在设置 `DIM_SOURCE_PROBE` 前校验响应契约：`data` 恰好 1 条；`embedding` 是 list/tuple；维度大于 0；所有元素是有限数值（`math.isfinite`）。任何不满足都按 fallback 处理。补充字符串、字典、空列表、多条响应、`NaN/Infinity` 的对抗测试。当前 `tests/test_embedding.py` 的新用例直接 monkeypatch `_remote_embed`，绕过了解析层，因此没有捕获该问题。

### M1（迁移语义/文档，已复现）被拒时“库保持原样/未执行任何 DDL”的声称不成立

**位置**：`docs/features-memory-and-kb.md:44`、`.env.example:227-230`、`scripts/migrate.py:204-208`、`agentcore/memory/store.py:1523-1528`

**证据【已复现】**：`agentcore/memory/schema_repair.py:299-312` 在 vector 检查前先执行：

```text
_dedupe_sessions
_ensure_session_unique_index
_dedupe_facts
_ensure_facts_unique_index
```

vector 被拒后，`:327-338` 仍会尝试 HNSW。使用替身连接调用 `repair_schema(dim_verified=False, allow_destructive=True)`，实际调用序列为：

```text
dedupe_sessions → session_index → dedupe_facts → facts_index
→ vector:facts:blocked → vector:kb_chunks:blocked
```

返回 `vector_blocked=['facts', 'kb_chunks']`。其中 `_dedupe_facts` 会执行 `DELETE FROM facts a USING facts b ... a.id > b.id`；`_dedupe_sessions` 会 UPDATE messages/facts/session 并 DELETE 重复 session。

**影响**：运维按文档以为“拒绝迁移时库完全没动”，实际重复事实/会话可能已被删改，唯一索引和 HNSW 也可能已建立。文档把“不做 vector TRUNCATE/ALTER”扩大成了“完全不动库”。

**建议**：所有文案统一收窄为：“不执行 facts/kb_chunks 的 vector TRUNCATE/ALTER；会话合并、事实去重、唯一索引和 HNSW 修复仍会执行。”测试 `test_repair_reports_blocked_vector_tables_without_touching_data` 的名称也应改为“不执行 vector DDL”，并补充 dedupe/索引已执行的断言。

### M2（CLI 契约/可观测性，已复现）被拒时 stdout 先打印成功，且默认退出码仍为 0

**位置**：`scripts/migrate.py:171-180`、`:195-214`、`docs/operations.md:655-660`

**证据【已复现】**：

1. `_up/_repair` 先向 stdout 打印 `✅ 已应用/无待应用迁移`、`✅ 修复完成` 和摘要，随后才调用 `_report_blocked`。stdout 中不包含 `vector_blocked`。
2. `_report_blocked({"vector_blocked": ["facts"]}, allow_destructive=False)` 只向 stderr 写错误后正常返回，退出码为 **0**；只有 `allow_destructive=True` 时才 `SystemExit(1)`。
3. 文档则声称 CLI 在这种情况下以退出码 **1** 结束。

**影响**：只看 stdout 的巡检会把被拒迁移记成成功；只检查退出码的 wrapper 在未开 `--allow-destructive` 时也会把失败记成成功。两个信号相互矛盾。

**建议**：先判断 `blocked`，再决定是否打印成功；只要存在 `vector_blocked` 就统一非零退出，或明确把文档限定为“`--allow-destructive` 时”。补充同时捕获 stdout/stderr/退出码的 CLI 回归测试。

### M3（记忆分页/并发，已复现）offset 分页在并发写入下会漏项并重复

**位置**：`agentcore/memory/store.py:925-929`、`:1892-1901`、`plugins/qq_agent_adapter/memory_route.py:153-157`

**证据【已复现】**：使用 `InMemoryMemoryStore`：

```text
初始 25 条事实，第一页 offset=0 → IDs [25..6]
翻页前再写入 21 条事实（IDs 26..46）
第二页 offset=20 → IDs [26..7]
```

旧事实 `1..5` 永久从用户视角漏掉，同时 `25..7` 重复出现。原因是机器人会自动抽取新事实，裸 offset 在并发插入下发生漂移。

**影响**：被漏的旧事实仍然存在，但用户可能无法通过 `/memory` 列表定位其 id，削弱“从第 21 条起可查看并删除”的核心目的。现有契约测试只覆盖静态数据。

**建议**：改为游标分页（`WHERE id < last_id ORDER BY id DESC`），或第一页固定 `max_id` 快照、后续页带 `id <= snapshot_max_id`。Pg 与 InMemory 需保持相同语义，并补“翻页前插入”的并发回归。

### M4（审计/隐私，已复现）审计“用户短哈希”可枚举反推且碰撞，与“不可逆”声称不符

**位置**：`plugins/qq_agent_adapter/memory_route.py:115-127`、`agentcore/memory/nebula.py:67-70`、`docs/features-memory-and-kb.md:121-124`

`_short_hash` 是 `blake2b(digest_size=8).hexdigest()[:width]`，默认 `width=4`，即 16 bit、无服务端密钥。

**证据【已复现】**：

```text
123456789 → 7e73
在 100000..109999 范围内，100075 与 100372 都映射到 c7d5
```

**影响**：审计事件虽然没有明文 QQ 号，但等同于可离线枚举的假名；碰撞会让不同用户在审计中混为同一个“用户”。文档“不可逆短标识”的声称不成立。

**建议**：审计使用带服务端密钥的 HMAC 并至少 128 bit，或使用随机持久内部标签；不要复用 Web 展示用的 4 位标签。若保留 4 位，应取消“不可逆”声称并明确碰撞风险。

### M5（clear 并发，已复现）确认码校验与消费跨 `await`，同一确认码可并发执行两次

**位置**：`plugins/qq_agent_adapter/memory_route.py:229-237`

**证据【已复现】**：初始化 NoneBot 后，用两个协程同时以同一有效确认码调用 `_clear_facts`；`SlowStore.clear_facts` 阻塞后释放：

```text
clear_facts calls: 2
pending after: None
```

两次都通过校验并执行删除。该竞态在 HEAD 已存在，但本 diff 新增了每次清空的审计，并把“确认码一次性”写得更显眼；并发确认还会产生重复审计。

**影响**：受控交错下，第一次清空后新写入的事实可能被第二次清掉；运维看到的“一次性确认”实际不成立。

**建议**：按 `user_id` 增加 `asyncio.Lock`，把“校验 + TTL 检查 + 删除 + 消费确认码”置于同一临界区；存储异常时释放锁并保留确认码。多进程部署还需明确 pending 状态是否允许跨 worker 重放。

### M6（脚本兼容性，已复现/推演）KB 导入与 Wiki 同步探测成功后仍未传 `dim_verified`

**位置**：`agentcore/memory/store.py:1485`、`scripts/sync_wiki_subset.py:305-314`、`scripts/ingest_kb_samples.py:368-377`、`scripts/seed_dev_data.py:258-262`

`PgMemoryStore.__init__` 新增了 `dim_verified: bool = False`，但上述脚本调用 `probe_dim()` 后只取 `dim`，没有传播 `dim_source`/`dim_is_verified()`。

**证据【已复现/推演】**：默认 `PgMemoryStore.init()` 向 `repair_schema` 传入 `dim_verified=False`；脚本源码中探测成功后仍构造 `PgMemoryStore(db_url, dim=dim)`。因此即使远程探测成功且运维设置 `AGENT_MIGRATE_VECTOR=1`，这些工具也会拒绝已授权的维度迁移，随后因维度不一致写入失败。

**影响**：运行时限与 CLI 已更新，但 KB 导入、Wiki 同步等支持路径存在行为回退；安全方向正确，但工具链契约不完整。

**建议**：在这些调用方传入 `dim_verified=dim_is_verified(embedding.dim_source)`，或提供统一的“已探测 embedding → store”工厂；补脚本级回归测试。

### L1（低，已复现）第 1000 页仍提示下一页，但 `/memory 1001` 会被拒绝

**位置**：`plugins/qq_agent_adapter/memory_route.py:149-150`、`:180-181`

用替身 store 在第 1000 页返回 21 条时，输出包含 `下一页：/memory 1001`，但该命令会被 `_MAX_PAGE` 上限校验拒绝。建议仅在 `page < _MAX_PAGE` 时输出下一页提示。

### L2（低）`_report_blocked` 给出不可操作的建议

**位置**：`scripts/migrate.py:210`

文案建议“确需按当前维度迁移时，请显式传入已证实的维度并自行备份”，但 CLI 只有 `--url/--allow-destructive/--yes`，没有 `--dim`；`_resolve_dim()` 只探测或回落配置。应改为“修复 endpoint 后重跑”，或真正提供显式维度参数。

### L3（低）测试覆盖仍有明显缺口

- `tests/test_memory_route.py:407-418` 的群聊分页作用域测试只断言“群A”在、 “私聊”不在；若第二页错误地返回第一页，断言仍成立，未锁定第二页实际事实集合。
- 新测试未覆盖启动探测超时 → `dim_verified=False`、`_init_memory` 向 store 传值、`_report_blocked` 退出码、`_audit` 自身抛异常时删除仍须成功等上层接线/失败路径。

建议补具体集合断言与接线测试；现有 `FakePg` 只接收 `**kw`，未断言实际传入值。

### L4（低）删除审计仅保存在进程内最近 50 条，文档未说明

**位置**：`docs/features-memory-and-kb.md:121-124`、`agentcore/diagnostics.py:18-20`

`diagnostics` 使用 `deque(maxlen=50)`。文档称“每次 forget/clear 都写一条结构化审计”，但未说明重启即丢、超过 50 条即淘汰。建议明确标注为 best-effort 进程内诊断；若需审计合规，应持久化追加日志。

## 2. 被证伪/未采纳的发现

- **“Web 面存在记忆删除入口”**：证伪。Web 路由中未发现 `delete_fact`/`clear_facts` 调用，与“记忆删除目前仅 QQ、Web 只读”一致。
- **“Pg offset 占位符计算错误”**：证伪。`offset_index = 3 + len(params)` 与 session scope 从 `$3` 开始的 SQL 一致。
- **“`dim_is_verified` 会接受 fallback”**：证伪。只接受精确的 `probe/config`，拒绝 None、空串、`unverified`、`fallback` 及大小写变体。
- **“vector_blocked 时已经执行 TRUNCATE/ALTER”**：证伪。被拒路径不会执行 vector TRUNCATE/ALTER；但其他 dedupe/索引/HNSW 会执行，见 M1。
- **“跨用户/跨会话删除可越权”**：未发现。存储层作用域硬约束未被本轮改动放宽。
- **“本轮报告未登记索引”**：分线提出时确实存在；归档前已追加 `REVIEW-410762e..workdir.md` 索引行，`check_review_docs.py` 复跑通过。
- **“BACKLOG 的 5416/5323/93 与当前树不可能一致”**：证伪。当前树收集数为 5416，skipif 标记为 93，`5416 - 93 = 5323`；但未独立全量实跑通过数。

## 3. 测试与文档状况

### 3.1 已通过

| 检查 | 结果 |
|---|---|
| `.venv/bin/ruff check agentcore plugins tests bot.py scripts` | All checks passed! |
| `.venv/bin/ruff format --check agentcore plugins tests bot.py scripts` | 386 files already formatted |
| `git diff --check` | exit 0，无输出 |
| `.venv/bin/python -m pyright agentcore` | 0 errors, 0 warnings, 0 informations（pyright 1.1.414） |
| `pytest --collect-only -q` | 5416 collected |
| 定向：`tests/test_embedding.py tests/test_memory_route.py tests/test_migrations.py tests/test_store_contract.py` | 147 passed, 49 skipped in 7.12s |
| `.venv/bin/python scripts/check_review_docs.py` | 索引、产物位置、README 链接、CHANGELOG 检查通过 |
| `uv sync --locked --extra dev` | 成功，仅影响 `.venv` |

### 3.2 PG 定向测试

命令组：`tests/test_migrations.py tests/test_store_contract.py tests/test_pg_store.py tests/test_persistence.py`。

最终一次有效运行：**183 passed, 1 failed in 16.73s**。唯一失败为 `TestBackupRestore::test_pg_dump_backup_and_restore`：本地 `pg_dump` 连接宿主发布端口 `127.0.0.1:32770` 被拒。

根因【已复现】：`agentcore/backup/db_backup.py:154-158` 的 `find_pg_dump()` 优先使用宿主机 `pg_dump`，只有宿主机没有时才回退到 `PG_CONTAINER`。因此即使设置 `PG_CONTAINER`，也无法修复测试里的网络连通性问题。该失败属本机工具探测/网络环境问题，不是本次 diff 回归。临时 pgvector 容器已由 trap 清理。

### 3.3 默认全量测试

默认全量＋覆盖率运行在 600s 工具超时处终止：进度到约 **67%**， exit code **143 (SIGTERM)**，终止前未出现失败标记。由于套件未跑完，**不能记为通过**，也不能据此更新 `BACKLOG.md` 的通过数。

### 3.4 文档与声称

- 本轮新增的迁移安全说明方向正确，但“完全不动库”和“未执行任何 DDL”过度承诺（M1）。
- CLI 失败退出码与文档不一致（M2）。
- “不可逆短标识”声称不成立（M4）。
- “确认码一次性”在并发下不成立（M5）。
- 删除审计未说明仅进程内保留 50 条（L4）。
- `BACKLOG.md` DOCS-STATS 声称 `152 files / 5416 collected / 5323 passed / 93 skipped`（2026-12-17）。收集数与 skip 标记已核对自洽：`5416 - 93 = 5323`；但本次全量超时，未独立验证 5323 实际通过。

### 3.5 未验证面

- H1 的真实 PG 破坏性清库**未执行**；已复现解析、授权及 DDL 控制流，未在真实库上做破坏性验证。
- 默认全量 pytest 在 67% 处超时，未完成。
- 未做真实 NoneBot 多进程 clear 并发压测；M5 为受控协程交错复现。
- 未做真实 systemd/Docker 部署、浏览器端到端或生产 py-spy 采样。
- PG backup/restore 用例因本机 `pg_dump` 网络探测失败未通过。

### 3.6 Quality Gate

按 `review/REVIEW-WORKFLOW.md` §8.3，**存在 H1，Quality Gate 阻断**。M1–M6 均已本地复现或给出可复现的静态控制流证据，不属“无法本地复现的 M”。

## 4. 已验证无问题

- `dim_is_verified` 只接受精确 `probe/config`，失败关闭方向正确。
- 运行时 `plugins/qq_agent_adapter/__init__.py:1013-1042` 与 CLI `scripts/migrate.py:158-192` 都传递 `dim_verified`；超时/异常分支显式 False。
- `list_facts_detailed(offset=...)` 双实现参数契约正确：Pg `offset_index=3+len(params)`；InMemory `start=max(0,int(offset or 0))` 后切片；作用域不因 offset 改变。
- `memory_route.parse_memory_cmd` 对裸数字、别名、多余参数处理正确；页码上限 1000、offset 最多 19980；越界只回提示。
- 审计事件字段仅 `user_label`、`fact_id/removed/hit/scope`；不写正文、QQ 号或 session_id。diagnostics 是 50 条进程内环，不是持久审计，但项目 Web 写入也沿用“审计”称谓。
- `/memory clear` 只删 facts，不删 messages/summary/persona/KB/archive/backup；文档已明确。forget 无二次确认，clear 有 2 分钟确认码；存储失败时确认码保留（并发缺陷见 M5）。
- Web 面未发现 `delete_fact`/`clear_facts` 调用，与“Web 仍是只读”一致。
- 跨用户/跨会话删除由存储层硬约束，本轮未放宽。

## 5. 与在库报告衔接复核

在库报告：`review/REVIEW-c24a808..410762e.md`（H0 / M11 / L9，“需修改后发布”）。当前未提交 diff **未触及 update runner、shutdown、健康检查、回滚和回执相关模块**，因此上轮问题全部保持待修：

| 上轮编号 | 问题 | 当前状态 |
|---|---|---|
| M1 | update runner unit 缺 `AGENT_UPDATE_OK=1`，check-only 永远 `refused` | 保持待修 |
| M2 | 健康稳定窗把 probe 耗时算入窗口，可能误触发回滚 | 保持待修 |
| M3 | 双 shutdown 钩子各建完整预算，第二份报告覆盖第一份 | 保持待修 |
| M4 | 报告路径在 try 外展开，非法 `~user` 跳过全部清理 | 保持待修 |
| M5 | 健康任务异常重抛，阻断后续 shutdown 钩子 | 保持待修 |
| M6 | `0=不限`/native deadline 破坏总预算契约 | 保持待修 |
| M7 | PG 初始化失败降级 InMemory 后仍可被判健康 | 保持待修 |
| M8 | DB 健康探测无超时，可永久停写心跳 | 保持待修 |
| M9 | `AGENT_UPDATE_HEALTH_STABLE_SEC` 不传播到 `/update` 子进程 | 保持待修 |
| M10 | 文档声称 `/update` 有 migration 门禁，实际没有 | 保持待修 |
| M11 | 新进程回执只等 120s，慢回滚完成前静默放弃 | 保持待修 |

## 6. 修复优先级

1. **P0 / 阻断**：H1——校验 probe 响应契约，补解析层对抗测试；没有该修复不应发布/合入。
2. **P1**：M1、M2——统一“不执行 vector DDL，但其他修复仍执行”的文案；被拒时 stdout 不得出现成功信号，退出码与文档一致。
3. **P1**：M3——offset 分页改游标/快照分页，补并发插入/删除回归。
4. **P1**：M4——审计标签改为带密钥 HMAC 或随机持久标签；至少取消“不可逆”错误声称。
5. **P1**：M5——clear 校验与消费加 per-user 锁，明确多进程语义。
6. **P1**：M6——KB 导入/Wiki 同步等脚本传播 `dim_verified`，或提供统一 store 工厂。
7. **P2**：L1–L4——尾页提示、可操作的失败建议、测试接线/群聊分页断言、审计进程内保留说明。
