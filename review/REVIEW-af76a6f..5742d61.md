# YunBot 近期 Commit 评审报告

**评审范围**：`af76a6f..5742d615`（21 个 commit，181 个文件，+3203/-647）
**评审日期**：2026-12-06
**评审方式**：5 个并行子代理分线审查（安全与消息边界 / 数据与并发 / 渲染与品牌 / 部署更新与备份 CI / 测试文档与声称）+ 主代理逐条实证（双套件、lint、类型、性能、CI、最小复现）
**工作区状态**：评审开始与均为 `git status --porcelain` 空；本轮仅新增/更新 `review/` 产物

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **无 H**；M7/M8 直接影响旧部署升级后的备份连续性与数据库容器自保护，建议下版前优先修 |
| 各主题 | 安全边界无新增 H；历史预算/异常时间戳、恢复演练自愈校验、渲染坐标/可读性、改名迁移兼容存在 M |
| 测试 | 默认 **4095 passed / 83 skipped**；PG 全新空库 **4193 passed / 9 skipped**；共 110 文件 / 4178 收集 |
| 静态门禁 | ruff check + format 双绿（275 文件）；pyright 0 errors；`uv lock --check` 72 包通过；`import bot` ok；RUN_PERF 9 passed |
| CI | `gh run list` 核实 HEAD `5742d615` 的 CI、ARM64 Verify、Docker Publish 均 success |
| 声称核对 | 1.1.0 主体改名落地；但“升级不要求立即迁移”被备份脚本硬编码路径推翻；tag 后 5 个 commit 未进 CHANGELOG `[未发布]` |
| 门禁（§8.3） | **无 H，不阻断**；建议 M7/M8/M1/M5 在下一次发布前修复复验 |

## 1. 已实证的问题

### M1【已复现】关闭摘要后历史窗口从 20 条扩到 200 条，并绕过 token 预算

**位置**：`agentcore/loop/engine.py:1404-1409`、`:1271-1276`

```python
history = _sanitize_history(
    await self.memory.get_history_window(
        session_id, limit=self.summary_fetch_limit
    )
)
history, _ = _trim_history_by_age(history, self.history_max_age_seconds)
```

**影响**：旧 `get_history()` 默认只取 20 条；新路径复用摘要抓取窗口（默认 200 条），且明确不做 `_trim_history_to_budget`。内存实测：旧路径 20 条，新路径向 LLM 传入 200 条历史，估算约 16800 tokens，超过配置预算 100。主动消息路径同型。可能造成上下文超限、成本与延迟上升。
**建议**：摘要关闭时保留旧 20 条语义，或新增独立的历史条数配置；补“摘要关闭 + >20 条 + 预算”边界测试。

### M2【已复现】超范围有限时间戳仍可在 LLM 调用前崩溃整轮

**位置**：`agentcore/loop/engine.py:1068-1087`

```python
value = float(ts)
...
if math.isfinite(value):
    timestamps.append(value)
...
f"（{tz.fmt_ts(last_ts, '%Y-%m-%d %H:%M')}），与当前消息间隔很久。"
```

**影响**：`math.isfinite(-1e300)` 为真，但 `tz.fmt_ts(-1e300, ...)` 抛 `OverflowError`。实测最新历史 `ts=-1e300` 时 `engine.run()` 在 `llm_calls=0` 的情况下崩溃。PG `timestamptz` 常规范围不会产生该值，但内存存储、损坏 JSONL 或异常迁移数据可触发。
**建议**：同时校验时间戳可表示范围，或在 `fmt_ts` 周围捕获 `OverflowError/OSError/ValueError`；补 `-1e300/+1e300` 回归。

### M3【已复现】恢复演练用备份维度覆盖运行时维度，可误报“自愈 OK”

**位置**：`scripts/drill_restore.py:310-320`

```python
dim = _dim_from_env()
for table in ("facts", VECTOR_TABLE):
    ...
    parsed = _dim_from_format(r_fmt) or _dim_from_format(s_fmt)
    if parsed:
        dim = parsed
```

**影响**：运行时 `EMBEDDING_DIM=2048`、备份为 `vector(1024)` 时，仿真演练输出 `heal_dim=1024` 并退出 0；真实启动按 2048 执行 `repair_schema`，维度不匹配只会记 ERROR，随后向量写入持续失败。演练没有验证“当前代码配置可启动”。
**建议**：保留运行时期望维度，与源库/恢复库显式比较；不一致应判失败。若产品意图仅是备份内部一致性，则应删除 `_dim_from_env()` 并收窄声称。

### M4【已复现】`repair_schema` 的降级/跳过结果被丢弃，演练仍可打印通过

**位置**：`scripts/drill_restore.py:226-238`

```python
result = await migrate(pool, dim=dim)
await repair_schema(pool, dim=dim, allow_destructive=False)
...
expected = str(latest_version())
if str(result.current) != expected:
```

**影响**：`repair_schema()` 返回的 `skipped`、`unique_index_ok`、`vector_migrated` 均未检查。仿真返回 `{"skipped": True, "unique_index_ok": False}` 时，`check_migration_selfheal()` 仍返回 `[]`。唯一索引创建失败或修复被锁跳过时，演练仍报“migrate/repair 自愈 OK”。
**建议**：检查 `skipped is False`、`unique_index_ok is True`；维度不一致单独判失败；HNSW 降级可按启动语义接受但应显式输出。

### M5【已复现】词云坐标混用品牌栏前后坐标系，底部词被二次下移并裁切

**位置**：`agentcore/render/cloud.py:104`、`:174-186`

```python
x, y = pos
...
img.paste(tinted, (x, y), tinted)
boxes.append((x, y, x + w, y + h))
...
img = add_brand_bar(img, pad=PAD)
```

**影响**：`_place()` 按含 40px 品牌栏的最终画布计算边界，但粘贴发生在尚未加品牌栏的 600px 内容图，随后整体再下移 40px。60 词仿真：19 个词放下，2 个最终底边越界，最大底边 644px（画布 640px），文字被直接裁掉。
**建议**：统一坐标系：从开始创建含品牌栏画布，或粘贴时 `y -= BRAND_HEIGHT`；回归测试断言最终实际粘贴/像素边界。

### M6【已复现】内嵌宽表整图缩小到正文宽度，可产生约 5px 字

**位置**：`agentcore/render/text_card.py:243-257`

```python
png = render_table_png(...)
...
if img.width > max_w:
    height = max(1, round(img.height * max_w / img.width))
    img = img.resize((max_w, height), Image.Resampling.LANCZOS)
```

**影响**：12 列、每格 100 个汉字的合法表格独立渲染为 `1596×52`（字号已降至 10px），内嵌后缩为 `788×26`，有效字号约 **4.94px**，手机端无法阅读，且不降级文本或提示。
**建议**：嵌入渲染直接以 `max_w` 约束列宽/字号；最小可读字号仍放不下时减少列、重排或回退原文，不能无下限整图缩放。

### M7【已复现】备份脚本硬编码新路径，旧部署原地升级后定时备份会停止

**位置**：`scripts/backup_usb.sh:18`、`scripts/backup_mirror.sh:20`

```bash
SRC="${SRC:-/home/xiaji/code/yunbot}"
# backup_mirror.sh
SRC="${SRC:-/home/xiaji/code/yunbot/data}"
```

**影响**：`af76a6f` 的旧 systemd unit 只有 `WorkingDirectory=/home/xiaji/code/agent-demo` 与旧路径 `ExecStart`，没有设置 `SRC`。旧目录保留并原地更新后，新脚本仍从不存在的 `/home/xiaji/code/yunbot` 找备份；若迁移目录，旧 unit 又无法执行新脚本。与 CHANGELOG“升级不要求立即迁移”直接冲突。
**建议**：默认路径改为相对脚本定位（USB 取仓库根，mirror 再拼 `/data`），或保留旧路径回退；补“旧 unit 环境 + 新脚本”回归。

### M8【已复现】新模板显式 `PG_CONTAINER` 禁用旧容器自动探测，并削弱自保护

**位置**：`.env.example:100,443`、`agentcore/backup/db_backup.py:118-123`、`agentcore/skills/action_skills.py:319-324`

```python
explicit = (os.getenv("PG_CONTAINER") or "").strip()
if explicit:
    return [explicit]
return ["yunbot-db-1", "agent-demo-db-1"]
```

**影响**：文档建议旧部署保留 `COMPOSE_PROJECT_NAME=agent-demo`，但新模板同时给出 `PG_CONTAINER=yunbot-db-1`。此时备份只探测新容器、找不到旧 `agent-demo-db-1`；`docker_ctrl` 也只保护错误容器名，真正的数据库容器可被放行。常规旧 `.env` 不受影响，但按模板升级会踩中。
**建议**：模板将 `PG_CONTAINER` 改为注释示例以保留自动探测，或文档强制旧项目名同步设置 `PG_CONTAINER=agent-demo-db-1`；补组合配置测试。

### M9【已复现·测试推演】“stdout 阻塞纳入超时”的回归测试仍可被旧实现骗过

**位置**：`tests/test_backup.py:907-958`

```python
def read(self):
    read_started.set()
    release.wait(timeout=5)
    return b""

def wait(self, timeout=None):
    self.waits += 1
    if self.waits == 1:
        raise subprocess.TimeoutExpired(self.cmd, timeout)
```

**影响**：若实现改回“先同步 `proc.stdout.read()`，再 `proc.wait(timeout=600)`”，假 stdout 5 秒后自行返回，测试仍通过；断言只检查 `read_started.is_set()`，没有证明超时先于 stdout 释放。上轮 M7 的真实 Docker stdout 阻塞面仍缺有效回归钉子。
**建议**：让 stdout 在 `wait()` 被调用前无限期阻塞，把 `_restore_sql` 放工作线程并断言 1 秒内超时；或直接断言 `wait()` 必须先于 `read()` 返回。

### M10【已复现】文档仍声称关闭摘要会关闭时间边界、前缀与警示

**位置**：`docs/features-memory-and-kb.md:118,148-149`、`docs/memory-architecture-table.md:136`、`agentcore/loop/engine.py:1058-1059`

```markdown
- `agent.summary_enabled: false` 可整体关闭，行为与旧版完全一致
```

```markdown
`summary_enabled: false` 的旧路径取数不带 ts，故既无警示也无前缀
```

**影响**：与本次修复后的实现、AGENTS、CHANGELOG 和 FIX 记录直接冲突。运维会误以为关闭摘要也会关闭历史年龄裁剪和时间警示。
**建议**：统一为“关闭摘要只停止 token 预算裁剪与摘要；年龄边界、时间前缀和时间线警示仍生效”，并在摘要关闭用例中补前缀/警示断言。

### M11【已复现】`v1.1.0` 之后的 5 个提交没有 `[未发布]` 记录

**位置**：`CHANGELOG.md:6-17`

**影响**：`git log v1.1.0..HEAD` 实有 `04cab1d`、`dcdbe2d`、`ee8544c` 及两个合并提交，包含用户可见的“无分隔行管道表格识别、标题/内嵌样式、键值表压缩”等变更，但顶部没有 `[未发布]` 段。这是上轮 M10/CHANGELOG 漏记问题的同型复发。
**建议**：在 1.1.0 下新增 `[未发布]`，补录上述三项；发布前继续按 `git log <tag>..HEAD` 机械核对。

### M12【推演】scratch 库改名后，旧失败演练保留的生产副本失去清理入口

**位置**：`scripts/scratch_db.py:27,71-72,83`

```python
SCRATCH_DB = "yunbot_scratch"
...
await admin.execute("DROP DATABASE IF EXISTS yunbot_scratch WITH (FORCE)")
```

**影响**：`34b5fd7` 将固定库名从 `agent_demo_scratch` 改为 `yunbot_scratch`。升级前若旧库因演练失败被保留，升级后的 `create/drop --yes` 均不再处理它；该库可能含完整生产数据副本，成为无人清理的孤儿库。当前实例查询两库均不存在，故为迁移风险推演而非现存泄漏。
**建议**：提供显式确认的旧库迁移/清理入口，或检测到旧 scratch 时 fail-loud 提示；不要自动删除。

### L（11 条，压缩列出）

| 编号 | 位置 | 问题与证据 |
|---|---|---|
| L1 | `agentcore/workspace/runner.py:783-790` | `systemd-cgtop --m/--ma` 等 GNU 长选项缩写绕过 `--machine` 拒绝；解析器实测放行，真实命令按 machine 语义尝试加载。只读面，定 L。 |
| L2 | `plugins/qq_agent_adapter/cron_web.py:269,348-350`；`web.py:4641` | 已停用提醒仍展示且无状态，编辑保存固定 `enabled: true`，会重新激活；表单虽提示“保存后立即启用”，列表仍易误触。 |
| L3 | `agentcore/personas/manager.py:111-121` | tombstone 损坏/读取失败按空集合处理，已删除出厂人格可能重启复活；建议区分“不存在”和“记录损坏”。 |
| L4 | `agentcore/render/text_card.py:218-240` | 无分隔行归一化直接 `split("|")`，把转义 `\|` 当列边界，静默错列或整块退回正文。 |
| L5 | `agentcore/render/text_card.py:212-215` | 含数字的双空格散文（如 `版本 2  已发布`）会被误判为纯文本表格，与注释声称相反。 |
| L6 | `.github/workflows/arm64.yml:66-70`；对照 `ci.yml:78-84` | ARM64 未复刻 x86 的覆盖率门禁与 `--check-stats`；若定位为并列门禁应补齐，否则文档明确分工。 |
| L7 | `AGENTS.md:75`；`BACKLOG.md:281` | AGENTS 仍写 110 文件/4169 条，实测为 110/4178；drill 测试仍写 23+1PG，实测 31 条。 |
| L8 | `tests/test_render_branding.py:143-153` | 词云品牌栏测试只检查 `_place()` 返回值和两条普通词，抓不到 M5 的实际粘贴坐标越界。 |
| L9 | `tests/test_self_update.py:93-128` | 期望 argv 从被测 `UNIT_CANDIDATES` 常量生成，删掉新 unit 候选仍可能通过；应直接锁定 `yunbot` 优先顺序。 |
| L10 | `pyproject.toml:39`；`CHANGELOG.md:22` | 1.0.11 声称移除“仅 x86_64”过期描述，但依赖注释仍只提 x86_64。 |
| L11 | `tests/test_file_sender.py:41-69`；`agentcore/skills/file_sender.py:26,275-289` | 测试未桩 `NAPCAT_HTTP_URL`。本机预导出 `.env` 跑 PG 套件时，HTTP 分支返回 failed 而非抛异常，导致 2 个用例失败；CI 等价环境下全绿。属测试环境隔离缺口。 |

**L 批量关闭计划**：建议下一批随修 L1–L5、L7、L10、L11；L6 随 CI 门禁专项，L8/L9 随对应测试加固。无建议长期遗留项。

## 2. 被证伪的发现

- **outbox 拆账后面板看不到悬空账**：证伪；面板已改用只读 `peek_uncertain()`，`recent()` 不再包含 uncertain 是新契约。
- **改名后旧备份不可见**：证伪；默认 tag 同时匹配 `yunbot-*` 与 `agent-demo-*`，prune 也合并计数。
- **pidstat arity 修复重新打开 `-e` RCE**：证伪；独立与带值形态均显式拒绝。
- **出站重打包仍粘段/丢内容**：证伪；换行分隔保留段落边界。
- **cron run challenge 可缺省或换值调用**：证伪；缺省与错误绑定均 400。
- **词云品牌栏导致顶部重叠**：未复现；真实问题是底部二次偏移裁切（M5）。
- **表格内部截断完全静默**：证伪；图内有“仅显示前 100 行”说明，但 `TextCardResult.truncated` 未传播，暂列观测项。
- **旧 systemd unit 导致 `/update` 找不到 PID**：证伪；新旧 unit 均可被归属校验后采信。
- **ARM64 缺少 silk wheel**：证伪；`uv.lock` 含 aarch64 wheel。
- **actionlint 已通过**：存疑；仓库 CI 无 actionlint 步骤，本机未安装，可能为外部手工执行，无法证实或证伪。
- **完整依赖 CVE 复检**：未做；仅确认本 diff 无新增/升级依赖。

## 3. 测试与文档状况

**主代理实跑**：

- `.venv/bin/python -m pytest -q` → **4095 passed / 83 skipped**（99.66s，exit 0）
- 全新空 `yunbot_scratch` + `TEST_DATABASE_URL=... .venv/bin/python -m pytest -q` → **4193 passed / 9 skipped**（105.13s，exit 0）
- `.venv/bin/python -m ruff check ...` + `ruff format --check ...` → **双绿**（275 文件）
- `.venv/bin/pyright agentcore` → **0 errors, 0 warnings**
- `RUN_PERF=1 .venv/bin/python -m pytest tests/test_perf.py -q` → **9 passed**
- `uv lock --check` → **72 packages，通过**
- `.venv/bin/python -c 'import bot'` → **ok**
- `.venv/bin/python scripts/check_review_docs.py --check-stats` → **通过**
- `gh run list` → HEAD `5742d615` 的 **CI / ARM64 Verify / Docker Publish 均 success**
- `git diff --check af76a6f..HEAD` → 通过

**说明**：首次 PG 调用误将 `.env` 整体 source 进测试进程，`NAPCAT_HTTP_URL` 在模块导入前被捕获，造成 2 个环境耦合失败；按 CI 等价方式仅传 `TEST_DATABASE_URL` 重跑后全绿。该操作现象同时登记为 L11。

**文档一致性**：M10/M11/L7/L10 为已确认漂移；M7 与 CHANGELOG“升级不要求立即迁移”直接冲突；M8 与“未显式配置时仍兼容探测旧容器”的模板语义冲突。

**未验证面清单（§8.3）**：

- (a) 真机 QQ 协议端的 `file_id/file_size` 实际形态；上轮 M8 仍按拍板保留，未虚假关闭；
- (b) 生产规模恢复演练；本轮只重建测试库；
- (c) 真浏览器 modal 行为；仅跑 node DOM shim；
- (d) `perf_baseline.py` 的机器负载噪声与专属基准；本轮只跑 RUN_PERF；
- (e) M7 的真实 Docker stdout 阻塞、空表维度与 `repair_schema` 端到端；本轮以 fake-proc/内存仿真为主；
- (f) 人格播种不可写、磁盘满、复制中断的真实故障注入；
- (g) 旧部署原地升级、旧 systemd timer 与备份脚本的真实端到端；M7/M8 为静态与赋值复现；
- (h) 实时 advisory 数据库的完整 72 包 CVE 复检。

**门禁结论**：当前证据下**无 H，按 §8.3 不阻断**。M7/M8 属升级迁移风险，建议下一次发布前修复并补端到端验证；M1/M5 建议同批处理。

## 4. 已验证为「无问题」的关键项

- outbox uncertain 独立文件、只读 peek、按完整快照销账；正常单进程同步调用无交错删账窗口。
- persona 播种/save/tombstone 正常路径采用同目录临时文件与 `os.replace`，临时文件创建即 0600。
- 默认备份 tag 同时覆盖新旧前缀；显式旧 tag/自定义 tag 保持隔离。
- 自更新新旧 unit 候选回退正常；更新锁、回滚基点与 boot marker 判据未被本轮改动破坏。
- 容器双架构构建路径与 ARM64 原生 CI 接线完整；HEAD 三项 CI 均 success。
- pidstat `-e`、pmap rc 写面、SSRF 数字 IP、工具结果围栏等既有安全修复未发现回归。
- 7 个渲染入口均接入共享品牌栏；动态字体回落与超长截断生效。
- 依赖零新增/升级；`uv.lock` 仅项目名与版本变化。

## 5. 与在库报告的衔接复核

| 上轮编号 | 修复状态（本轮复核） |
|---|---|
| M-H1 凭据输出脱敏 | **真修**；restore 超时异常与 URL userinfo/query 密码均处理 |
| M1 `PERSONAS_DIR`/播种失败 | **真修**；目录解析共用，播种失败响亮告警后降级 |
| M2 人格播种 0644 窗口 | **真修**；0600 临时文件 + fsync + replace |
| M3 历史非有限 ts/摘要关闭边界 | **部分修**；非有限值已过滤，但超范围有限值残留 → M2；窗口扩大 → M1 |
| M4 提醒 enabled/trusted | **真修**主路径；停用提醒编辑体验残留 → L2 |
| M5 cron run 两段确认 | **真修**；缺 challenge/错误绑定均 400 |
| M6 outbox uncertain 无界 | **真修**；拆账 + 有界 recent + 完整 peek |
| M7 恢复演练超时/维度 | **部分修**；stdout 并发抽水与空表维度已落，但维度覆盖/repair 结果/测试钉子残留 → M3/M4/M9 |
| M8 默认 OneBot 回声 | **按拍板保留**；仍待真机字段验证 |
| M9 出站围栏/短段上限 | **真修**；重打包保留段落，文档口径统一 |
| M10 CHANGELOG | **当轮真修，tag 后复发** → M11 |
| M11 固定未来日期 | **真修**；lookahead 已相对化 |
| M12 QQ 打码守卫 | **真修**；反引号形态与投毒用例已补 |
| L1–L13 | 主体真修；本轮新 L 为增量新增或测试加固缺口 |

## 6. 修复优先级建议

1. **P0（下版前）**：M7/M8 旧部署备份路径与 PG 容器迁移兼容；M1 摘要关闭历史预算；M5 词云裁切。
2. **P1（同批或紧邻专项）**：M2/M3/M4/M6/M9/M10/M11/M12。
3. **P2（工程化批次）**：L 批 11 条按 §1 的批量关闭计划处理。
