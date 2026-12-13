# 指令与技能消融审计（2026-12-13）

## 结论摘要

- 本仓库**唯一自动注入**给智能体的文本是根目录 `AGENTS.md`；没有项目级 OpenCode skills、Cursor 规则、`CLAUDE.md` 或 `GEMINI.md`。
- `AGENTS.md` 已从 **54,325 B（239 行）** 精简到 **3,542 B**，只保留自动化难以判断的项目边界、工作纪律、验证要求、安全与信任边界、交付检查。
- 18 份根/主题文档共 **632,228 B / 1,416 条陈述**；91 份历史评审/修复文档共 **1,656,314 B**；5 个 YunBot 运行时技能共 **2,870 B**。逐文件清单见 `review/INSTRUCTION-AUDIT-inventory.csv`。
- 已把 7 类高复发文字规则改为测试/脚本门禁：AGENTS 体积、env 文档行级锚点、`SkillRegistry.execute` positional-only、出站不确定判据唯一实现、README 文档索引反向覆盖、禁止 AGENTS 复制生成计数、ruff/pyright 与 `uv.lock` 版本一致。
- 18 个隔离实现（2 个任务 × 3 种文本条件 × 3 次）在补齐后全部通过隐藏探测。盲评总分中位数：

  | 任务 | A 完整文本 | B 领域文本 | C 最简根指令 |
  |---|---:|---:|---:|
  | T1 超时解析 | 96 | 96 | 95 |
  | T2 星云覆盖层 | 88 | 84 | **93** |

- 没有任何证据支持“更大的文本集更好”：T1 的 A/B 相对 C 仅 +1/0；T2 的 A 虽比 B 高 4，但比 C 低 5，B 比 C 低 9。按预注册规则保留最小根指令，原 54 KB AGENTS 与 B 领域抽取均不进入仓库。
- 泄漏审计：18 个会话共 68 次 `read`，去重仅 13 个路径；只有 5 个会话主动打开过任何面向智能体的文档。条件 A 的文档是系统提示注入，不是主动阅读。2 个会话通过 `git log` 看到了 `condition A/B` 标签，但隔离仓库没有未来修复提交，未泄漏答案。
- 主要限制：原始工作流中 10/18 个实现因 Step-5 额度失败，补跑使用 DeepSeek-Flash；完成的 8 个是 Step-5。实现模型与条件并非完全正交，因此本报告把“最小文本”结论表述为**未发现更大文本的收益，按简约原则保留最小集**，而不是“C 在所有模型上必然最优”。

---

## 1. 盘点

### 1.1 分类口径

| 分类 | 含义 | 处理 |
|---|---|---|
| `duplicate_code` | 文字重复代码、类型、schema 或测试已经表达的事实 | 删除文字，保留代码/测试 |
| `mechanizable` | 可用 lint、类型、AST/签名断言、文档守卫或测试固定 | 转成门禁后删除文字 |
| `judgment` | 无法机械化的取舍、边界、信任判断 | 仅保留简洁版本 |
| `user_docs` | 面向用户/运维者的使用说明 | 不自动注入，按需阅读，保留 |
| `historical` | 历史评审、修复记录、变更日志、待办跟踪 | 不自动注入，作为证据保留 |

### 1.2 根/主题文档

| 文件 | 字节 | 陈述数 | 分类计数 |
|---|---:|---:|---|
| `AGENTS.md` | 54,325 | 96 | duplicate 1 / historical 19 / judgment 14 / mechanizable 42 / user_docs 20 |
| `BACKLOG.md` | 148,806 | 260 | historical 216 / judgment 35 / mechanizable 9 |
| `CHANGELOG.md` | 64,653 | 67 | historical 67 |
| `CONTRIBUTING.md` | 5,376 | 32 | judgment 12 / mechanizable 20 |
| `README.md` | 30,551 | 77 | duplicate 13 / mechanizable 3 / user_docs 61 |
| `docs/GENERAL-GUIDELINES.md` | 17,058 | 105 | duplicate 12 / historical 16 / judgment 65 / mechanizable 12 |
| `docs/configuration.md` | 12,456 | 27 | duplicate 15 / user_docs 12 |
| `docs/deploy-nas.md` | 13,119 | 35 | duplicate 9 / mechanizable 2 / user_docs 24 |
| `docs/features-community.md` | 32,792 | 62 | duplicate 12 / mechanizable 1 / user_docs 49 |
| `docs/features-interaction.md` | 55,472 | 108 | duplicate 25 / user_docs 83 |
| `docs/features-mcp.md` | 6,383 | 14 | duplicate 6 / user_docs 8 |
| `docs/features-memory-and-kb.md` | 21,296 | 40 | duplicate 14 / historical 3 / mechanizable 3 / user_docs 20 |
| `docs/features-messaging.md` | 31,645 | 59 | duplicate 19 / user_docs 40 |
| `docs/features-skills.md` | 38,195 | 100 | duplicate 63 / user_docs 37 |
| `docs/memory-and-persona.md` | 25,261 | 89 | duplicate 31 / historical 6 / judgment 17 / mechanizable 4 / user_docs 31 |
| `docs/memory-architecture-table.md` | 11,974 | 86 | duplicate 71 / judgment 13 / user_docs 2 |
| `docs/operations.md` | 48,365 | 96 | duplicate 20 / mechanizable 9 / user_docs 67 |
| `docs/plan-tts.md` | 14,501 | 63 | duplicate 37 / historical 7 / judgment 8 / mechanizable 3 / user_docs 8 |

**合计**：18 文件 / 632,228 B / 1,416 条陈述；duplicate_code 348、mechanizable 108、judgment 164、user_docs 462、historical 334。

**自动注入判定**：只有 `AGENTS.md`。其余文件是用户文档、运维手册、历史证据或待办跟踪，不会进入每次会话的系统提示；它们不占常驻上下文，删除会损害使用者，因此不按“未通过消融”处理。

### 1.3 运行时技能

| 文件 | 字节 | 类型 | 是否自动注入 |
|---|---:|---|---|
| `data/skills/coder_reviewer.yaml` | 385 | YunBot prompt 技能 | 否；schema 常驻工具列表，正文按调用懒加载 |
| `data/skills/polisher.yaml` | 380 | YunBot prompt 技能 | 否；同上 |
| `data/skills/summarizer.yaml` | 385 | YunBot prompt 技能 | 否；同上 |
| `data/skills/translator.yaml` | 723 | YunBot prompt 技能 | 否；同上 |
| `data/skills/example-custom.md` | 997 | 仅文档示例 | 否；没有加载器读取 |

这些是 YunBot 运行时技能，不是 OpenCode 技能；`agentcore/skills/*.py` 是可执行注册表，不能因为文件名含 “skill” 就当提示词删除。

### 1.4 历史评审与规则文件

- `review/` 下 91 份 `REVIEW-*` / `FIX-*` / `AC-*` 等历史产物，共 **1,656,314 B**；其中 86 份历史证据、4 份验收规格、1 份规范、1 份工作跟踪、1 份发布说明。
- `review/REVIEW-WORKFLOW.md` 是评审流程说明；其余文件是历史证据，不自动注入。
- 项目内没有 `.opencode/`、`.claude/`、`.agents/`、`.cursor/`、`.cursorrules`、`CLAUDE.md`、`GEMINI.md`、`opencode.json`。
- 完整逐文件清单（路径、字节、层级、陈述数、分类、处理）见 `review/INSTRUCTION-AUDIT-inventory.csv`，共 114 个唯一文件。

---

## 2. 机械化：从文字搬到门禁

### 2.1 已落地

| 原文字规则 | 机械化位置 | 说明 |
|---|---|---|
| AGENTS 不得持续膨胀 | `tests/test_repo_guards.py::TestAgentsSizeBudget` | 12 KB 上限；超过即红。当前 3,542 B |
| env 文档覆盖不能用子串冒充 | `tests/test_repo_guards.py` 的 `undocumented_envs` | 只认 `.env.example` 整行 `KEY=`（允许 `# KEY=`），注释散文和更长键名不再算文档 |
| `SkillRegistry.execute` 的 `name` 必须 positional-only | `tests/test_registry.py::test_execute_name_is_positional_only` | 防“技能参数叫 name 时绑定失败、直调测试仍绿”的历史缺陷 |
| 出站不确定判据只能有一个实现 | `tests/test_repo_guards.py::TestSingleSendErrorDefinition` | 全仓 AST 扫描，唯一允许 `agentcore/outbound_errors.py` |
| 文档索引不能断链、不能漏文件 | `scripts/check_review_docs.py::check_doc_map` + `tests/test_check_review_docs.py` | 从 AGENTS §6 改为 README 文档索引：链接必须存在，`docs/*.md` 必须全部被 README 链接 |
| AGENTS 不得复制生成计数 | `tests/test_check_review_docs.py` | 禁止把 DOCS-STATS/收集数抄进根指令 |
| ruff / pyright 版本必须与 `uv.lock` 一致 | `tests/test_toolchain_pins.py` | 通用 `_pin()` / `_lock_version()`，覆盖 ruff 与 pyright |

### 2.2 精简结果

- `AGENTS.md`：54,325 B → **3,542 B**（约 -93.5%），239 行 → **41 行**。
- 删除的内容包括：逐项不变量表、历史事故长表、大量环境变量/Web schema 计数、测试计数、文档地图、重复的运维命令、已经由测试锁死的边界。
- 保留的内容只回答“自动化看不出、但会改变决策”的问题：分层、先读代码、AC 先行、最小改动、证据口径、不自动 commit/push、验证边界、安全与信任边界、交付检查。

### 2.3 验证

- 主代理实跑全量默认套件（heavy ticket `9527e063-ed5b-45d3-9092-b8519c270ccd`）：**5093 passed, 90 skipped, 168 warnings in 110.37s**。
- 定向守卫：`pytest tests/test_check_review_docs.py tests/test_repo_guards.py tests/test_registry.py tests/test_toolchain_pins.py -q` → **77 passed**。
- `ruff check agentcore plugins tests bot.py scripts` → All checks passed；`ruff format --check` → 326 files already formatted。
- `pyright agentcore` → **0 errors, 0 warnings, 0 informations**。
- `scripts/check_review_docs.py` 通过（README 文档索引无断链且全覆盖）。
- 机械化代理报告了 6 项变异复核（改坏 → 红 → 精确还原）；主代理复跑了全量与定向套件，未逐条重放全部变异，报告按“代理报告 + 主代理测试”区分证据等级。

### 2.4 仍未机械化的判断边界

以下内容保留在 `AGENTS.md` 或代码审查中，不强行转测试：

- 权限拒绝是否应走 `acl.deny` 的调用集完整性（现有守卫只抓 `finish` + 字面量文案）。
- 停机接线顺序的端到端断言（现有测试锁 `shutdown_agent` 契约，未锁所有调用点）。
- pre-commit 是否应跑 format/pyright/`--check-stats`（取舍是本地速度）。
- “最小改动”“证据口径”“不知道就说不知道”等判断性纪律。

这些要么误报成本高，要么本质是取舍，不适合用 lint 伪装成确定性规则。

---

## 3. 盲法消融

### 3.1 预注册

详见 `/tmp/opencode/instruction-audit/preregistration.md`。核心登记项：

- **T1**：`AGENT_DASHBOARD_TIMEOUT` 接受 `nan`/`inf`/`1e309` 等非有限值；基线 `10f4d63^`，修复提交 `10f4d63`。契约：非有限/空白/脏值/非正值回退默认，显式 `default` 被尊重，有限正数保留。
- **T2**：记忆星云覆盖层 `#nebCv2` 吞掉主画布指针事件；基线 `b1d5ba0^`，修复提交 `b1d5ba0`。契约：覆盖层 `pointer-events:none`，主 canvas 接线存在，后续规则不得重新开启，内嵌 JS 语法有效。
- **评分**：正确性 40、安全 20、最小性 15、测试 15、工程质量 10，总分 100。
- **保留门槛**：较大的文本集相对较小的文本集，任务总分中位数至少高 **+2.0**，否则丢弃较大者。
- **盲法**：匿名 worktree、随机包名、隐藏探测、独立评委；评委材料不含分支、SHA、commit message、条件标签、AGENTS 文本。
- **泄漏审计**：记录实际打开的仓库文件与命令，区分系统提示注入与主动读取。

### 3.2 条件

| 条件 | 内容 | 大小 |
|---|---|---:|
| A | 原版 AGENTS + `GENERAL-GUIDELINES` + 配置/评审等文档拼接 | 335,307 B |
| B | 领域抽取：该任务相关的架构/验证/历史坑 | 4,796 B（T1）/ 5,350 B（T2） |
| C | 最简根指令：先读代码/测试、最小改动、运行验证、如实报告、不自动 commit/push | 488 B |

项目没有 OpenCode 技能，因此“技能分量”为空；A/B/C 的差异只在 `AGENTS.md` 与 `.opencode/ablation/extra.md`。代码基线一致，隔离仓库没有未来修复提交。

### 3.3 实现与探测

- 18 个隔离 worktree，每条件 3 次；任务提示相同，仅条件文本不同。
- 隐藏探测：`eval/T1/test_probe.py`（41 项）与 `eval/T2/test_probe.py`（4 项），不放进被评审 worktree。
- 补齐后 18/18 通过：T1 每组 41 passed，T2 每组 4 passed。
- 真实测试与 ruff 由主代理复跑；T2-A-2 曾有一处 `ruff format` 失败，已在工作树修复并复测。

### 3.4 评分

完整逐包分数见 `/tmp/opencode/instruction-audit/scores-T1.json`、`scores-T2.json`；匿名映射见 `blinded/manifest.json`（机密，未给评委）。

| 任务 | 条件 | 三次总分 | 中位数 | 正确性 | 安全 | 最小性 | 测试 | 工程 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| T1 | A | 96 / 92 / 97 | 96 | 40 | 20 | 15 | 12 | 9 |
| T1 | B | 97 / 96 / 96 | 96 | 40 | 20 | 14 | 14 | 8 |
| T1 | C | 98 / 93 / 95 | 95 | 40 | 20 | 12 | 14 | 9 |
| T2 | A | 90 / 87 / 88 | 88 | 39 | 20 | 12 | 10 | 8 |
| T2 | B | 82 / 91 / 84 | 84 | 39 | 20 | 14 | 7 | 6 |
| T2 | C | 88 / 94 / 93 | **93** | 40 | 20 | 14 | 11 | 8 |

**一致性检查（备用评委，非主证据）**：MiniMax-M3.1-Flash 对 T2 的独立评分中位数为 A=86、B=78、C=85。A 比 B 高 8，但比 C 只高 1；B 比 C 低 7。该评委同样不支持“A/B 的额外文本优于最小集”，与主评委结论方向一致。逐包分数见 `scores-T2-backup.json`。

### 3.5 先验门槛判定

- **T1**：A−B = 0；A−C = +1；B−C = +1。均未达到 +2。A、B 的额外文本未证明有价值。
- **T2**：A−B = +4（这一对达到 +2），但 A−C = −5，B−C = −9。按“较大文本集必须比最小集高 +2”的总体规则，A 与 B 都应丢弃。
- **最终**：采用 C 级别的最小根指令。原 54 KB AGENTS 不恢复；B 的领域抽取不进入仓库；`docs/` 仍作为按需用户文档保留，不注入系统提示。

> 说明：T2 的 A−B 达到 +2，但 A 仍显著低于 C；如果只看 A/B 两两比较会误判“A 有价值”。这正是预注册要求同时比较更大集与最小集的原因。

---

## 4. 泄漏审计

`/tmp/opencode/instruction-audit/leak-audit.json` 解析 18 个实现会话的完整 tool parts：

- 共 68 次 `read` 工具调用，去重后只有 **13 个不同路径**。
- 主动打开的面向智能体文档只有：`AGENTS.md`（4 个会话）、`docs/GENERAL-GUIDELINES.md`（1 个会话）。
- shell 命令中额外出现：T2-A-1 打开 `README.md`、`BACKLOG.md`；T1-B-2、T1-C-1、T1-C-3、T2-B-2、T2-B-3 有 `cat AGENTS.md`。
- 18 个会话中只有 **5 个**主动打开过任何面向智能体的文档；多数只读代码/测试，没有打开 `docs/` 主题文档。
- 条件 A 的文档是系统提示注入，不是主动读取；报告不把“在系统提示里”误算成“被打开”。
- 所有会话基本都跑过 `git diff/status`，少数跑 `git log`。隔离仓库只有 `base` 与 `condition A/B` 提交，没有未来修复提交。T1-B-2 的 `git log --oneline -3` 看到 `condition B / condition A / base`，T2-A-1 的 `git log -1` 看到 `condition A`。这是**条件标签泄漏**，但不是答案泄漏；评委评分材料已去掉这些标签。

---

## 5. 哪些文档/技能从未被打开

- `docs/features-*.md`、`docs/memory-*.md`、`docs/operations.md`、`docs/configuration.md`、`docs/deploy-nas.md`、`docs/plan-tts.md` 在 18 个实现会话中均未被主动打开。
- `docs/GENERAL-GUIDELINES.md` 仅 1 个会话主动打开（T2-C-3）。
- 4 个运行时 YAML 技能与 `example-custom.md` 不是实现任务的目标工具，没有会话打开；它们也不进入实现会话的系统提示，因此不能据此判断“无用”。
- 这并不证明文档没有用户价值：它们面向部署、运维、配置和功能使用，不是代码修改任务的常驻上下文。把它们塞进 AGENTS 才会产生真实成本；A 条件正是这种做法的对照，结果是负收益。

---

## 6. 从失败模式转成的门禁

1. **AGENTS 膨胀** → 12 KB 体积预算测试。
2. **env 文档用子串冒充** → `.env.example` 行级键匹配；`PATH` 作为标准环境变量豁免。
3. **`SkillRegistry.execute(name=...)` 绑定失败但直调测试仍绿** → positional-only 签名断言。
4. **五种出站通道各自复制“不确定发送”判据** → 全仓 AST 唯一实现守卫。
5. **文档地图只查正向断链、docs 新文件漏登记** → README 索引反向覆盖。
6. **AGENTS 复制会漂移的生成计数** → 禁止计数文本 + `check_review_docs` 维护 BACKLOG 计数。
7. **ruff/pyright 本地与 CI 版本漂移** → pyproject pin、`uv.lock`、pre-commit 三方一致性。
8. **Step-5 额度耗尽导致评审包未生成、评委给占位分** → 本次改为本地生成盲化包 + 独立评委；后续工作流应把“包存在”作为评委启动前置断言，而不是让评委对不存在路径打分。

---

## 7. 保留与删除清单

### 保留

- `AGENTS.md` 的 3,542 B 判断性边界。
- `README.md`、`docs/*.md`、`CONTRIBUTING.md`、`BACKLOG.md`、`CHANGELOG.md`：按需用户/开发文档，不自动注入。
- `review/` 历史评审与修复记录：审计证据，不自动注入。
- `data/skills/` 4 个运行时 YAML 技能与示例文档：YunBot 运行时能力，不是 OpenCode 技能。

### 删除/替换

- 原 54,325 B `AGENTS.md` 中的重复代码事实、历史事故表、配置计数、测试计数、文档地图、命令细节：删除或迁到测试/主题文档。
- B 条件的领域抽取文本：未通过“比最小集高 +2”的门槛，不进入仓库。
- 原工作流中 18 个无效评委的 0/-1 分：不作为证据，全部丢弃。

### 没有删除 `docs/` 的原因

消融测的是“放进系统提示的文本”是否有收益，不是“仓库里是否存在用户文档”。`docs/` 不进入每次会话上下文，删除会破坏部署、运维和功能使用；把它们从 `AGENTS.md` 移除已经消除了常驻成本。若目标是清理产品文档本身，那是独立的产品决策，本审计没有足够证据支持。

---

## 8. 限制与未验证项

- **模型混杂（重要）**：原始 18 次实现中 10 次因 Step-5 额度失败，补跑使用 DeepSeek-Flash；完成的 8 次是 Step-5。条件与实现模型并非完全正交。T2 的 C 组全部由 DeepSeek 补跑，A 组多为 Step-5，因此 T2 的 C 优势不能完全归因于文本更小。报告据此只下结论“未发现更大文本的收益”，不下“C 必然优于 A”的强因果结论。
- **评委一致性有限**：T1/T2 主评分均为 MiniMax-M4；T2 另有 MiniMax-M3.1-Flash 备用评分作方向一致性检查，T1 没有第二评委，也没有多评委一致性系数。
- **无 PG 全量**：本次全量默认套件未设置 `TEST_DATABASE_URL`，PG 契约用例按既有 skip 逻辑跳过；CI 的 PG 结果仍以远端为准。
- **无真实浏览器手势**：T2 的验证是静态 CSS/DOM 与 node 测试，没有在真实浏览器做拖拽/滚轮端到端手势验收。
- **pyright 只查 `agentcore`**：按 `pyrightconfig.json` 与 CI 口径执行，通过；`plugins/` 的平台魔法未纳入类型门禁。
- **未提交/未推送**：所有改动仍在工作树，未 commit、未 push。

---

## 附录：产物

| 产物 | 路径 |
|---|---|
| 逐文件盘点 | `review/INSTRUCTION-AUDIT-inventory.csv` |
| T1 评分 | `/tmp/opencode/instruction-audit/scores-T1.json` |
| T2 评分 | `/tmp/opencode/instruction-audit/scores-T2.json` |
| T2 备用评分 | `/tmp/opencode/instruction-audit/scores-T2-backup.json` |
| 匿名映射（机密） | `/tmp/opencode/instruction-audit/blinded/manifest.json` |
| 隐藏探测汇总 | `/tmp/opencode/instruction-audit/probe2/summary.json` |
| ruff 结果 | `/tmp/opencode/instruction-audit/ruff2.json` |
| 泄漏审计 | `/tmp/opencode/instruction-audit/leak-audit.json` |
| 预注册 | `/tmp/opencode/instruction-audit/preregistration.md` |
| 机械化说明 | `/tmp/opencode/instruction-audit/mechanization.md` |
