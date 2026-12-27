# YunBot PR #180：Web 改版复审

**范围**：`bed3f3d7..c6ef6103`（main 与 refactor/web-overhaul 的 merge-base 到 PR HEAD，4 个提交、294 个文件）。

**日期**：2026-12-27。**工作区**：开始时干净；仅新增报告及更新索引。当前模型独立审查，按调度持久化、执行与回执、前后端契约、备份生命周期四条线抽查，未逐行覆盖全部文件。实证使用临时目录、假引擎、假发送器、模拟 DOM 和本地路由，未访问生产库。

## 0. 结论摘要

| 线 | 结论 | 证据 |
|---|---|---|
| 持久化 | H1 坏条目静默消失；M2 改期、M3 旧确认 | 临时 jobs.json |
| 执行与回执 | H2 跨代写错状态；M1 一次性任务自动重发 | 实际 runner + 假投递 |
| 前后端 | M4 旧版两类 Provider 编辑和删除失效 | Node 捕获字段 + API 断言 |
| 备份 | M5 请求取消时提前解锁 | 临时文件锁 + 阻塞线程 |
| 门禁 | **阻断**，2 H、5 M；CI 10 项成功 | 本地 Python 6638 通过、前端 319 通过 |

## 1. 已实证的问题

### H1 自动停用和 QQ 更新会静默删掉其他无效任务【已复现，verified】

`agentcore/scheduler/agent_turn.py:360–378,920–941` 的 `loaded, _errs = jobs_mod.load(...)` 后直接 `jobs_mod.save(loaded, ...)`；`agentcore/scheduler/cron_service.py:202–221` 更新同样忽略 errors。`jobs.py:637` 全量替换 jobs 数组。Web 已有的拒写检查只保护部分入口。此缺口在基线已有，本分支新增的坏条目保护未覆盖它。

用 `tests/test_scheduler_jobs.py` 的 `_job_raw()` 构造过期一次性任务，追加 `{"id":"repair-me"}`；运行 `tick()` 后主文件从两条变一条。另用普通任务和同一坏条目调用 `apply_update('j1', {'name':'new'}, jobs_path=p)`，也从两条变一条。文件备份可用于找回，活动配置仍静默丢失。建议所有读改写路径统一拒绝带解析错误的快照，或原样保留未解析条目；覆盖自动过期、执行结束、QQ 增删改和导入。拒绝停用时需同时处理 M1。

### H2 删除重建后，旧执行仍投递且把新任务标为成功【已复现，verified】

`agentcore/scheduler/agent_turn.py:647–659,885–905` 以 `j.id == job.id` 找目标，新旧排期相同即可通过；`jobs.py:518,631–634,844` 的运行态按 id 合并。配置已有 generation，执行回写未使用。`final_next = None` 只保留下次时间，仍写状态和回执。

在假引擎 `run()` 中删除 j1，创建同 id、同目标、同 cron 的新任务并严格写入相同的未来排期，再返回旧正文。断言新旧 generation 不同；首轮 tick 后假发送器收到 1 条，新任务从未运行，`last_status` 却为 `ok`。这是可重建任务的运行记录静默串写。建议在发送前、所有状态写入及自动停用前核对执行代际；检查与持久化共用写锁，兼容无 generation 的旧任务。用上述交错断言无旧投递、无旧回执。

### M1 一次性任务停用失败后会再次发送【已复现，verified】

`agentcore/scheduler/agent_turn.py:286–295,904–905,935–947`：成功或结果不确定时的保护值 `anchor + _ONCE_GRACE_MS + 1` 又被 `max(job.once_at_ms, job.next_run_at_ms or 0)` 当成新的宽限起点。

设置 `onceAtMs=now`，首轮只让 `jobs.save` 抛 OSError，sidecar 正常。实测 enabled 仍 true、next 偏移 300001 ms；恢复保存并将 tick 时钟前移 6 分钟，发送次数 1→2。分别用 sent 和 uncertain 均复现。应区分明确失败的重试和终态停用保护；同一排期已 ok/partial/uncertain 只补停用。保留 `tests/test_scheduler_jobs.py:2520` 的正常失败重试用例。

### M2 QQ 修改一次性 cron 后仍按旧时刻触发【已复现，verified】

`agentcore/scheduler/cron_service.py:123–139,154–161` 保留旧绝对时间，`jobs.py:749–752` 优先 `return job.once_at_ms`。隔离任务 UTC 未来 00:00，`apply_update` 将 `0 0 * * *` 改成 `0 12 * * *`，重读 cron 已更新、next 仍是原 00:00。Web 改期修复未延伸到共享更新服务。建议变更 cron/tz 时重算或强制提供匹配的新时刻；仅改正文继续保留原值。

### M3 QQ 预览可跨同名重建生效【已复现，verified】

`agentcore/scheduler/cron_admin.py:326–331,374–382` 保存 `expected_before`；`cron_service.py:15–28,149–151,206` 仅比较 `_public_fields(hit)`，缺少 generation。对 j1 预览改名，删除后按原字段重建，再传旧 `preview['before']` 给 `apply_update`：两个 revision 不同，重建任务仍被改名。建议确认保存 `hit.revision()` 并在写锁内比较，覆盖配置完全相同的重建。

### M4 旧版 LLM 和搜索 Provider 无法编辑或删除【已复现，verified】

`plugins/qq_agent_adapter/web_page_parts/script_settings.py:119–125,268,510,631,686`：Node 调用两种编辑器保存回调和两种删除函数，输入 provider 带 revision，捕获保存键均只有 `action,provider`，删除只有 `action,id`。`web_routes_llm_provider.py:36–45,219,262`、`web_routes_search_provider.py:35–44,135,173` 对已有记录要求 `expected_rev`。两条缺版本保存测试均实测 422 `provider_expected_rev_required`；可删除记录走同一检查【推演，high；最后一条另有保护】。新建不受此项影响。

README.md:251,289 仍支持旧页，`docs/web-api-contract.md:56–57` 也漏列此必填项。建议旧页冻结打开时的版本，两段均带上；增加真实旧脚本与 API 的契约测试，保留后端校验。

### M5 校验请求取消后，后台仍运行但已放开互斥【已复现，verified】

`plugins/qq_agent_adapter/web_routes_core.py:246–272`：`wait_for(asyncio.shield(task), ...)` 仅在 `except TimeoutError` 把释放移交回调。临时目录挂载真实路由，以 Event 阻塞 `_verify_backup_cached`，等待线程进入后取消外层协程；实测线程仍阻塞、`_verify_lock.locked()` 为 False，第二次 `_backup_lock` 成功。此时另一校验或删除可并行进入。仅验证协程取消，未假定断网必然取消。建议统一由工作任务结束回调释放两把锁并取走异常；补取消及超时两种互斥测试。

## 2. 被证伪与存疑

- H1 不是所有写入口：`cron_web.py:790–801` 删除会检查 errors。H2 不是 revision 碰撞，新建版本确实不同。
- M1 不涉及普通失败的延迟重试；M4 的 beta 编辑器已带版本（`ProviderEditor.tsx:165,185`）。M5 正常超时已有延迟释放路径。

## 3. 测试与文档状况

verified：`env -u TEST_DATABASE_URL .venv/bin/python -m pytest -q`：6766 收集，6638 passed、127 skipped、1 xfailed，与 BACKLOG 一致。`pytest -q tests/test_web_providers.py -k stale_edit_confirmation` 两条通过。Ruff check、format --check（463 文件），web 下 `npm test`（34 文件/319）、`npm run lint`、`npm run check:generated` 通过。`gh pr view 180` 核实该 HEAD 的 10 项成功，含 pg-test、coverage、Web、ARM64。`git diff --check origin/main...HEAD` 报旧评审 Markdown 三处行尾空格及 `web/src/features/memory/model.ts:117` 末尾空行，仅记录。

`3addb33` 引入 beta，`239027a` 补管理与调度逻辑，`dd816e8`、`c6ef610` 调整迁移、动画与并发测试。`.env.example:104,181,184` 有校验超时及 revision 配置说明。`web/package-lock.json` 已跟踪。unknown：未独立复跑 PG、ARM64、浏览器 E2E、Windows、真实 QQ/飞书投递、跨标签下载、大文件峰值及依赖公告核验；CI 不能替代真实通道。按 §8.3，H1/H2 阻断。

## 4. 已验证为无问题的关键项

调度重建会更换版本（实跑）；发送时排期改变有保护但同排期重建除外。两类 Provider 的旧版本确认测试均通过。旧版入口仍挂载，日志源码已跟踪，生成页与本地构建一致。备份普通超时与取消有独立分支（静态 high）。

## 5. 与在库报告的衔接复核

| 记录 | 复核 |
|---|---|
| [Web 首审](REVIEW-web-overhaul.md) | H1/M4 提醒保留参数和原子替换见 `cron_web.py:738–757`；M1/M6 收录与计数已核；M2/M3 旧 MCP、定时测试通过，另见 M4 Provider；M5 Web 改期与本轮 QQ M2 分开处理。 |
| [UI 复审](REVIEW-web-overhaul-ui-20261226.md) | M1/M2 对应前端测试及 CI 通过，未重新逐页验收导航及文字。 |
| [综合修复记录](FIX-web-overhaul-audit-20261227.md) | H2 防重不覆盖停用失败，H3/H4 有客户端覆盖缺口；M19/M21/M22、L10 见本轮 H1/H2、M1/M3。H1 写面、H5 守卫相关套件通过。未逐项重验全部历史 M/L。 |

## 6. 修复优先级建议

先一起修 H1、H2、M1，避免仅拒绝停用写入又触发重发；随后修 M2/M3 的 QQ 确认与排期，补 M4 旧版契约和 M5 取消清理。将以上交错固化成回归，再跑完整门禁。
