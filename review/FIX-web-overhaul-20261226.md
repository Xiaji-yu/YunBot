# Web 控制台推送前修复记录（2026-12-26）

对应 [REVIEW-web-overhaul.md](REVIEW-web-overhaul.md)，范围 `refactor/web-overhaul` 工作区。原报告保留复现时的结论。

## 改动与回归

- H1：`plugins/qq_agent_adapter/cron_web.py` 将参数保留意图纳入确认绑定。编辑省略 `params` 时从已核对版本的原行取值，显式 `{}` 清空，对象替换，继续拒绝脱敏占位符。`tests/test_web_cron_api.py` 覆盖三种提交方式。契约见 `docs/web-api-contract.md`。
- M1：`.gitignore` 仅放行 `web/src/features/logs/`。原来漏掉 9 个文件；修后仅复制 `git ls-files --cached --others --exclude-standard web` 收录的文件，复用已安装依赖执行 `npm run build`，产物与工作区逐字节一致。
- M2：`web_page_parts/script_views.py` 给旧版 MCP 新增、编辑、删除和测试补齐存在性和版本；打开编辑框时捕获版本，避免刷新覆盖。
- M3：`web_page_parts/script_automation.py` 按类型和 ID 拉取详情，校验响应、会话和请求顺序，回填正文、时区和版本。M2/M3 的 `tests/test_web.py -k legacy_editor` 用 Node 执行实际脚本及模拟 DOM，两条由失败转为通过。
- M4：`agentcore/memory/store.py` 为 `schedule_add` 增加原行快照条件。内存实现同步检查并替换；PG 在同一事务内锁行、复核、停旧、插新。Web 确认路径使用原子替换，版本冲突返回 409。无版本的旧调用在停用失败时补偿新行。`tests/test_store_contract.py` 验证同快照只有一次成功；复跑原并发屏障场景，得到一次成功、一次 `stale_revision`、一条有效提醒。
- M5：`web/src/features/automation/cron/CronForm.tsx` 与旧版按任务时区回填，改期省略旧毫秒时间；`cron_web.py` 保留完整年份并校验时间一致性。`CronPage.test.tsx` 覆盖 UTC 改期，`tests/test_cron_web.py` 覆盖跨年和停用失败。已同步 `web_page_beta_generated.py`。
- M6：用 `scripts/check_review_docs.py --write-stats` 实测更新 `BACKLOG.md`，再以 `--check-stats` 核对。

## 验证边界

verified：定时任务、存储及接口定向测试（排除 PG）116 passed；另在独立测试容器新建临时库运行 `tests/test_store_contract.py -m pg`，41 passed，已删除临时库。前端 lint、typecheck、Vitest 27 文件 213 条、构建及生成一致性通过。

verified：`npm run test:e2e` 34 passed，使用模拟 API；CI 范围 Ruff check/format、`pyright agentcore`、`git diff --check` 通过。未在生产环境、真实外部 MCP 服务或远端 CI 验证。未提交或推送。
