# YunBot 工作区评审修复记录（068fc14..workdir）

**对应评审**：[REVIEW-workdir-20261215.md](REVIEW-workdir-20261215.md)
**修复日期**：2026-12-15
**用户要求**：“全部依次修复”——处置评审中的 M1–M4、L1–L8。
**工作区**：本地 `main` / `HEAD 068fc14`，未提交；本轮未 fetch/pull，未 commit/push。

## 0. 范围与验收口径

- 代码/测试层：M1、M2、L1–L4 修改 `plugins/qq_agent_adapter/web_page.py` 与 `tests/test_web.py`。
- 文档/方案层：M3、M4、L5–L8 修改 `BACKLOG.md` 的实测声称、终态语义、停机预算、回滚边界与备份恢复口径。评审把这几项定性为方案/文档问题，本轮不实现生产自动更新系统，也不修改生产 unit/lifecycle。
- `docs/operations.md` 的 Compose 项目名警告经复核成立，保留原改动，不再修改。

**验收命令**：

```bash
.venv/bin/python -m pytest -q tests/test_web.py
.venv/bin/python -m pytest -q tests/test_update_cmd.py tests/test_self_update.py tests/test_deploy.py tests/test_migrations.py::test_production_registry_is_valid
.venv/bin/python -m pytest -q
.venv/bin/ruff check plugins/qq_agent_adapter/web_page.py tests/test_web.py
.venv/bin/ruff format --check plugins/qq_agent_adapter/web_page.py tests/test_web.py
.venv/bin/python -m pyright agentcore
.venv/bin/python scripts/check_review_docs.py
git diff --check
```

## 1. 逐项处置

### M1 零值人为抬升失真

**已修**。删除 `liftZeroPoint`，折线与圆点统一使用 `Y(v, axis)`；零值严格落在零刻度线，不再偏移 3px/8px。

**回归断言**：

- `[0.01, 0]` 的零值 `cy === 156`，且高于正数点；
- 两天全零、单点全零的 `cy` 均为 `156`。

### M2 双轴生产接线与零值守卫假通过

**已修**。抽出两个纯函数，让测试覆盖页面真实判断链：

```js
function usageHasSecondaryAxis(series) {
  return series.some(s => s.embedding && s.values.some(v => v > 0));
}
function usageChartForSeries(rows, series) {
  return usageChart(rows, series, usageHasSecondaryAxis(series));
}
```

页面通过 `embedChart = series => usageChartForSeries(rows, series)` 接线；测试断言精确接线字符串，并在 Node VM 中直接调用生产判断函数。零值 fixture 明确使用“主序列有数、embedding 全零”，同时验证显式 `secondaryAxis=true` 与自动判断两条路径：不画右轴、不预留右边距、图例不标左右轴。

### M3 `/update` 测试“未能运行”的声称失真

**已修**。`BACKLOG.md` 改为实测口径：更新相关回归 `138 passed`（`test_update_cmd.py` 34 + self_update/deploy/migration registry 104），并记录本地全量基线；明确“未提交、未进 CI，不能宣称 CI 通过”。

### M4 健康失败被误称为“跳过”

**已修（方案语义）**。`BACKLOG.md` 明确拆分：

- 提交前 CI/脏树/备份失败：`skipped`；
- merge/sync/重启后健康不达标：`failed` / `unhealthy`，由更新脚本决定回滚或明确人工恢复责任，不能报 `skipped`；
- runner 终态枚举补充 `unhealthy`。

本轮只修正方案描述，未实现该 runner/健康门禁。

### L1 双轴归属与无障碍

**已修**。双轴时图例给主序列加“（左轴）”、embedding 加“（右轴）”；SVG `aria-label` 增加左右轴与序列名称映射。单轴时不附加轴标签。

### L2 空右轴仍预留边距

**已修**。`R = secondary ? 48 : 8` 与右轴对象同源；embedding 全零时即使调用方传 `secondaryAxis=true`，也不画右轴、不预留 48px。测试比较显式/自动路径与单轴路径的首末点 x 坐标。

### L3 右轴标签可能溢出

**已修**。右 margin 由 38px 增至 48px，右轴文本起点 `x=379`，距 SVG 右边 41px；测试断言 `420 - rightX >= 40`，为最长刻度文本留出空间。

### L4 非整刻度被四舍五入

**已修**。`usageAxisText` 按 1/1e3/1e6 选单位后用 `toFixed(2)` 保留两位小数，覆盖 `37.5`、`12.5`、`1.25k` 等刻度。

### L5 停机预算与 90s unit 冲突

**已修（方案语义）**。`BACKLOG.md` 将“核对是否冲突”改为“已知冲突”：四段默认 30s deadline 串行上限约 120s，尚未计 MCP/成长/memory，已大于 unit 的 90s；要求落地前共享总 deadline 或调大超时并给无 deadline closer 限时。未修改生产 unit，实际停机时长仍标 `unknown`。

### L6 回滚与 CI 门禁措辞过度概括

**已修（方案语义）**。按 `self_update.py` 静态实现改写：CI 门禁是“至少一个 check success，允许 skipped/neutral”；preflight/CI/fetch/merge 失败只写 refused/failed；仅依赖同步、冒烟或重启后启动校验失败回滚；迁移账本变化时拒绝自动回滚；代码回滚不包含数据库迁移。

### L7 `low` 优先级未定义

**已修**。`BACKLOG.md` 顶部图例补 `low = 低优先级方案/未排期`，H 组标题与 §1 标题口径一致。

### L8 备份 verify 不等于可恢复

**已修（方案语义）**。`BACKLOG.md` 明确：`verify` 只证明 dump 可读且哈希一致；有迁移时须用 `scripts/drill_restore.py` 在隔离库恢复演练；备份按设计排除 `schema_migrations` 与统计/原文归档四表，验收不得写成“全库可恢复”。

## 2. 变异验证

仅在内存中替换 `web._PAGE` 后运行 `tests/test_web.py::TestUsageCharts`，未修改磁盘文件。每组变异均被新测试捕获（exit 1）：

| 变异 | 结果 |
|---|---|
| 页面 `embedChart` 改回直接 `usageChart(rows, series)` | 捕获：接线断言失败 |
| 删除 `secondaryPeak > 0` 守卫 | 捕获：零 embedding 分支失败 |
| 零值 Y 重新减 3px | 捕获：零刻度断言失败 |
| `R` 改回按原始 `secondaryAxis` 决定 | 捕获：首末点 x 断言失败 |
| `usageAxisText` 改回 `Math.round` | 捕获：精确刻度断言失败 |
| 图例去掉左右轴标签 | 捕获：图例断言失败 |
| `usageHasSecondaryAxis` 改回“任意序列有正数” | 捕获：空 embedding 图例/轴判断失败 |

**结果：7/7 捕获。**

## 3. 实跑验证

| 检查 | 结果 |
|---|---|
| `pytest -q tests/test_web.py` | **51 passed** |
| 更新相关回归 | **138 passed**（34 + 104） |
| `pytest -q`（修复前基线） | `5246 passed, 90 skipped, 169 warnings in 132.14s` |
| `pytest -q`（修复后最终复跑） | **5246 passed, 90 skipped, 169 warnings in 114.86s** |
| `ruff check` 两个改动 Python 文件 | All checks passed |
| `ruff format --check` 两个改动 Python 文件 | 2 files already formatted |
| `pyright agentcore` | 0 errors, 0 warnings, 0 informations |
| `check_review_docs.py` | 通过 |
| `git diff --check` | 通过 |

## 4. 未验证与残余风险

- **CI 未跑**：改动未提交，远端 `main` 未 fetch/pull；本地 PG 门控用例仍跳过。
- **真实浏览器布局未验**：右轴文本宽度使用等宽字体估算与几何断言，未做真机截图；窄屏 CSS 由现有测试覆盖结构，不覆盖渲染像素。
- **生产自动更新链路未实施**：M4/L5/L6/L8 是方案与文档修正，不代表 runner、健康门禁、停机改造或恢复演练已经落地。
- **生产停机时长仍 unknown**：只确认默认 deadline 与 unit 超时存在静态冲突。
- 未执行 commit/push；最终是否提交由用户决定。
