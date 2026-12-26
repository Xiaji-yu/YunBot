# YunBot Web 控制台推送前评审

**评审范围**：`refactor/web-overhaul`，`bed3f3d7..workdir`（`main..HEAD` 0 个提交，含未跟踪前端与生成物）  
**评审日期**：2026-12-26  
**评审方式**：当前模型独立审查四条线，使用临时副本、Node、FastAPI TestClient、内存存储复现。  
**工作区状态**：审查前未暂存，31 个已跟踪文件变更（+2967/-299），155 个未跟踪文件；另有 Git 忽略的源码。仅新增报告并更新索引。

## 0. 结论摘要

| 审查线 | 结论 |
|---|---|
| 调度正确性 | H1 保存丢参数；M4 并发重复；M5 改期失败 |
| 构建与入库 | M1 日志模块未进入 Git 可收录集合，干净构建失败 |
| 新旧页面与权限 | M2 旧 MCP 三类请求失败；M3 旧定时编辑正文空白。计划第 262、314 行对旧版可用性的声明不成立 |
| CI、测试与文档 | Python 非 PG/性能回归 6414 passed，未覆盖上述组合；M6 测试计数漂移 |

**阻断推送、合并和发布**。H×1、M×6。临时复现用例通过意味着缺陷出现。

## 1. 已实证的问题

### H1 保存已有提醒会静默清空 params【已复现】verified

`web/src/features/automation/cron/CronForm.tsx:165,274–294` 只保留 `redactedParams: redactedParamPaths(reminder.params)`，构造 payload 时没有 params；`CronPage.tsx:388` 直接发送。`plugins/qq_agent_adapter/cron_web.py:314–316,642–671`：

```python
params = payload.get("params") if kind == "reminder" else {}
if params is None:
    params = {}
```

内存库 `schedule_add` 建一次性提醒，`params={"note":"keep"}`，取详情，带原 revision、tz、once_at_ms 仅改正文，按表单字段调用 preview → save 均 200；新 ID 详情 params 为 `{}`，原行停用。旧版同样省略此字段。建议服务端在版本检查下区分缺省与显式清空，缺省保留原值；不让客户端回传脱敏占位符。增加非空嵌套参数与脱敏场景回归。

### M1 正常收录文件后前端无法构建【已复现】verified

`.gitignore:46` 的 `logs/` 同时匹配 `web/src/features/logs/` 下 9 个文件；`web/src/app/App.tsx:17` 静态引用 `../features/logs/LogsPage`。`git ls-files --others --ignored --exclude-standard web/src` 列出 9 个文件。将 `git ls-files --cached --others --exclude-standard web` 返回的文件按目录复制到临时目录，仅链接现有 node_modules，运行 `npm run build` 退出 2，TS2307。CI `ci.yml:74–80` 会受阻。建议精确豁免该源码目录，核对暂存清单并从暂存快照重建，保留运行日志忽略规则。

### M2 旧版 MCP 保存、删除、测试全部被拒【已复现】verified

`plugins/qq_agent_adapter/web_page_parts/script_views.py:147,154,238` 发送 `{ action: "save", server: server }` 或 action + id；`plugins/qq_agent_adapter/web_routes_mcp.py:203–229,254,270,282` 执行 `_check_expected(payload, existing)`。已登录写面 TestClient 直接提交这三种旧请求，均 422 `mcp_expected_exists_required`，在网络测试前即失败。`tests/test_mcp_web.py:69–90` 的助手补齐字段，掩盖客户端缺口。建议从打开编辑器时的快照传 expected_exists 和 expected_rev，两段确认复用；新增用 false/null，保留后端校验。

### M3 旧版定时任务编辑框不再回填正文【已复现】verified

`plugins/qq_agent_adapter/cron_web.py:506–549` 和 `agentcore/scheduler/jobs.py:147` 精简列表；`plugins/qq_agent_adapter/web_page_parts/script_automation.py:224,254,266,304–305` 仍使用 `message: hit.message`、`esc(f.message || "")`。实测提醒列表无 message；Node vm 执行原 `openCronForm` 和 `cronFormBody`，对不含正文的自主任务和提醒均输出空 `crMessage`，原样提交会触发必填错误。建议打开时调用鉴权详情接口，失败禁止保存，保留 owner、时区、版本及一次性时间，不恢复列表正文。

### M4 同一版本并发编辑产生两条有效提醒【已复现】verified（内存交错）

`plugins/qq_agent_adapter/cron_web.py:650–680` 在版本检查后先新增，再 `await store.schedule_cancel(item["id"], user_id=None)`，仅异常触发补偿。`agentcore/memory/store.py:1645–1655,2843–2856` 两种实现对已停用记录都返回 False。用 `asyncio.Barrier(2)` 在真实内存 `schedule_add` 前模拟异步等待，同时调用两次 `save_reminder`，传同一个 ID、revision 和不同正文。两次均返回新 ID，启用记录数为 2，可能重复推送。建议按原版本原子替换；取消返回 False 时也要撤销新行、报告冲突，并检查补偿结果。增加并发回归与独立 PG 合约验证。

### M5 beta 一次性提醒改期仍提交旧时间戳【已复现】verified

`web/src/features/automation/cron/CronForm.tsx:160,292,458–478` 日期时间控件只更新 date/time，仍带 `once_at_ms: model.onceAtMs`。`plugins/qq_agent_adapter/cron_web.py:345–367` 对照时间戳校验 cron。实测取 `next_run=2000000000` 的提醒详情，原日期时间预览通过，仅把 11:33 改到 11:34 并保留原时间戳，预览 422「once_at_ms 与日期/时间不一致」。建议未改期时原样保留时间戳，改期时按任务时区重新解析，补跨年和浏览器时区不同的测试。

### M6 BACKLOG 自动计数阻塞 CI【已复现】verified

`BACKLOG.md:5` 仍写 `6477 收集：6352 通过 + 124 跳过`；按 `.github/workflows/ci.yml:212` 执行 `.venv/bin/python scripts/check_review_docs.py --check-stats`，退出码 1，明确报计数漂移。默认套件实测 177 文件、6541 收集、6416 通过、124 跳过、1 xfailed、0 xpassed，收集和通过均比文档多 64。修复并补测试后执行 `scripts/check_review_docs.py --write-stats`，再复查 `--check-stats`。

## 2. 被证伪与存疑

- 旧备份入口并未硬编码无参数下载地址：`web_page_parts/script_backup.py:179` 使用 `data.download_url`，服务端 `web_routes_core.py:261` 已拼入 download_id。跨标签页真实下载仍未验证。
- Nudge 的 target/revision 在 `web_routes_nudge.py:63–69` 为提供时校验，不能由 MCP 失败推断其旧版必然失败。并发交错只在提醒保存层复现，未推断线上发生频率。
- 本地依赖完整时的前端通过记录与 M1 相容；缺失发生在 Git 收录阶段。此前 mock E2E 不能证明真实旧客户端兼容性。

## 3. 测试、文档与未验证面

- verified：`.venv/bin/python -m pytest -q -m 'not pg and not perf' --tb=short`：6541 收集，6414 passed、126 deselected、1 xfailed、202 warnings。临时隔离 pytest 3 个复现实验，使用临时 2FA、配置和内存库；Node 回填实验及干净源码构建见 §1。
- verified：`ruff check .`、`ruff format --check agentcore plugins tests bot.py scripts`（461 文件）、`pyright agentcore`（0 错误）、`git diff --check` 通过；额外 `ruff format --check .` 有 15 个 CI 范围外文件待格式化。`web/` 内 `npm audit --package-lock-only --ignore-scripts` 报 0 vulnerabilities。
- 未验证（unknown）：远端 CI、独立 PG 并发与迁移、真实浏览器连后端的双入口写入及跨标签备份、大文件资源峰值、生产部署。承接上轮飞书真群部署和群命令、QQ 多目标图片回执，均无真机复验，相关路径非本次变更重点，继续记录。未连接生产库。H1 已在本地复现，按 §8.3 阻断。

## 4. 已验证的关键项

非 PG 回归覆盖 `tests/test_web.py` 路由清单、公开页面和 API 鉴权，`test_web_cron_api.py:272,300` 过期确认，`test_web_nudge.py:264` 目标绑定及 `test_web_backup.py:544` 票据错配。`web_routes_core.py:39–53` 根入口指向 `/agent-beta`，旧页面保留目录斜杠，API 保留原前缀。以上通过范围不含本报告列出的旧表单实际请求。

## 5. 与在库报告衔接

| 上轮 | 状态 |
|---|---|
| [飞书群聊评审](REVIEW-fe52b46..workdir.md) | 无 H；按 [修复记录](FIX-feishu-group-chat-20261226.md)，M1、L1、L2 已关闭，L3 有意保留；真机盲区见 §3 |

## 6. 修复优先级

先处理 H1 与 M4，验证同一提醒编辑后参数保留且只有一条生效；同时解决 M1 以恢复可重建性。随后修复 M2、M3、M5，补两套真实客户端与 API 的契约回归。最后刷新 M6 并在干净快照上跑完 CI 同口径门禁。
