# YunBot 工作区增量评审报告（068fc14..workdir）

**评审范围**：本地 `HEAD 068fc14` 上的 4 个未提交文件（无 commit）：`plugins/qq_agent_adapter/web_page.py`、`tests/test_web.py`、`BACKLOG.md`、`docs/operations.md`；diff 共 `+121/-18`。
**评审日期**：2026-12-15
**评审方式**：3 条审查线并行子代理（图表实现 / 图表测试 / 文档与生产更新声称）+ 主代理逐条实证（pytest、ruff、pyright、Node VM 复现、内存变异、文档与实现对照）。
**工作区状态**：不干净（4 modified）。评审全程未修改业务代码、配置或测试；仅新增本报告并更新 `REVIEW-WORKFLOW.md` §9 索引。本地 `main` 落后 `origin/main` 13 个 commit，本轮未 fetch/pull，也不对远端新增提交作结论。

> **修复状态（2026-12-15）**：用户随后要求“全部依次修复”，M1–M4 与 L1–L8 已处置，逐项证据、变异结果与残余风险见 [FIX-workdir-20261215.md](FIX-workdir-20261215.md)。本报告保留评审时点结论，不被后续修复覆盖。

## 0. 结论摘要

| 项 | 结论 |
|---|---|
| 结论 | **需修改后再提交**；无 H 级阻断项 |
| 最高风险 | **M1** 零值被人为抬升，图表把 0 画成正用量，甚至可制造假上升趋势 |
| M | 4 条：零值失真、关键分支假通过、`/update` 测试声称失真、健康失败终态设计不自洽 |
| L | 8 条：双轴归属/无障碍、空右轴留白、右轴标签溢出、非整刻度、停机预算、回滚/CI 措辞、`low` 未定义、备份校验不等于可恢复 |
| 测试 | 全量 pytest：`5246 passed, 90 skipped`；`TestUsageCharts` 3 passed；更新相关 104 + 34 passed；ruff check/format、pyright 全绿 |
| 声称核对 | `docs/operations.md` 的 Compose 项目名说明成立；`BACKLOG.md` 的 `/update` 测试未运行、CI 全量成功、失败均回滚、健康失败可跳过等措辞需收窄 |
| Quality Gate | 无 H；本地无 PG 服务，PG 门控用例由 CI 覆盖；远端 13 个新 commit 与本次未提交改动均未进 CI |

## 1. 已实证的问题

### M1（图表实现，主代理复现）零值人为抬升会扭曲数据

**位置**：`plugins/qq_agent_adapter/web_page.py:1041-1042`

```js
const liftZeroPoint = (s, axis, i) => s.values[i] > 0 ? Y(s.values[i], axis)
  : Math.min(T + ih - 1, Math.max(T + 1, Y(s.values[i], axis) - (n > 1 ? 3 : 8)));
```

**证据【已复现】**：Node VM 直接调用当前 `usageChart`：

- 两天全零序列的圆点 `cy=[153,153]`，而零刻度线是 `y=156`；单点全零为 `cy=148`。
- 数据 `[0.01, 0]` 时圆点为 `cy=[155.64,153]`：真实正数在下方，零值反而被画得更高，形成假的上升趋势。
- `<title>` 仍显示真实值 0，与视觉位置矛盾。

**影响**：用量图会把“无调用”显示为少量用量；混合零值时可读错趋势。注释声称只处理“单点（或全零）”，实现却抬起所有零值点。

**建议**：零值严格使用 `Y(0, axis)`；若担心零值点被网格线遮挡，调整 marker 描边/透明度，不改变坐标。补充全零、单点零值、正负混合的回归断言。

### M2（图表测试，主代理内存变异）双轴生产接线与零值守卫实际未覆盖

**位置**：`tests/test_web.py:861-878`，对照 `plugins/qq_agent_adapter/web_page.py:1277-1279, 1034-1036`

```js
const dual = ctx.usageChart(wideRows, wideTok, true);
// ...
const zero = ctx.usageChart([{ date: "2026-12-01", total: 10, embedding_tokens: 0 }], wideTok.map(s => ({ ...s, values: [0] })));
```

**证据【已复现】**：临时替换内存中的 `web._PAGE` 后调用原测试，以下变异后测试仍通过：

1. 把 `? usageChart(rows, series, true)` 改为 `? usageChart(rows, series)`（禁用页面双轴入口）；
2. 把 `secondaryAxis && secondaryPeak > 0` 改为 `secondaryAxis`（删除零 embedding 守卫）；
3. 把零值抬升量 `(n > 1 ? 3 : 8)` 改为 `0`。

**原因**：新增测试直接调用 `usageChart(..., true)`，绕过页面 `embedChart()` 判断；“零 embedding”用例没有传第三个参数，且两条序列都被设为 `[0]`，因此既没执行 `secondaryAxis` 守卫，也没有验证“主序列有数、embedding 全零”的真实分支。

**影响**：本特性最关键的“有 embedding 数据才双轴”接线可以在未来回归时静默失效，现有测试仍绿。

**建议**：直接测试 `embedChart`（或抽取纯判断函数）的两个分支；零值 fixture 明确使用主序列 `[10]`、embedding `[0]` 并传入 `true`，断言不画右轴且不预留右轴宽度。标签断言按 `text-anchor`/位置绑定左右轴，单点与空数据单独断言。

### M3（文档声称，主代理实跑）`/update` 命令测试“未能运行”的声称不成立

**位置**：`BACKLOG.md:297`

```md
`/update` 命令测试因本机依赖缺失未能运行，不能宣称全量通过。
```

**证据【已复现】**：

```text
.venv/bin/python -m pytest -q tests/test_update_cmd.py
34 passed, 9 warnings in 3.93s
```

同批 `tests/test_self_update.py tests/test_deploy.py tests/test_migrations.py::test_production_registry_is_valid` 为 `104 passed`；更新相关合计 **138 passed**。

**影响**：按仓库 §3“声称管理”，文档声称与实测不符，会低估已有回归覆盖。

**建议**：改为“本次更新相关回归 138 passed；全量 pytest 5246 passed、90 skipped，但本地未跑 CI，不能宣称 CI 通过”。若后续环境确实缺依赖，写明缺失包与失败命令。

### M4（生产更新方案，静态推演）健康失败不能在生产流水中称为“跳过”

**位置**：`BACKLOG.md:307-315`，对照 `scripts/self_update.py:698, 745-756`

```md
增加「协议端已连接 + Web 探活 + DB 可查 + 稳定 30–60s」综合确认后再报成功；
CI 未完成/非成功、脏树冲突、备份失败、健康不达标均跳过并告警。
```

**证据【推演】**：现有 `self_update.main()` 在 `git merge --ff-only`（698）后同步依赖（712）、重启（745），启动校验通过即写 `status=ok`（748-756）。若 runner 在脚本返回后才做 Web/DB/协议端健康检查，代码与依赖已经落地，此时不能再叫“跳过”；否则会把一次实际生效的坏更新报告为 `skipped`，后续无人回滚。

**建议**：把终态明确拆为“提交前跳过”（CI/脏树/备份）与“提交后健康失败”（`failed`/`unhealthy`）。后者必须由更新脚本持有回滚决策，或明确人工恢复责任与告警契约；不能只靠 runner 改写 JSON 状态。

## 1.x L 级（压缩列出，8 条）

| # | 位置 | 问题 | 建议 |
|---|---|---|---|
| L1 | `web_page.py:1076-1080, 1266-1290` | 双轴左右刻度同色、单位相同，图例与 `aria-label="用量趋势"` 都不说明“左轴/右轴 ↔ series”；用户可能把独立缩放后的折线交叉理解为数量关系 | 图例标注轴归属，SVG 补轴标题/可读数据摘要或数据表 |
| L2 | `web_page.py:1027, 1034-1036` | `R` 由原始 `secondaryAxis` 决定，而右轴对象由 `secondaryPeak > 0` 决定。主序列有数、embedding 全零时 `embedChart()` 仍传 `true`，结果不画右轴却预留 38px 右边距【已复现：最后一点 x 从 412 变成 382】 | `R` 改用 `secondary ? 38 : 8`，并补“主序列有数/embedding 全零”用例 |
| L3 | `web_page.py:1052-1054, 569` | 右轴文本从 `x=389` 开始，距右边仅 31px；`usageAxisText(1e9)` 为 `"1000M"`，11px 等宽字体约 33px，且 `.spark{overflow:visible}`，可能溢入列间隙 | 加大右 margin 或使用更短单位（如 `1B`） |
| L4 | `web_page.py:1014-1024` | 新右轴沿用 `usageAxisMax`，峰值 30 时上限 50，五条刻度实际为 `50/37.5/25/12.5/0`，却显示 `50/38/25/13/0`【已复现】 | 选择能被 4 整除的上限，或保留精确刻度文本 |
| L5 | `BACKLOG.md:321-322` | 停机预算仍写“核对是否冲突”；按 `lifecycle.py:48-54, 105, 163, 85`，默认四段串行上限约 `4×30s=120s`，尚未计 MCP/成长/memory 关闭，已大于 unit 的 90s。实际耗时未知，但默认配置冲突是确定的 | 记录为已知冲突；用共享总 deadline 或调大 unit 超时，并给无 deadline 的 closer 限时 |
| L6 | `BACKLOG.md:298-300` | “失败时回滚代码/依赖”过度概括：preflight/CI/fetch/merge 失败只写拒绝/失败；只有依赖/冒烟或重启后启动校验失败走回滚，且账本变化时拒绝自动回滚。“CI 全量成功门禁”也不精确：实现允许 `skipped/neutral`，只要求至少一条 `success` | 按 `self_update.py:363-372, 612-710, 712-769` 精确改写 |
| L7 | `BACKLOG.md:33, 83, 280` | §1 标题已使用“候选项（P0/P1 必要项 + low 方案）”，但顶部图例只定义 P0/P1/P2，未定义 `low` | 补 `low = 低优先级方案/未排期` |
| L8 | `BACKLOG.md:305-306, 327` | 升级前 `backup + verify` 只证明 dump 可读且哈希一致；`db_backup.py:74-87` 明确排除 `schema_migrations` 与统计/原文归档四表，不等于可恢复 | 含迁移的审批演练接隔离库恢复（如 `drill_restore.py`），并注明备份不含统计四表 |

## 2. 被证伪 / 降级的发现

- **无 H 级项**：本轮 diff 未发现可利用注入、越权、隐私泄漏或数据丢失路径。
- **零 embedding 不会画出第二轴**：`secondaryPeak > 0` 守卫本身有效【已复现】；问题是测试没有执行该分支（M2），以及空轴仍预留宽度（L2）。
- **正常双轴坐标计算正确**：峰值 10/100 的示例中，左右轴均按五条刻度映射，series 的 `embedding` 标记与虚线属性接线一致【已复现/静态】。
- **未发现新增 XSS 入口**：日期与 label 经 `esc`，数值由 `Number(...) || 0` 规整，颜色为内部常量【静态】。
- **数组展开无性能风险**：调用链先 `slice(-7/-15)`，最多 15 点 × 2 序列【静态】。
- **Compose 项目名说明成立**：`COMPOSE_PROJECT_NAME` 改变项目/卷命名空间；`docs/operations.md:280-283` 的保留 `agent-demo` 警告与 Compose 语义一致【静态】。
- **“备份 verify 通过”本身为真**：但它只验证 dump 可读/哈希，不证明恢复或迁移兼容；降级为 L8，不夸大为 M。
- **“停机最坏时长未实测”为真**：未知的是生产实际耗时；默认四段 30s 与 90s unit 的静态冲突已可确定，记 L5。
- **“CI 全量成功门禁”不精确**：实现允许 skipped/neutral 且只要求至少一条 success，记 L6。

## 3. 测试与文档状况

### 实跑

| 检查 | 结果 |
|---|---|
| `.venv/bin/python -m pytest -q` | `5246 passed, 90 skipped, 169 warnings in 132.14s` |
| `pytest -q tests/test_web.py::TestUsageCharts` | `3 passed` |
| `pytest -q tests/test_update_cmd.py` | `34 passed` |
| `pytest -q tests/test_self_update.py tests/test_deploy.py tests/test_migrations.py::test_production_registry_is_valid` | `104 passed` |
| `ruff check agentcore plugins tests bot.py scripts` | `All checks passed!` |
| `ruff format --check agentcore plugins tests bot.py scripts` | `369 files already formatted` |
| `.venv/bin/python -m pyright agentcore` | `0 errors, 0 warnings, 0 informations` |
| `git diff --check` | 通过 |
| `python scripts/check_review_docs.py` | 通过 |

### 口径与盲区

- 全量 90 skipped 中包含本地 PG 门控用例（本地未配置 `TEST_DATABASE_URL`）；CI 配置 pgvector 服务，但本轮未提交改动尚未进 CI。
- Node 测试在 `node` 缺失时会 `pytest.skip`；本机 Node 可用且本次未跳过。CI 未显式安装 Node，依赖 runner 预装环境。
- `ruff format --check .` 会把历史 `review/*.md` 代码块纳入检查并报 11 个文件待格式化；CI 实际只检查 `agentcore plugins tests bot.py scripts`，本轮按 CI 口径双绿。
- 本地 `main` 落后 `origin/main` 13 个 commit；本轮只审当前 checkout 的未提交 diff，不据此判断远端最新状态。
- 未验证面：真实浏览器布局（右轴溢出/窄屏）、生产 systemd 实际停机耗时、完整定时更新链路。均为 L 级或方案未实施项，不阻断本轮提交；按 §8.3 记录。

## 4. 已验证为“无问题”的关键项

1. 双轴只在 `secondaryPeak > 0` 时生成右轴刻度，embedding 全零不会画第二条轴【已复现】。
2. 正常数据下左右轴峰值取整、折线/圆点坐标与虚线属性一致【已复现/静态】。
3. 页面空账本守卫（`all.length`）避免把空数组送入图表【静态】。
4. 日期/标签转义与数值规整未新增注入面【静态】。
5. 现有更新脚本的 flock、preflight、CI 门禁、脏树冲突检查、`ff-only`、locked sync、启动校验与迁移账本变化时拒绝回滚均真实存在【静态】。
6. `docs/operations.md` 关于生产 Compose 项目名与卷绑定的警告语义正确【静态】。
7. 测试失败信息改为 `stderr + STDOUT + stdout` 合理，能暴露 Node 仅写 stdout 的失败【静态】。

## 5. 与在库报告的衔接复核

本轮是用户指派的**工作区 diff 评审**，范围不是上一份索引报告的 commit 时间线，因此不作“上轮 H/M 已全部修复”的继承结论。索引中上一份 PR 评审（`REVIEW-pr6-3c00145.md`）不在本轮范围；本轮无 commit、无对应 FIX 产物，也未修改其报告。

## 6. 修复优先级建议

1. **提交前必修**：M1（零值严格贴底）、M2（覆盖 `embedChart` 与零 embedding 真实分支）、M3/M4（更正文档声称与终态设计）。
2. **随图表特性一起修**：L1–L4（轴归属、空轴宽度、标签边界与刻度）。
3. **批量收口**：L5–L8 在 prod 自动化方案定稿前修正；均为文档/方案层，不阻塞本次图表提交，但不得继续保留与实现矛盾的措辞。
