# FIX-af76a6f..5742d61.md

对应评审：[`review/REVIEW-af76a6f..5742d61.md`](REVIEW-af76a6f..5742d61.md)。
分支：`fix/review-af76a6f-5742d61`。修复日期：2026-12-06。

## 修复总览

- **M×12 全部修复**：M1–M12。
- **L×11 全部修复**：L1–L11。
- 无遗留代码项；真机 QQ 回声、真实浏览器、生产规模恢复演练等环境面仍按评审报告保留为未验证项。
- 未提交、未推送。

## 逐项修复

### M1 摘要关闭历史窗口扩大

- `agentcore/loop/engine.py` 新增 `_SUMMARY_DISABLED_HISTORY_LIMIT=20`；普通与主动消息路径在 `summary_enabled=false` 时均按旧 20 条窗口取数，不再复用 `summary_fetch_limit=200`。
- `tests/test_engine.py` 新增 200 条历史边界用例，锁住 prompt 中仅 20 条历史。

### M2 超范围有限时间戳崩轮

- `_stale_history_block()` 在收集时间戳时先用 `tz.fmt_ts()` 验证可格式化，`OverflowError/OSError/ValueError` 按缺失时间戳跳过。
- 新增 `-1e300` 回归；既有 `-inf` 用例继续通过。

### M3 恢复演练维度覆盖运行时

- `scripts/drill_restore.py` 不再用备份维度覆盖 `EMBEDDING_DIM`；源库/恢复库维度与运行时期望不一致时登记失败并跳过自愈。
- 新增运行时 2048、备份 1024 的失败回归。

### M4 恢复演练忽略 repair 结果

- `check_migration_selfheal()` 检查 `repair_schema()` 的 `skipped`、`unique_index_ok`、`vector_migrated`；跳过、唯一索引缺失或意外破坏性迁移均判失败。
- 新增 repair 降级/跳过回归。

### M5 词云底部裁字

- `agentcore/render/cloud.py` 粘贴词层前扣除 `BRAND_HEIGHT`，统一最终画布坐标系。
- `tests/test_render_branding.py` 用确定性词层与底边坐标做像素断言，替换原只检查 `_place()` 的弱用例。

### M6 内嵌宽表字号不可读

- `agentcore/render/table.py::render_table_png()` 新增 `max_width`，字号自适应与列宽收敛直接使用目标宽度。
- `agentcore/render/text_card.py::_table_image()` 传 `max_width=max_w` 并移除整图二次缩放。
- 新增 12 列宽表回归：嵌入后宽度 ≤ 正文宽度且高度保持最小可读字号对应的约 52px。

### M7 备份脚本硬编码新路径

- `scripts/backup_usb.sh`、`backup_mirror.sh` 默认 `SRC` 改为相对 `BASH_SOURCE` 的脚本目录解析。
- `tests/test_rename_compat.py` 锁住相对路径表达式并禁止硬编码 `/home/xiaji/code/yunbot`。

### M8 PG_CONTAINER 迁移冲突

- `.env.example` 改为 `PG_CONTAINER=` 空值，保留新旧容器自动探测；文档与 CHANGELOG 同步。
- `agentcore/skills/action_skills.py::docker_ctrl()` 除显式配置外，始终保护 `yunbot-db-1` 与 `agent-demo-db-1` 两个已知默认名。
- 新增模板空值与“显式写错但旧数据库容器仍受保护”回归。

### M9 stdout 超时回归测试假阳性

- `tests/test_backup.py::test_timeout_covers_blocked_stdout` 改为 stdout 无限期阻塞 + 工作线程 2 秒限时断言；旧同步读取实现会留活线程并失败。
- 实现仍保持 reader 线程先启动、`proc.wait(timeout=600)` 可达。

### M10 summary_enabled 文档失真

- `docs/features-memory-and-kb.md`、`docs/memory-architecture-table.md` 与 `engine.py` docstring 统一为：关闭摘要只停止 token 预算裁剪与摘要，年龄边界、时间前缀、时间线警示仍生效。
- 新增摘要关闭时的前缀与时间线警示回归。

### M11 CHANGELOG 漏记

- `CHANGELOG.md` 新增 `[未发布]`，补录 tag 后表格对齐/样式/压缩及本轮全部用户可见修复。

### M12 scratch 改名孤儿库

- `scripts/scratch_db.py` 新增 `drop --legacy --yes`，显式清理 `agent_demo_scratch`；不自动删除。
- 新增字面量 DDL 与显式确认回归。

### L1 cgtop 长选项缩写

- `agentcore/workspace/runner.py` 拒绝 `--machine` 的所有唯一长选项缩写；补 `--m/--ma/--mac/--machi` 负例。

### L2 停用提醒编辑后重新激活

- `plugins/qq_agent_adapter/cron_web.py::list_all()` 只读启用态提醒；已停用/已执行完记录不再进入编辑列表。
- 假 store 新增 include_disabled 行为锁。

### L3 tombstone 损坏 fail-open

- `_read_tombstones()` 对读取失败/非列表记录抛 `OSError`；播种与保存在写文件前失败，不再静默按空集合处理。
- 新增损坏 tombstone 阻断播种与保存回归。

### L4 转义管道误拆列

- `agentcore/render/table.py` 新增转义感知 `split_pipe_cells()`，`_parse_rows()` 与文字卡片归一化共用。
- 新增 `\|` 不拆列、无分隔行表格仍正确归一化回归。

### L5 含数字散文误判表格

- 两行纯文本表格仅在“无数字表头 + 数值行”时接受；`版本 2  已发布` 等散文不再误判。
- 新增正负两例。

### L6 ARM64 门禁缺口

- `.github/workflows/arm64.yml` 补齐 `--cov-fail-under=80` 与 `check_review_docs.py --check-stats`。

### L7 文档计数漂移

- `AGENTS.md` 更新为 110 文件 / 4191 收集；`BACKLOG.md` drill 计数更新为 32+1PG，并由 `check_review_docs.py --write-stats` 重写头部统计块。

### L8 词云品牌栏弱测试

- 随 M5 替换为实际最终像素边界断言。

### L9 自更新 unit 顺序弱测试

- `tests/test_self_update.py` 直接锁定 `UNIT_CANDIDATES == ("yunbot", "agent-demo")`，不再从被测常量生成期望。

### L10 pyproject 架构注释过期

- `pyproject.toml` 改为 Linux x86_64/aarch64 与 macOS arm64 多架构 wheel 描述。

### L11 文件发送测试环境隔离

- `tests/test_file_sender.py` 增加 autouse fixture，将 `NAPCAT_HTTP_URL` 清空；真实 HTTP 分支用例仍可显式覆盖。
- 用本地假 HTTP 端点复现：移除 fixture 时 2 用例失败，恢复后通过。

## 变异复核

共 18 处临时改坏，全部按预期变红后精确还原：

1. M1：20→200，窗口用例红。
2. M2：移除时间戳可格式化校验，极端 ts 用例红。
3. M3：恢复备份维度覆盖，维度不一致用例红。
4. M4：跳过 repair 结果检查，自愈降级用例红。
5. M5：粘贴坐标不再扣品牌栏，像素用例红。
6. M6：内嵌不传 `max_width`，宽表用例红。
7. M7：USB `SRC` 改回硬编码，迁移守卫红。
8. M8-a：`docker_ctrl` 只保护显式容器，旧容器保护用例红。
9. M8-b：模板启用显式 `PG_CONTAINER`，模板守卫红。
10. M9：恢复同步 `stdout.read()`，超时用例 2 秒后红。
11. M12：legacy drop 指向新库，字面量断言红。
12. L1：cgtop 拒绝回退为 `--mach` 前缀，缩写负例红。
13. L2：提醒列表改回 include_disabled=True，列表用例红。
14. L3：tombstone 损坏回退空集合，播种/保存用例红。
15. L4：管道拆列回退 naive split，转义管道用例红。
16. L5：数字散文判定回退旧条件，负例红。
17. L9：unit 候选顺序反转，顺序断言红。
18. L11：移除 NAPCAT fixture + 假 HTTP failed 端点，2 用例红。

## 验证

- 相关回归套件：**397 passed / 1 failed**（失败为同步发现的旧 kwargs 期望，已更新为 `max_width` 后单测通过）；最终相关文件全绿。
- 默认全量：**4108 passed / 83 skipped**（89.53s，exit 0）。
- PG 全新空库：**4206 passed / 9 skipped**（102.42s，exit 0）。
- `RUN_PERF=1 ... tests/test_perf.py`：**9 passed**。
- ruff check + format：**双绿**（275 文件）。
- `pyright agentcore`：**0 errors, 0 warnings**。
- `uv lock --check`：**72 packages，通过**。
- `import bot`：**ok**。
- `check_review_docs.py --check-stats`：**通过**；`--write-stats` 已更新为 110 文件 / 4191 收集。
- `git diff --check`：通过。

## 遗留 / 未验证面

- 真机 QQ 协议端 `file_id/file_size` 回声形态；上轮 M8 仍按拍板保留。
- 真实浏览器 modal 行为。
- 生产规模恢复演练与真实 Docker stdout 阻塞。
- 人格播种磁盘满/只读/复制中断的真实故障注入。
- 旧部署 systemd timer 的真实端到端升级演练；本轮以脚本相对路径与配置组合测试覆盖。
- ARM64 工作流修改需推送后由 CI 复核；本地未执行 GitHub Runner。
