# YunBot 增量代码评审报告

**评审范围**：`272c802..25cf3de`（21 个 commit；`git diff --stat`：132 files changed, 11439 insertions(+), 887 deletions(-)）
**评审日期**：2026-12-23
**评审方式**：4 条只读审查线（权限与执行管理 / 记忆存储与嵌入 / 消息调度与更新生命周期 / 沙箱、部署、CI 与文档测试）＋主代理逐条实证。遵守 `review/REVIEW-WORKFLOW.md`；未使用子代理或 Workflow。
**工作区状态**：`main @ 25cf3de`，评审开始时 `git status` 干净；期间未修改业务代码、配置或测试，只新增本报告并更新 `review/REVIEW-WORKFLOW.md` 索引，未 commit/push。生产数据库未连接、未查询。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | 未发现 H 级问题 |
| 发布建议 | **阻断归档**：3 项 M（更新回滚账本丢失仍可回滚、写工具空结果可重放、全量测试进程非零退出），按规范不得以“未验证面”降级 |
| 新增/存量 | 3 项 M 均为本轮增量引入或在本轮门禁暴露；1 项 L 为 HA WebSocket 整体时限 |
| 计数 | **H0 / M3 / L1** |
| 门禁 | ruff check/format、pyright agentcore、eval、review 文档结构通过；**全量 pytest 退出 1，不能声称通过** |
| 上轮衔接 | `FIX-full-2.0.0.md` 28 项中 27 项实现复核一致，M13 被本轮新条件重新打开 |

### 审查线

1. **权限与执行管理**：`agentcore/skills/{access,registry,command_levels,self_awareness,homeassistant_skill,web_fetch}.py`、`plugins/qq_agent_adapter/{agent_management,command_levels,pipeline}.py`、`agentcore/loop/engine.py`。
2. **记忆、存储与嵌入**：`agentcore/memory/{store,schema_repair,nebula}.py`、`agentcore/embedding/client.py`、pending facts 回填路径、PG 契约与隔离。
3. **消息、调度、更新与生命周期**：`scripts/{self_update,update_runner,health_check,llm_config,bench_vector_scale}.py`、systemd unit、`lifecycle.py`、`health.py`、cron 多目标投递。
4. **沙箱、部署、CI 与文档测试**：NAS 文档、CI workflow 拆分、eval harness、`.env.example`、`CHANGELOG.md`、review 索引与测试门禁。

## 1. 已实证的问题

### M1（更新回滚，已复现）账本从有值变为 `()` 时仍允许自动回滚

**位置**：`scripts/self_update.py:683`

```python
if current != () and current != schema_before:
    return False, "数据库迁移账本已变化，拒绝自动回滚代码……"
```

**证据【verified】**：纯内存调用真实 `_rollback`，patch `_schema_versions = ()`、`schema_before = ('0001', '0002')`、`verify_schema = True`，并 stub 备份及后续写操作，得到：

```text
rollback_allowed = True
backup_called = ['backup']
```

本意是允许“当前确实未配置 DB 且之前也未配置 DB”的回滚；但账本被清空、迁移表丢失或读取结果为 `()` 时也会被放行，与 M13 的 fail-closed 目标相反。

**影响【推演】high**：数据库账本丢失属于无法证明旧代码兼容的状态；此时 `reset --hard` 到旧版本再 sync/restart，可能把部署带入不可启动状态，且当前代码的备份动作并不等同于数据库备份。

**建议**：仅当 `schema_before == ()` 时接受 `current == ()`；其余情况严格比较。增加“之前有账本、现在 `()`”必须拒绝的回归，不要只测“从未配置 DB”。

### M2（副作用重放，已复现）写技能返回 `None` 或抛异常被当作成功结果

**位置**：`agentcore/skills/registry.py:296-299`

```python
return await skill.handler(**params)
except Exception:
    logger.exception("skill execution failed: %s", name)
    return "Error: skill 执行失败，请稍后再试。"
```

**证据【verified】**：本轮新增 `eval.run` 的真实 registry 用例显示，写工具 handler 返回 `None` 时实际执行 **3 次**，抛异常时实际执行 **2 次**（期望均为 1）；eval 因该缺口标为 XFAIL，`eval.run` 汇总为 `19 PASS / 2 XFAIL / 0 FAIL`。engine 将 `None` 转为空串，且异常被替换为普通 `Error:` 文本，均不会进入本轮 uncertain 集合；连续失败熔断也不能阻止“成功后再次调用”。

**影响【推演】high**：发消息、删除、控制设备等工具的结果不确定时，模型可在同一轮换措辞重试，造成重复副作用。HA 的 uncertain 加固只覆盖明确返回 `uncertain:` 的工具，未覆盖这条路径。

**建议**：非只读技能返回 `None` 时按结果不确定处理；异常应进入 uncertain 并抑制后续重放。新增非 XFAIL 回归断言 handler 只执行一次。

### M3（测试门禁，已复现）全局 `__import__` 桩使 pytest 崩溃并退出 1

**位置**：`tests/test_logging_setup.py:239-242`

```python
def _boom():
    raise RuntimeError("no loguru")

monkeypatch.setattr(
    "builtins.__import__", lambda *a, **k: (_ for _ in ()).throw(_boom())
)
```

**证据【verified】**：

```text
.venv/bin/python -m pytest -q tests/test_logging_setup.py
12 passed in 0.68s
Exit code: 1
```

全量套件同样在输出 `2394 passed, 36 skipped, 2 xfailed` 后退出 1。pytest 生成失败报告时 `_pytest.fixtures` 的导入被该桩再次抛出；随后 `linecache.checkcache()` 导入 `os` 再次触发同一异常，穿透 pytest。该文件在本轮 diff 中**没有变化**，是存量测试在现有 pytest/Python 环境下暴露的门禁缺陷；不能将其表述为业务断言失败，也不能因为出现 `passed` 就判定套件通过。

**影响【推演】high**：本地全量、CI 全量/覆盖率与 `check_review_docs --check-stats` 均可能非零退出，阻断发布门禁并掩盖真正失败。

**建议**：不要 patch 全局 `__import__`；用 `sys.modules['loguru'] = None` 或注入受控替身模块模拟导入失败。增加“该文件参与全套件时退出码为 0”的门禁断言。

## 2. 证伪与未升级项

| 疑点 | 结论与依据 |
|---|---|
| HA 移除实体白名单导致任意群成员读全部实体 | **不成立**。`_configured()` 收紧后仍走 access/level 校验，扩大实体读取仅对管理员；意图与 `CHANGELOG.md`、文档一致。 |
| cron 多目标 public 准入可被普通用户借道 | **未发现**。`access.evaluate` 的 public 放行要求 `cron:` 身份与专用 group 哨兵同时成立，普通成员分支排除哨兵；runner 先校验目标白名单与预算，再设置投递目标。 |
| pending facts 补嵌会跨用户更新或重复抽取 | **未发现**。`user_id` 参与更新条件；内存 fact id 全局递增；进程启动即置 dirty，下次 remember 前先补嵌。 |
| uncertain 工具在并行分支被重放 | **未发现**。并行路径只调度只读工具，非只读工具走串行/TTS 锁后路径并已从本轮 schema 移除。 |
| NAS 挂载遮住字体、无 `.env` 不可部署 | **未发现**。文档拆分为持久化目录与字体目录，提供纯 environment 与标准 SSH/.env 两条路径；env 写入有 409/路径门禁。 |
| CI 拆分后 PG 测试并发或覆盖率下降 | **未发现静态问题**。PG 独占串行，coverage 仍 80%，docs 单独 fetch-depth 0 并 `--check-stats`；真实 CI 执行结果 unknown。 |
| 压测脚本误连生产库 | **未发现**。独立 bench schema、拒绝 public 表、库名含 test/bench/scratch/ctest、默认拒绝 5432；本轮未连接任何数据库。 |
| `llm_config` 新命令泄露 key 或留下宽权限备份 | **未发现**。不打印 key，备份 0600、`O_EXCL`/`O_NOFOLLOW`，只保留 10 份。 |
| 上轮 M11/L6 嵌套引用与消息处理回退 | **未发现**。保留纯媒体与内层 forward，且全轮 16 节点/2 秒预算仍在。 |

## 3. L 级问题、验证与未验证面

### L1（HA WebSocket，静态）只限制单次 recv，没有整体 deadline

**位置**：`agentcore/skills/homeassistant_skill.py:300-328`

```python
first = json.loads(await asyncio.wait_for(ws.recv(), _TIMEOUT))
...
msg = json.loads(await asyncio.wait_for(ws.recv(), _TIMEOUT))
```

每次 `recv` 都有超时，但认证、事件订阅和命令等待之间没有总时限；异常情况持续逐条返回合法事件时，调用可长期占用异步任务。**置信度 low**，本轮未做真实 WebSocket 慢流复现。

**建议**：为 `_ws_call` 整体包一层 deadline；认证阶段失败按普通错误，命令已发出后的超时按 uncertain 处理，避免发送结果不明时重试。

### 实跑证据

| 检查 | 结果 |
|---|---|
| `.venv/bin/ruff check agentcore plugins tests bot.py scripts eval` | **verified**：All checks passed |
| `.venv/bin/ruff format --check agentcore plugins tests bot.py scripts eval` | **verified**：419 files already formatted |
| `.venv/bin/python -m pyright agentcore` | **verified**：0 errors / 0 warnings / 0 informations |
| `.venv/bin/python -m eval.run` | **verified**：21 例，19 PASS、2 XFAIL、0 FAIL；XFAIL 对应 M2 与 cron 搜索分类器 |
| `.venv/bin/python -m pytest -q` | **verified**：退出 1；`2394 passed, 36 skipped, 2 xfailed` 后由 M3 崩溃 |
| `.venv/bin/python -m pytest -q tests/test_logging_setup.py` | **verified**：`12 passed` 但退出 1，复现 M3 |
| `.venv/bin/python -m pytest -q --ignore=tests/test_logging_setup.py` | **verified**：退出 0；`5916 passed, 124 skipped, 2 xfailed`（排除 M3 文件后的补充验证，不能替代完整套件） |
| `.venv/bin/python scripts/check_review_docs.py` | **verified**：[ok] 索引/产物位置/README/CHANGELOG；未带 `--check-stats`，因为全量统计会再次触发 M3 |

### 未验证面

- **unknown**：真实 GitHub CI、真实 Postgres 契约套件、覆盖率；本轮遵守生产库隔离，未连接任何数据库。
- **unknown**：真实 Home Assistant 控制、历史/日志/统计接口与慢 WebSocket；仅静态审查和单测。
- **unknown**：真实 NAS/systemd 部署、自更新重启与回滚；更新链只做内存函数复现，未触碰生产部署。
- **unknown**：真实浏览器视觉与移动端交互；本轮未取得可执行的 Node DOM 用例（当前 `tests/` 无 `.mjs`），不沿用上一轮 DOM 通过结论。

## 4. 已检查但未发现需修改的问题

- 权限分层：superuser 在白名单群按真实 level 执行；普通成员仅 public low 只读；prompt 型 handler 默认只读且已正确 `await`。
- 秘密边界：`repo_read` 默认公开目录收敛，秘密目录门禁先于 allow；`web_fetch` 逐跳校验并 pin 全部解析地址，关闭环境代理覆盖。
- 记忆链路：默认向量 1024，HNSW 只对实际列维度 ≤2000 启用；维度不匹配显式失败；星云用户核心确定性 Top512 且保留真实总数。
- 生命周期：shutdown context 按事件循环共享、标准步骤去重、额外 closer 唯一 label、非法报告路径降级、scheduler 不传 `None`。
- 更新链路：`AGENT_UPDATE_OK`、健康稳定窗传播、动态回执预算、`rolling_back` 等待终态、migration diff 不可比较记为 failed、skipped 保留旧 notice 均已落实。
- 文档：HA 权限扩大、向量默认变化、NAS 部署方式、CI 拆分与已知 eval 缺口均有说明；未发现新的反向声称。

## 5. 上轮修复衔接（`FIX-full-2.0.0.md` 28 项）

下表是**实现静态复核**结论；除 M1/M2 另有本轮实证外，未逐项重跑上一轮定向测试，原失败→通过证据仍以 FIX 报告为准。

| 上轮项 | 复核结论 |
|---|---|
| H1 / H2 | 实现一致：秘密目录拒绝；逐跳 DNS pinning |
| M1–M10 | 实现一致：marker、shutdown 共享预算/报告、路径降级、健康异常/降级/超时、稳定窗、文档更正、动态预算均保留 |
| M11 / L6 | 实现一致：纯媒体与嵌套 forward 保留，16 节点/2 秒预算保留 |
| **M13** | **重新打开，见本报告 M1**：新增 `current == ()` 特例破坏了账本丢失时的拒绝条件 |
| M14 / M15 | 实现一致：`qq_zone_list` 围栏；公开只读声明与 prompt handler 修复 |
| L1 / L2 / L3 | 实现一致：8 位标签、内存 reset no-op、维度/HNSW 显式跳过并失败 |
| L4 / L5 | 实现一致：请求序号/AbortController；用户核心 Top512 与真实总数 |
| L7 / L8 / L9 / L10 / L11 | 实现一致：撤回文案收窄、`(self_id,file_id)`、migration failed、skipped 保留 notice、health interval 非 live |
| FIX §2 已知风险 | 真实更新链、浏览器时序与大规模帧率仍未验证；本轮不升级为新的已复现问题 |

## 6. 优先级

1. **P1**：修 M1 回滚账本判定，补“有账本变 `()`”回归。
2. **P1**：修 M2 不确定结果与异常的重放抑制，移除对应 XFAIL 并验证只执行一次。
3. **P1**：修 M3 测试导入桩，恢复可用的全量/CI/归档门禁；随后重跑完整套件与覆盖率。
4. **P2**：为 HA WebSocket 加整体 deadline（L1），并明确命令发出后超时的 uncertain 语义。
