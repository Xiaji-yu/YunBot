# YunBot 近期 Commit 评审报告

**评审范围**：`c24a808..410762e`（2 个 commit）
**评审日期**：2026-12-17
**评审方式**：4 条审查线（Workflow：DeepSeek Flash 初审 + Step 5 交叉复核）+ 主代理逐条实证（全量测试、lint、纯内存/临时目录复现、证伪）
**工作区状态**：评审开始时 `git status` 干净、detached HEAD `410762e`；本轮只新增本报告并更新 `review/REVIEW-WORKFLOW.md` 索引，未修改业务代码/配置/测试，未 commit/push。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **无 H；11 条 M**。最需要先修的是：每日 update runner 的 systemd unit 缺更新门禁导致 check-only 永远 `refused`（M1）、停机预算被两个 shutdown 钩子各执行一次且报告互相覆盖（M3）、健康稳定窗把探测耗时算入窗口并可能误触发回滚（M2） |
| 运维/更新 | M1–M2、M9–M11；健康门禁与回执链存在可复现的契约缺口 |
| 生命周期 | M3–M6；总预算、报告路径、异常隔离与 `0=不限` 配置契约不成立 |
| 健康检查 | M7–M8；PG 降级会被判健康，DB 探测无超时可永久停写心跳 |
| Web 拆分 | 无 H/M；拆分本身行为等价，1 条测试护栏 L |
| 文档/声称 | M10；README/operations 声称 `/update` 有 migration 门禁，实现中没有 |
| 测试 | `5302 passed, 90 skipped, 174 warnings`；ruff check 通过；pyright 0 errors；`check_review_docs.py --check-stats` 结果见 §3 |
| 声称核对 | runner “每日 check-only”与 `/update` “migration 门禁/连续健康稳定 30s”声称不符；回滚失败记 `unhealthy` 的声称与实现一致 |
| 发布建议 | **需修改后发布**；无 H 级阻断，但 M1–M6 应作为发布前必修 |

计数：**H0 / M11 / L9**。所有 M 均给出主代理复现或纯内存/临时目录仿真；真实 systemd/Docker/PG/浏览器面见 §3。

## 1. 已实证的问题

### M1（运维，已复现）每日 update runner 的 unit 缺 `AGENT_UPDATE_OK=1`，check-only 永远被拒绝

**位置**：`scripts/systemd/yunbot-update-runner.service:7-13`

```ini
[Service]
Type=oneshot
User=xiaji
Group=xiaji
WorkingDirectory=/home/xiaji/apps/yunbot
EnvironmentFile=/home/xiaji/apps/yunbot/.env
ExecStart=/home/xiaji/apps/yunbot/.venv/bin/python /home/xiaji/apps/yunbot/scripts/update_runner.py
```

**证据【已复现】**：unit 文本不含 `Environment=AGENT_UPDATE_OK=1`；以空环境调用真实 `scripts.self_update.preflight({})` 返回：

```text
(False, 'AGENT_UPDATE_OK 未设置：当前不是生产方式启动的进程，拒绝更新')
```

`update_runner.run()` 在 preflight 后直接写 `refused` 并返回，因此 timer 每天执行只会得到 `refused`，不会进入 fetch/CI/migration/update_available 流程。

**影响**：新增的“影子模式每日巡检”在文档描述的安装方式下不可用；运维会误以为 runner 已覆盖检查。

**建议**：unit 增加 `Environment=AGENT_UPDATE_OK=1`（该标记只由 unit 注入，不写入 `.env`），并增加读取 unit 文本、断言标记存在的测试； alternatively 为 check-only 提供独立、无写权限的 preflight 入口。

### M2（更新，已复现仿真）健康稳定窗把 probe 耗时计入窗口，末段可能误报超时并回滚

**位置**：`scripts/self_update.py:465-487`

```python
wanted = _health_stable_sec() if stable_sec is None else max(0.0, stable_sec)
if wanted <= 0:
    return True, ""
deadline = clock() + wanted + 1.0
stable_since: float | None = None
while True:
    ok, reason = probe(target_sha, timeout=max(0.1, deadline - clock()))
    if ok:
        if stable_since is None:
            stable_since = clock()
        elif clock() - stable_since >= wanted:
            return True, ""
    else:
        stable_since = None
        last_reason = reason
    if clock() >= deadline:
        return False, f"{wanted:g} 秒内健康未连续稳定：{last_reason or '探测未完成'}"
```

**证据【已复现，仿真】**：注入耗时 `0.4s`、始终成功的 probe，调用真实 `_wait_health_stable(stable_sec=30)`：

```text
stable_probe= (False, '30 秒内健康未连续稳定：TimeoutExpired') successes=22 last=29.79999999999999
```

窗口起点取第一次 probe **结束**时刻，而每次 probe 又消耗预算；临近 deadline 时 `timeout` 被压到 `max(0.1, remaining)`，一次本来会成功的探测被改成 `TimeoutExpired`，连续稳定计数清零。

**影响**：机器只要持续健康，也可能在 30s 窗口边界误判不健康，触发 `rolling_back`，造成不必要的重启/回滚。

**建议**：窗口基于连续成功探测的**开始时间**或独立于 probe 耗时的单调时钟区间计时；末次探测使用固定合理超时，不因窗口剩余时间缩短到小于正常探测耗时；补充“慢但成功 probe”回归。

### M3（生命周期，已复现）两个 shutdown 钩子各建完整预算，第二份报告覆盖第一份

**位置**：`plugins/qq_agent_adapter/__init__.py:1284-1324`、`bot.py:59-96`、`plugins/qq_agent_adapter/lifecycle.py:242-259`

```python
total_budget = _shutdown_budget() if budget is None else max(0.0, float(budget))
reserve = min(max(0.0, close_reserve), total_budget / 2) if total_budget > 0 else 0.0
deadline = time.monotonic() + total_budget if total_budget > 0 else None
work_deadline = deadline - reserve if deadline is not None else None
report = ShutdownReport(
    path=report_path if report_path is not None else _report_path(),
    budget=total_budget,
    close_reserve=reserve,
)
```

NoneBot 的 shutdown 钩子按注册顺序逆序执行；插件钩子与 `bot._close_agent` 都调用 `shutdown_agent()`，且都不传 `budget/report_path`，因此每次调用都新建一个 60s deadline 和同一个默认报告路径。

**证据【已复现，仿真】**：用两个真实 `shutdown_agent` 调用模拟双钩子，`budget=0.2`：

```text
two_hook_budget: elapsed=0.406s（单次 0.2s 预算，两次累计约 0.4s）
report_overwrite: 最终报告 steps 只有 debounce/mcp/stats/archive/growth/memory，没有 scheduler.drain
```

**影响**：总停机时间可接近双倍预算；最终报告只保留第二次钩子，第一次的 `scheduler.drain` 等记录被覆盖，运维无法从报告还原真实停机过程。外部 `stop_grace_period=60s` / systemd `TimeoutStopUSec=90s` 还可能截断第二次清理（真实信号行为未本地验证，见 §3）。

**建议**：只保留一个生命周期所有者；或把预算/report 作为进程级单例共享，第二个钩子只补收它拥有的 closer，不再新建 deadline/report。

### M4（生命周期，已复现）报告路径在 try 外展开，非法 `~user` 会跳过全部清理

**位置**：`plugins/qq_agent_adapter/lifecycle.py:63-68,248-261`

```python
def _report_path() -> Path | None:
    raw = (os.getenv("AGENT_SHUTDOWN_REPORT") or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_absolute() else Path.cwd() / path
```

```python
report = ShutdownReport(
    path=report_path if report_path is not None else _report_path(),
    budget=total_budget,
    close_reserve=reserve,
)
ctx = _ShutdownContext(...)

try:
```

**证据【已复现】**：设置 `AGENT_SHUTDOWN_REPORT=~no-such-user/report.json`，所有 closer 替换为记录调用：

```text
invalid_report_lifespan: raised=RuntimeError, calls=[]
```

**影响**：一个纯诊断路径配置错误会使 scheduler drain、debounce flush、memory/extra closer 全部跳过，并让 NoneBot 后续钩子也不再执行。

**建议**：路径解析放进 try，或先得到安全默认路径再构造 report；报告路径错误只记日志并禁用报告，不影响清理。

### M5（生命周期/健康，已复现）健康任务异常会在 stop 时重抛，阻断后续 shutdown 钩子

**位置**：`plugins/qq_agent_adapter/health.py:69-89`

```python
async def stop(self) -> None:
    self._shutting_down = True
    if self._last is not None:
        payload = dict(self._last)
        payload["shutting_down"] = True
        payload["healthy"] = False
        payload["heartbeat_at"] = time.time()
        self._write(payload)
    if self._task is not None:
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None


async def _loop(self) -> None:
    while True:
        self._last = await self._snapshot()
        self._write(self._last)
        await asyncio.sleep(self._interval)
```

**证据【已复现】**：让健康 task 以 `RuntimeError` 结束，再调用真实 `stop()`：

```text
health_stop_failure: raised=RuntimeError, task_still_set=True
```

插件 `_shutdown_agent()` 在 `await health.stop()` 之后才调用 `shutdown_agent()`，因此异常会直接跳过清理。

**影响**：健康心跳一旦因未预期异常退出，不仅不再更新，还会把停机清理链打断。

**建议**：`_loop` 对每轮 snapshot 做异常隔离并继续/退避；`stop()` 捕获并记录任务异常，保证清理钩子继续执行。

### M6（生命周期，已复现）`0=不限` 与 native deadline 路径破坏总预算契约

**位置**：`plugins/qq_agent_adapter/lifecycle.py:163-201,262-271`、`agentcore/scheduler/__init__.py:91-104`

```python
if native_param is not None:
    result = await factory(**{native_param: timeout})
elif timeout is None:
    result = await factory()
else:
    result = await asyncio.wait_for(factory(), timeout)
```

```python
await ctx.run(
    "scheduler.drain",
    lambda **kw: drain(**kw),
    deadline=work_deadline,
    per_step=ctx.flush_timeout,
    native_param="timeout",
)
```

**证据【已复现】**两个子场景：

1. `AGENT_SHUTDOWN_BUDGET=0`、`AGENT_SHUTDOWN_FLUSH_TIMEOUT=0` 时 `_timeout()` 返回 `None`，真实 `AgentScheduler.drain(timeout=None)` 在 `math.isfinite(None)` 抛 `TypeError`：

```text
zero_budget_real_scheduler: TypeError: must be real number, not NoneType
scheduler_started=True, inflight_done_at_return=False
```

2. 用会忽略取消的 scheduler/debounce 替身模拟取消 resistant closer，`budget=0.08`：

```text
scheduler_cancel_resistant: 90ms 时仍 false，最终 0.091s，memory_closed=False
debouncer_cancel_resistant: 最终 0.101s，memory_closed=False
```

native 路径直接 `await factory(...)`，没有外层 `wait_for`；一旦被调 closer 吞掉取消，剩余预算无法强制推进，后续 `memory.aclose` 会被 `timeout<=0` 跳过。

**影响**：`0=不限` 文档配置会让 scheduler 保持 started/draining；慢/ resistant closer 会突破总预算并跳过内存关闭。`debounce.flush_all` 的 shield 是为避免 runner 写已关闭 memory 而有意设计，但新总预算契约必须承认这个冲突并给出强制策略。

**建议**：native 路径禁止把 `None` 传给要求有限数值的组件；`0=不限` 只允许用于明确诊断并禁用总预算，或映射到组件支持的哨兵。对 resistant closer 采用“到点停止等待、记录 abandoned、继续关闭 memory”的隔离策略，而不是继续等待。

### M7（健康，已复现）配置 PG 但初始化失败降级 InMemory 后，心跳仍可被判健康

**位置**：`plugins/qq_agent_adapter/health.py:109-129`、`scripts/health_check.py:122-125`

```python
db: bool | None = None
pool = getattr(self._memory, "pool", None)
if pool is not None:
    try:
        await pool.fetchval("SELECT 1")
        db = True
    except Exception as exc:
        db = False
        errors.append(f"db: {type(exc).__name__}")
elif getattr(self._memory, "db_url", None):
    db = False
    errors.append("db: pool unavailable")
```

```python
if "db" not in health or health.get("db") not in (None, True):
    reasons.append("db: 心跳内 DB 探测失败，或字段缺失")
```

**证据【已复现】**：模拟“配置了 DB，但 memory 降级为无 pool/db_url 的 InMemory”：

```text
fallback_health= {'db': None, 'healthy': True, 'validate_ok': True}
```

健康脚本随后用 `DATABASE_URL` 做独立探测；一旦 DB 恢复，`ok` 仍为真，即使 bot 实际仍在使用 InMemory。

**影响**：健康门禁无法区分“未配置 DB（合法 None）”与“配置了 DB 但降级到 InMemory（应 unhealthy）”，更新可能把实际上没有持久化的进程判为健康。

**建议**：心跳记录 `db_configured`/`db_mode`，降级到 InMemory 时显式 unhealthy 或至少 distinct degraded；`health_check` 对“配置了 DB 但心跳 db=None” fail-closed。

### M8（健康，已复现）DB 健康探测无超时，可永久停写心跳

**位置**：`plugins/qq_agent_adapter/health.py:109-117`、`scripts/health_check.py:52-66`

```python
if pool is not None:
    try:
        await pool.fetchval("SELECT 1")
        db = True
    except Exception as exc:
        db = False
        errors.append(f"db: {type(exc).__name__}")
```

```python
conn = await asyncpg.connect(url, timeout=5)
try:
    await conn.fetchval("SELECT 1")
```

**证据【已复现】**：让 `pool.fetchval` 永远等待，启动真实 `HealthMonitor`：

```text
hanging_db_task_done=False, file_exists=True（旧心跳文件存在但任务已卡死）
```

独立 `_db_ok()` 的 `connect(timeout=5)` 只限制连接，不限制 `fetchval` 查询。

**影响**：DB 卡住时心跳文件会过期，`health_check`/更新门禁会失败；若独立探测也卡住，探测进程可一直不返回（更新器有 10s 外部 timeout，但手动巡检没有）。

**建议**：给 `fetchval` 加显式查询/总超时（如 `asyncio.wait_for`），超时记为 `db=False` 并继续写心跳；独立探测同样加总超时。

### M9（更新配置，已复现）`AGENT_UPDATE_HEALTH_STABLE_SEC` 不传播到 `/update` 子进程

**位置**：`plugins/qq_agent_adapter/update_cmd.py:293-323`

```python
argv = [
    "systemd-run",
    "--user",
    f"--unit={unit}",
    "--collect",
    "--no-block",
    "--property=Type=oneshot",
    "--setenv=AGENT_UPDATE_OK=1",
    f"--working-directory={ROOT}",
    sys.executable,
    str(ROOT / "scripts" / "self_update.py"),
]
```

**证据【已复现】**：父进程设 `AGENT_UPDATE_HEALTH_STABLE_SEC=0`，捕获 `_spawn_update` 的 argv：

```text
stable_env_propagated=False
```

子进程 `self_update._health_stable_sec()` 只能看到 unit/.env，仍使用默认 30s。

**影响**：管理员通过 `/update` 配置的“只等 boot marker”诊断开关无效，实际仍等待 30s；与文档/环境变量 live 语义不一致。

**建议**：`systemd-run` 用 `--setenv=AGENT_UPDATE_HEALTH_STABLE_SEC=<已验证值>` 显式传播，或明确该变量只对直接运行脚本有效并在文档中降级其 live 语义。

### M10（文档声称，已复现）README/operations 声称 `/update` 有 migration 门禁，实际直接 merge

**位置**：`README.md:263`、`docs/operations.md:300`、`scripts/self_update.py:774`

```text
README.md:263  /update ... CI/工作树/migration 门禁 ...
docs/operations.md:300  /update ... CI/工作树/migration 门禁 ...
```

```python
proc = git("merge", "--ff-only", f"{REMOTE}/{BRANCH}", timeout=120)
```

**证据【已复现】**：让目标 diff 包含 `agentcore/memory/migrations/0002.sql`，调用真实 `self_update.main([])`，并记录 git 调用：

```text
migration_gate_called=False, merge_called=True, rc=0
```

对照 `git show c24a808:README.md`，旧版只写“拉 main → 同步依赖 → 重启”，没有 migration 门禁；该夸大是本范围新增。

**影响**：运维会误以为 `/update` 会在 merge 前阻止迁移变更；实际迁移在 bot 启动时执行，schema 前进后回滚会被拒绝，需要人工恢复。

**建议**：把文档改为真实语义（runner check-only 有 migration 检查；`/update` 无 merge 前 migration 门禁），或给 `/update` 补上同runner的检查并在失败时写 `refused`。

### M11（更新回执，已复现仿真）新进程回执只等 120s，慢回滚完成前会静默放弃

**位置**：`plugins/qq_agent_adapter/update_cmd.py:377-411`

```python
deadline = time.time() + 120.0
data = _read(UPDATE_STATE)
while time.time() < deadline and str(data.get("status") or "") in _RUNNING:
    await asyncio.sleep(_NOTIFY_POLL)
    data = _read(UPDATE_STATE)
if str(data.get("status") or "") in _RUNNING:
    return
```

旧进程 `_watch_result` 遇到 `rolling_back` 就 return，交给新进程；新进程固定只等 120s。默认路径“boot 90s + 稳定 30s”已经占满 120s，若进入回滚再等待旧版本 boot/稳定，会超过窗口。

**证据【已复现，仿真】**： fake clock 下状态保持 `rolling_back`，到 120s 后变为 `unhealthy`：

```text
slow_rollback_receipt= {'elapsed': 120.0, 'sent': 0, 'final_status': 'rolling_back'}
```

**影响**：回滚完成后同一进程没有新的 bot connect，管理员收不到 `unhealthy` 回执；只能再触发一次连接或主动看状态。

**建议**：让新进程回执等待“boot + 健康稳定 + 可能的回滚预算”的明确总 deadline，或在状态进入 `rolling_back` 后继续等待终态；至少把 120s 改成由实际配置计算的动态值。

### L 级问题（9 条）

| # | 位置 | 问题与影响 | 建议 |
|---|---|---|---|
| L1 | `scripts/update_runner.py:90-102` | `git diff` 失败返回 `"(无法比较 migration: ...)"` 字符串，runner 把非空结果直接判 `migration_required`； inability to compare 被伪装成“需要迁移”。已复现：`migration_failure_status=migration_required`。 | 用独立结构 `(comparable, changes)` 或自定义异常；不可比较应写 `failed`，不得归入 migration。 |
| L2 | `scripts/update_runner.py:72-78` | `skipped` 不在 `NOTICE_STATUSES`，写状态时删除已有 notice；旧“有更新”提示突然消失。已复现：`True -> False`。 | 保留旧 notice，或仅在明确成功/新检查结果时替换；skipped 不修改 notice。 |
| L3 | `plugins/qq_agent_adapter/__init__.py:1186-1190`、`web.py:724-727` | `web_enabled=bool(os.getenv(...))` 与 `mount_web()` 的 strip 后判空不一致；纯空白 token 被判“配置了 Web”但未挂载，`web=False` 且 `healthy=False`。已复现。 | 两处统一先 strip 再判空。 |
| L4 | `plugins/qq_agent_adapter/settings_spec.py:1773-1782`、`health.py:56` | `AGENT_HEALTH_INTERVAL` 标 `live=True`，但 `HealthMonitor` 在构造时固化 interval，`apply_runtime` 后不生效。已复现：env=0.25，monitor 仍 5.0。 | 标 `live=False`，或在每次 snapshot 后读取当前 env。 |
| L5 | `CHANGELOG.md`、`docs/features-interaction.md` | 新增 5 个 env 未进 `[未发布]` 清单；多处文档仍写 env 215，而 `ENV_SPECS=220`。 | 补 CHANGELOG 环境变量列表并统一统计口径。 |
| L6 | `scripts/systemd/yunbot-update-runner.service:3` | `Documentation=` 指向开发目录 `/home/xiaji/code/yunbot`，与生产 `/home/xiaji/apps/yunbot` 分离布局不一致。 | 指向生产路径，或去掉该机器特定路径。 |
| L7 | `scripts/deploy.py:216-217` | 注释称“60s + 10s 关闭预留”，实现是总预算 60s 内含 reserve（reserve 从 60s 中扣除），不是 70s。 | 更正注释为“总预算 60s，其中最多 10s 留给关闭”。 |
| L8 | `scripts/drill_restore.py:4,18,60` | docstring 仍写 `export $(grep -E '^DATABASE_URL=' .env ...)`，正文却说复用自动读取；旧导出方式会泄漏/破坏环境语义。 | 统一为自动加载或显式无打印读取，删除过期命令。 |
| L9 | `tests/test_web.py:246-267` | raw-string 护栏 `re.search` 只要求片段中出现任意一个 raw 字符串；同文件后续非 raw 字符串会漏检。纯内存变异已证实；当前 8 个资源文件各只有 1 个字符串赋值，暂无实际漏检。 | 用 `re.findall` 并断言所有字符串赋值都是 raw，或对每个常量逐个检查。 |

## 2. 被证伪的发现

| 怀疑 | 结论 | 依据 |
|---|---|---|
| “首次上线/从旧版本升级时，回滚必然被新健康门阻断” | **证伪，不单列** | 首次升级执行的是旧 updater，根本没有新健康探针；只有手工拼接新旧代码或未来删掉探针才会触发。跨版本兼容风险并入 M10 的文档/门禁说明。 |
| “BACKLOG 的 5285 与当前 5302 统计不一致，属于本轮 L” | **证伪** | 5285 是历史快照；当前默认套件实跑 `5302 passed + 90 skipped = 5392 collected`，不是“当前数字错”。本轮未改 BACKLOG 统计声称。 |
| “runner 检查的 `agentcore/memory/migrations.py` 路径不存在，必然误报” | **证伪** | 实际注册表是 `migrations/` 包；即使只改包内 SQL，`git diff -- agentcore/memory/migrations` 也能捕获。路径漂移最多是命名冗余，不是必然误报。 |
| “Web 拆分改变页面行为” | **证伪** | 以 `ef6b17e` 为基线，拆分前后模板+资源字节完全相等；以 `c24a808` 为基线的差异仅来自 `ef6b17e` 本身的双轴图表改动。Node `vm.Script` 语法、TestClient 页面/API、路由清单测试均通过。 |
| “`/reboot` 不先 health.stop 会让更新误判健康” | **部分证伪，不单列** | reboot 会 drain scheduler，心跳随即转为不健康；且 update lock/expected-sha 有额外护栏。未见可利用路径。 |
| “上一轮 FIX 的图表修复被本轮ops提交破坏” | **证伪** | 当前代码仍无双轴零值抬升；相关测试在全量套件中通过。 |

## 3. 测试与文档状况

### 3.1 实跑结果

| 检查 | 结果 | 证据口径 |
|---|---|---|
| `.venv/bin/python -m pytest -q` | **5302 passed, 90 skipped, 174 warnings in 171.06s** | verified |
| `.venv/bin/ruff check .` | **All checks passed**（ruff 0.17.6，与 pyproject pin 一致） | verified |
| `.venv/bin/ruff format --check .` | **FAIL**：11 份历史 review Markdown 需重排；494 个文件已格式化 | verified；失败文件均不在本次 diff，属存量问题 |
| `uvx --from pyright==1.1.414 pyright agentcore` | **0 errors, 0 warnings**（.venv 未装 pyright，使用与 pin 一致的 uvx） | verified |
| `uv build --wheel --out-dir /tmp/opencode/yunbot-wheel` | **Successfully built yunbot-1.9.5-py3-none-any.whl**；wheel 含 `web_page.py` 与全部 8 个 `web_page_parts/script_*.py`、`style.py`、`__init__.py` | verified |
| `.venv/bin/python scripts/check_review_docs.py` | **PASS**（索引、产物位置、文档链接、CHANGELOG） | verified |
| `.venv/bin/python scripts/check_review_docs.py --check-stats` | **PASS**：索引/产物/README/CHANGELOG 通过；`BACKLOG 计数与 pytest 实测一致` | verified（首次后台运行因 120s shell 超时被 SIGTERM，扩到 300s 后完整通过） |
| `git diff --check` | **PASS**（无输出） | verified |

主要警告为存量 `pytest-asyncio` fixture loop scope 未设置、Pydantic `parse_obj`、FastAPI telemetry、Pillow `getdata` 弃用；不影响本轮通过数。

### 3.2 文档一致性

- `.env.example` 新增 5 个键：`AGENT_SHUTDOWN_BUDGET`、`AGENT_SHUTDOWN_REPORT`、`AGENT_HEALTH_INTERVAL`、`AGENT_HEALTH_MAX_AGE`、`AGENT_UPDATE_HEALTH_STABLE_SEC`；`FLUSH_TIMEOUT` 的“0”语义已改为“不设单步上限但仍受总预算”。
- `settings_spec.py` 有对应 5 个 `EnvSpec`；其中 `AGENT_HEALTH_INTERVAL` 的 `live=True` 与实际不符（L4）。
- `CHANGELOG [未发布]` 记录健康心跳、runner 影子模式、停机预算、更新健康门禁、unit 90s；未列新增 env（L5）。
- “回滚失败记 `unhealthy`，不再误报 `failed`”的声称与实现一致；但“migration 门禁”声称不成立（M10）。

### 3.3 未验证面与 Quality Gate（§8.3）

| 未验证面 | 影响条目 | 门禁结论 |
|---|---|---|
| 真实 systemd user/timer 安装与 `systemd-run` 环境传播 | M1、M9 | 无 H；M 已用真实 preflight/argv 捕获复现，真实 unit 行为具备环境后补验。不阻断合并，但发布前应做一次演练。 |
| 真实 Docker `SIGTERM`/`stop_grace_period=60s` 与 systemd `TimeoutStopUSec=90s` 信号时序 | M3、M6 | 无 H；双钩子/预算突破已仿真复现，真实外部截断尚未实测。显式列为未验证面。 |
| 真实 PostgreSQL 初始化失败降级、DB 卡住场景 | M7、M8 | 无 H；用 InMemory/永远等待的 pool 替身复现，PG 门控用例本地仍 skipped。具备 PG 环境后补验。 |
| 真实浏览器渲染与交互 | Web 拆分 | 纯 L/观测项；Node 语法、TestClient、wheel 已过，可降级为记录项。 |
| GitHub Actions 与生产 `/update` 全链路 | M2、M9–M11 | 无 H；关键逻辑已纯内存复现，CI/生产未跑，必须声明。 |

**门禁结论**：本轮无 H，不存在 §8.3 的强制阻断项；上述 M 相关真实环境面均显式列为未验证面。建议 M1–M6 发布前必修，M7–M11 随运维/更新功能一并修。

## 4. 已验证为“无问题”的关键项

- **Web 资产拆分等价**：以 `ef6b17e` 为基线，新模板按 `_CORE,_SETTINGS,_VIEWS,_MEMORY,_LOGS,_AUTOMATION,_BACKUP` 拼接后与旧页面字节一致；Node `vm.Script` 可解析全部内联脚本【verified】。
- **真实页面/API**：TestClient 页面、overview API、路由清单与图表测试通过【verified】。
- **wheel 打包**：构建成功，资源文件全部进入 wheel【verified】。
- **健康文件写入**：`HealthMonitor._write` 使用同目录 mkstemp + 0600 + `os.replace`，失败只 warning 并清临时文件【high，静态】。
- **更新锁**：`update_runner` 与 `self_update` 共用 `update.lock`；runner 锁被占用时写 `skipped`，不会并发执行【high，静态】。
- **回滚 schema 护栏**：`_rollback(verify_schema=True)` 在账本无法确认或已前进时拒绝自动回滚代码，避免旧代码读新 schema【high，静态】。
- **权限边界**：runner unit 使用固定用户、`NoNewPrivileges`、`PrivateTmp`、`UMask=0077`；未见新增网络监听或命令注入面【high，静态】。
- **无新增依赖**：本范围未新增/升级第三方依赖，未引入已知 CVE 面【high，git diff】。

## 5. 与在库报告的衔接复核

上一份：[REVIEW-workdir-20261215.md](REVIEW-workdir-20261215.md)（`068fc14..workdir`，无 H，M×4 + L×8）；修复记录：[FIX-workdir-20261215.md](FIX-workdir-20261215.md)。

| 上轮项 | 当前状态 | 本轮依据 |
|---|---|---|
| M1 图表零值人为抬升 | **已修，未见回归** | 当前实现无双轴零值抬升；全量图表测试通过 |
| M2 双轴接线/零值守卫假通过 | **已修，未见回归** | FIX 记录 7/7 变异；当前测试覆盖 `embedChart` 与零 embedding 分支，全量通过 |
| M3 `/update` 测试“未能运行”声称失真 | **已修（文档口径）** | FIX 改为实测 138 passed 并声明未进 CI；本轮未破坏该口径 |
| M4 健康失败被误称“跳过” | **已修（方案语义）** | runner 终态含 `unhealthy`；CHANGELOG 与实现一致 |
| L1–L8 | **已修/入档** | 见 FIX 逐项记录；本轮未发现被本轮 ops 提交破坏的证据 |
| 上轮未验证面：CI、真机浏览器 | **仍未验证** | 本轮 CI 未跑；浏览器仍为未验证面，Node/TestClient/wheel 只覆盖部分 |

## 6. 修复优先级建议

1. **P0（发布前必修）**：M1 runner unit 门禁、M3 单一停机所有者/共享预算与报告、M6 native deadline 与 `0=不限` 契约。
2. **P1（更新功能交付前）**：M2 稳定窗计时、M4 报告路径隔离、M5 健康任务异常隔离、M11 回执动态 deadline。
3. **P1（健康门禁可信度）**：M7 区分未配置 DB 与降级、M8 DB 探测超时。
4. **P2（配置/文档一致性）**：M9 环境变量传播、M10 migration 门禁声称。
5. **L 批**：L1–L9 可同主题批量处理；其中 L1/L2 影响 runner 状态语义，建议随 M1 一起修。

修复时请把本报告 §1 的复现脚本搬入对应主题测试（`test_update_runner.py`/`test_self_update.py`/`test_lifecycle.py`/`test_health.py`/`test_update_cmd.py`），不要新开评审批次测试文件；修复记录写入 `review/FIX-c24a808..410762e.md` 并反向链接本报告。
