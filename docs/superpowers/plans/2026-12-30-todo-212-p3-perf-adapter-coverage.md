# #212-P3 PERF 独立化与 adapter 覆盖 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 将 RUN_PERF 基线移出默认测试收集路径，增加定期/手动趋势记录，并补齐 QQ adapter 生产入口的高风险分支覆盖，同时保持 agentcore 80% 覆盖率门禁不变。

**Architecture:** 性能用例迁到 `perf/test_perf.py`，默认 pytest 通过 `testpaths=["tests"]` 不再收集；`scripts/perf_baseline.py` 增加 `--record` 将每轮样本、中位数、环境与 Git 提交追加到本地 JSONL。新增独立 PERF workflow 仅定时/手动触发。adapter 只新增 characterization 测试，不修改生产实现。

**Tech Stack:** Python 3.11+、pytest、pytest-cov、GitHub Actions、JSONL、ruff、pyright。

**Spec:** 本任务 issue #212 的 P3 要求，以及用户 2026-12-30 的补充边界。

## Global Constraints

- 只修改当前 worktree；不切换、修改或清理其他 worktree / 主 checkout。
- 禁止修改 `plugins/agent_runtime/runtime.py`、`plugins/qq_agent_adapter/__init__.py`、`tests/test_mcp_callbacks.py`；这些由 #203 负责。
- 不自动 commit / push；不修改远程 PR 或分支。
- 不读取或打印凭据；不连接、查询或修改生产数据库；测试只用隔离 scratch/test 环境。
- 保持 `--cov-fail-under=80` 不变，不降低门禁、不 omit adapter 来提升数字。
- 新行为遵循 TDD：先写失败测试并确认失败原因，再做最小实现。
- 最终报告包含变更文件、行为变化、实际命令与输出摘要、证据等级、未验证项与风险。

## Review Focus

- 默认 `pytest` 与显式 `pytest perf/test_perf.py` 的收集契约必须同时成立。
- `--record` 在测试失败/无指标时不得写历史；有劣化时仍必须先写历史再返回非零。
- 历史记录必须带 Git 提交、Python/平台/CPU、每轮样本与中位数，且不记录凭据或用户数据。
- PERF workflow 不得触发 PG service，也不得进入 push/PR 默认测试路径。
- adapter 测试须覆盖关闭、成功、登记失败降级与 alert 通知异常隔离，不能只断言 mock 被调用。

---

### Task 1: PERF 独立收集与趋势记录

**Files:**
- Move: `tests/test_perf.py` -> `perf/test_perf.py`
- Modify: `pyproject.toml`
- Modify: `scripts/perf_baseline.py`
- Modify: `tests/test_perf_baseline.py`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: 现有 `parse_metrics`、`median_metrics`、`compare`、`load_baseline`、`save_baseline`。
- Produces: `collect_samples(repeat: int) -> tuple[list[dict[str, float]], str]`、`record_history(...)`、`--record` CLI。

- [x] **Step 1: 写失败测试**
  - `test_default_pytest_does_not_collect_perf_suite`：子进程运行默认 `--collect-only -q`，断言不包含 `perf/test_perf.py`。
  - `test_explicit_perf_path_collects_nine_cases`：子进程运行 `pytest perf/test_perf.py --collect-only -q`，断言收集 9 项。
  - `test_record_writes_samples_metrics_and_environment`：monkeypatch 采样、基线、历史路径与 Git 信息，调用 `main(["--record"])`，断言 JSONL 含 `schema`、`recorded_at`、`commit`、`python`、`platform`、`cpu_count`、`repeat`、`threshold`、`floor_ms`、`samples`、`metrics`、`regressions`、`status`。
  - `test_record_does_not_write_when_metrics_missing`：采样失败时返回 1 且历史文件不存在。
  - `test_record_writes_even_when_regression_detected`：基线 30、当前 90，返回 1 且历史 `status="regression"`。
- [x] **Step 2: 运行测试确认红**
  - `.venv/bin/python -m pytest tests/test_perf_baseline.py -q`
  - 预期新用例因缺少 `perf/test_perf.py`、`--record` 或历史函数而失败。
- [x] **Step 3: 最小实现**
  - 移动性能用例；`pyproject.toml` 增加 `testpaths=["tests"]`。
  - 脚本 `PERF_TEST="perf/test_perf.py"`，保留 `RUN_PERF=1`。
  - 增加 `collect_samples` 并让 `collect_metrics` 复用；增加 `record_history` 与 `--record`。
  - `.gitignore` 增加 `perf/history.jsonl`。
- [x] **Step 4: 运行测试确认绿**
  - `.venv/bin/python -m pytest tests/test_perf_baseline.py -q`
  - `.venv/bin/python -m pytest --collect-only -q`
  - `.venv/bin/python -m pytest perf/test_perf.py --collect-only -q`
- [x] **Step 5: 不提交**

### Task 2: 独立 PERF workflow 与文档

**Files:**
- Create: `.github/workflows/perf.yml`
- Modify: `tests/test_ci_workflows.py`
- Modify: `README.md`
- Modify: `CONTRIBUTING.md`
- Modify: `docs/operations.md`
- Modify: `scripts/perf_baseline.py` docstring

**Interfaces:**
- Consumes: Task 1 的 `python scripts/perf_baseline.py --repeat 3 --record`。
- Produces: 仅 `schedule` / `workflow_dispatch` 的 PERF workflow 与更新后的开发文档。

- [x] **Step 1: 写失败测试**
  - `test_perf_workflow_is_schedule_or_manual_only`：YAML 仅含 `schedule` 与 `workflow_dispatch`，无 `push` / `pull_request`。
  - `test_perf_workflow_records_and_uploads_history`：命令包含 `--repeat 3 --record`，上传步骤 `if: always()` 且 artifact 包含 `perf/history.jsonl`。
  - `test_perf_workflow_has_no_postgres_service`：YAML 不含 `services` / `TEST_DATABASE_URL`。
- [x] **Step 2: 运行测试确认红**
  - `.venv/bin/python -m pytest tests/test_ci_workflows.py -q`
  - 预期因 `.github/workflows/perf.yml` 不存在而失败。
- [x] **Step 3: 最小实现**
  - 新增每周定时 + 手动 workflow，无 PG service；安装 dev 依赖后运行记录命令；`if: always()` 上传历史 artifact。
  - 更新 README / CONTRIBUTING / operations：默认测试不再收集 PERF，显式路径与趋势命令分开说明；清理 CONTRIBUTING 重复条目。
- [x] **Step 4: 运行测试确认绿**
  - `.venv/bin/python -m pytest tests/test_ci_workflows.py -q`
- [x] **Step 5: 不提交**

### Task 3: QQ adapter 生产入口高风险分支覆盖

**Files:**
- Create: `tests/test_qq_adapter_entrypoints.py`

**Interfaces:**
- Consumes: `plugins.qq_agent_adapter` 的 `_build_push`、`_build_nudge`、`_init_group_stats`、`_init_group_archive`。
- Produces: 仅 characterization 测试；不改变生产签名或行为。

- [x] **Step 1: 写测试**
  - `_build_push`：关闭返回 None；有 jobs 时登记并注册 interval；登记异常返回 None；alert 的 notify 成功/异常隔离。
  - `_build_nudge`：无 targets 返回 None；有 targets 即使 disabled 也注册 interval；登记异常返回 None；alert 的 driver 通知异常隔离。
  - `_init_group_stats`：关闭；PG 失败回退内存成功；内存也失败则关闭；collector 为 None 时关闭 store。
  - `_init_group_archive`：关闭；无 DB；init 失败关闭并 aclose；buffer 为 None 时关闭 store。
- [x] **Step 2: 运行测试**
  - `.venv/bin/python -m pytest tests/test_qq_adapter_entrypoints.py -q`
  - 这些是现有生产行为的 characterization 测试，允许首次即通过；不得为凑红修改被 #203 占用的生产文件。
- [x] **Step 3: 如发现真实缺陷**
  - 先记录证据并询问用户；不在本任务修改三个指定文件。
- [x] **Step 4: 不提交**

### Task 4: 同提交三轮前后对照与最终门禁

**Files:**
- No new production files; generate ignored coverage/history artifacts only.

**Interfaces:**
- Consumes: Tasks 1–3 的最终工作树。
- Produces: 最终报告中的实测覆盖率、PERF 三轮样本与差异、风险清单。

- [x] **Step 1: 记录改后 PERF 三轮**
  - `.venv/bin/python scripts/perf_baseline.py --repeat 3 --record`
  - 保存退出码、每轮指标、中位数、相对基线的回归项。
- [x] **Step 2: 运行 adapter/runtime 覆盖率**
  - `.venv/bin/python -m pytest -q --cov=plugins.qq_agent_adapter --cov=plugins.agent_runtime --cov-report=term-missing --cov-fail-under=0 --deselect tests/test_tools.py::TestOpsSkills::test_port_check_reports_listening`
- [x] **Step 3: 运行 agentcore 80% 门禁**
  - `.venv/bin/python -m pytest -q --durations=50 --cov=agentcore --cov-report=term-missing --cov-fail-under=80`
  - 若本机端口用例仍失败，单独报告，不伪造通过。
- [x] **Step 4: 运行静态检查**
  - `.venv/bin/ruff check agentcore plugins tests bot.py scripts perf`
  - `.venv/bin/ruff format --check agentcore plugins tests bot.py scripts perf`
  - `.venv/bin/pyright agentcore`
- [x] **Step 5: 检查 diff 与禁用文件**
  - `git diff --check`
  - `git diff -- plugins/agent_runtime/runtime.py plugins/qq_agent_adapter/__init__.py tests/test_mcp_callbacks.py` 必须为空。
- [x] **Step 6: 提交最终报告**
  - 列出变更文件、行为变化、实际命令与输出摘要、证据等级、未验证项与风险；不 commit/push。
