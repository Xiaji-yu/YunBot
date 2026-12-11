# FIX-web-mobile-full-settings.md

对应评审：（用户指派的功能变更，非评审轮次）——实施计划 `plans/1796951956883-web.md`（Web 移动端优化 + 设置写权限重构）。
分支：`feat/web-mobile-full-settings`（从 `main @ 0cef2f2` 切出）。修复日期：2026-12-11。

## 修复总览

按计划 P1→P5 五批落地，**移动端先落地、写权限作为独立 High 风险批次**：

- **P1 移动端布局**（纯前端，可单独回退）。
- **P2 取消按钮单击即关**（纯前端，可单独回退）。
- **P3 设置全部可写 + 三层护栏 + 凭据只写不回显**（High 风险；回退需同时恢复 spec 的 `writable`/`secret` 语义与测试）。
- **P4 设置页信息架构**（前端 + 少量后端计数）。
- **P5 测试更新、变异复核、文档同步**。
- 未提交、未推送（AGENTS.md 纪律：本仓库推送只在用户明确要求时执行）。

## 逐项修复

### P1 移动端布局（`plugins/qq_agent_adapter/web.py` 的 `_PAGE`）

- `<meta name="viewport">` 加 `viewport-fit=cover`；`.hdr` / `.toast-wrap` / 弹窗头尾改用 `env(safe-area-inset-top|bottom,0px)`（toast 底部 `calc(16px + env(safe-area-inset-bottom,0px))`）。
- ≤640px 下 `.tabs` 改**单行横向滚动吸顶**（`flex-wrap:nowrap` + `overflow-x:auto` + `scroll-snap-type:x proximity` + `-webkit-overflow-scrolling:touch` + 隐藏滚动条 + 右侧渐隐 `.tabs--more`），`.tab` 改 `flex:0 0 auto; min-height:44px; padding:12px 14px; scroll-snap-align:start`；`setView()` 切换后对当前 tab 调 `scrollIntoView({inline:"center", block:"nearest"})`，并新增 `syncTabsHint()`（滚动/缩放时更新渐隐标记）。
- 新增 `decorateTables(root)`：给每个 `.tbl` 外包 `.tbl__wrap`（桌面 `overflow-x:auto`）并按表头给每个 `td` 写 `data-label`；≤640px 走**卡片模式**（`thead` 隐藏、`tr` 改 grid、`td::before{content:attr(data-label)}`、首列作卡片标题、数字列右对齐），>6 列打 `.tbl--wide` 保留横滑兜底。`load()` 在 `doLoad()` 之后统一调用，覆盖全部视图与 5s 轮询。
- 设置行重排：新增 `.wrow__side/.wrow__chips/.wrow__val/.wrow__act`，≤640px `.wrow--set` 改 grid（标签+chips 一行、值单独一行可换行 `overflow-wrap:anywhere`、操作按钮全宽），**删除** `.wrow>span:last-child{align-self:flex-end}`。
- `.cnav` 横向滚动 `nowrap` + `.cbtn{min-height:44px; flex:0 0 auto}`；设置搜索框改 `.ctools__search`（窄屏全宽）。
- ≤640px 输入类（`.inp/.sel/textarea/.mfield__input/.mfield__sel/.grid2 .ta/.grid2 .fld`）统一 `font-size:16px`（防 iOS 聚焦自动放大）；可点目标 ≥44px（`#logoutBtn` 移动端高度 40→44）。
- 弹窗窄屏全屏：`height/max-height:100dvh`、`.modal__hd`/`.modal__ft` 固定、`.modal__bd{flex:1 1 auto; overflow-y:auto}`、footer 按钮全宽（确认弹窗同构）。
- 星云：画布 `min(56dvh,480px)`；详情面板改**可折叠底部区**（`nebSkeleton()` 外包 `.nebsheet` + `.nebsheet__bar`，默认收起，`nebToggleDetail()` 展开/收起；点选点自动展开、关闭详情自动收起）；单指旋转/双指捏合手势与 `tests/nebula_dom_test.js` 行为不变。
- 日志：窄屏 `.logbar` 纵向、`.logpre` 字号 12px（保留 `pre-wrap` + `word-break:break-all`）。

### P2 取消按钮单击即关

- `openModal()` footer 的「取消」从 `closeModalGuarded()` 改为直接 `closeModal()`（内联注释说明口径变化）。
- **删除** `closeModalGuarded()` 与 `cancelArmed`：实测 ESC 处理函数从不调用 guarded（自带内联脏检查、脏状态永不关闭，是 2026-10-31 的显式决策），按计划「`cancelArmed` 若仅剩 ESC 使用则保留，否则清理」取清理分支，**ESC 行为完全不变**（脏检查与 toast 文案原样）。
- `confirmDialog()` 的取消仍为 `closeModal()`；两段 HMAC 值确认、暂存/恢复（`_stashedModal`/`_restoreStashed`/`_modalForceDirty`）未动。
- `tests/modal_dom_test.js`：DOM shim 改为也构造无 id 的 `BUTTON`（否则测的是函数直调而非真实点击）；3a/3b/3c 改「脏状态单击取消立即关闭并丢弃」、5a/5b 改「确认框取消恢复编辑框后，再点取消立即关闭」、新增 9a/9b/9c「脏状态取消单击即关且不留暂存编辑框」；2a/2b/2c（ESC 脏检查）与 1b（点蒙层不关）保留。断言总数 28 → **30**。

### P3 设置全部可写 + 三层护栏 + 凭据只写不回显

- `settings_spec.py`：`EnvSpec` 新增 `risk`/`warning`；模块末尾用 `dataclasses.replace` 把 **213 个 env 全部置 `writable=True`**（历史 `writable=False` 标注保留为痕迹），并按**集中映射表 `_DANGER`** 给 **73 个危险键**打 `risk="danger"` + `warning`（自锁 web / 权限 ACL / 启动与连接 / 结构路径 / 数据保留期 / 日志隐私 / SSRF 白名单 / 备份加密 / 全部 21 个 secret）。顺带修正 `DATABASE_URL` 错位的 description（原文案是知识库子集说明）与 `AGENT_MIGRATE_VECTOR` 被逗号截断的描述，并为 6 个原本只有键名的凭据补 label/description。
- `config_write.py`：`validate_value(key, raw, *, allow_empty=False)`；新增**纯函数护栏**——URL 必须 http/https + netloc（`guard_url_invalid`）、结构路径必须绝对且无 NUL 且最近已存在祖先可创建（`guard_path_invalid`/`guard_path_parent_not_writable`）、CIDR 列表可解析（`guard_cidr_invalid`）、ACL 类 CSV 必须 ASCII 数字（`guard_csv_not_numeric`）、`SUPERUSERS` 拒 `*`（`guard_superusers_wildcard`）与空值（`guard_superusers_empty`）、`AGENT_PERMISSION_LEVEL` 仅 low/medium/high（`guard_permission_level`）、`AGENT_WEB_TOKEN` ≥16 位（`guard_token_too_short`）、bool/int/float 不可清空（`empty_value`）、清除动作仅对 `can_clear()` 键放行（`guard_clear_not_allowed`）。保留原有 `\r\n#"'` 拒绝与写链（备份 → 文本级补丁 → 原子写 → 写后验证 → 失败还原）。
- `config_yaml.py`：6 个原本只读的键（`archive.dir`/`archive.keep_days`/`backup.dir`/`backup.keep`/`backup.cron`/`backup.mirror_dir`）开放，`YamlSpec` 同样加 `risk`/`warning`，路径键走 `guard_path`；空值仅 `backup.mirror_dir` 允许。
- `web.py` 后端：`_env_settings_payload()` **不再 `continue` secret**——213 键全出，secret 行只回键名/label/description/`is_set`，`value` 恒 `None`、`default` 恒 `""`（不回长度/末位/片段）；新增 `_write_warning()`（spec warning + 值相关补充，如 `AGENT_PERMISSION_LEVEL=high` 追加「将开放 run_shell」、legacy 模型键提示已迁移）与 `async _context_guard()`（`AGENT_WEB_ALLOW_CIDRS` 新列表必须含当前请求 IP 否则 400 `guard_current_ip_required`；`DATABASE_URL` 先 `asyncpg.connect(timeout=3)` 测通否则 400 `guard_database_unreachable`）；写路由在**第一段与第二段都跑**护栏，第一段把 `warning` 随 `confirm_token` 返回；secret 的审计只记 key/secret 标记/动作（不记 old/new）；legacy 模型键不再 409，改为可写 + 提示；20 个簇 gate 仍 409 `cluster_disabled:<gate>`。
- 前端：secret 行值显示 `••••••`（已设置）或「（未设置）」；编辑用 password 输入 + 显示/隐藏切换（`toggleSecret()`）+ placeholder「留空表示不修改」；留空提交 = 不写（toast 提示）；`can_clear` 的键提供「清除此值」按钮（`confirmDialog` 二次确认后写空串）；确认弹窗对 secret 只显示「将覆盖/将清除 <KEY> 的现有值」（不显示旧值）并展示后端返回的 `warning` 影响说明。

### P4 设置页信息架构

- 行状态 chips 统一为 **可写 / 待重启 / 危险 / 已迁移**（删除「只读」「SSH」chip 与「一律走 SSH」旧文案）；危险行显示 danger 徽标 + 一行影响说明（`.wrow__warn`，与确认弹窗 `warning` 同源）。
- 顶部「待重启」提示条：本次会话写入过 boot 键（`PENDING_BOOT`）时出现，列出键名并提供重启按钮。
- 搜索支持键名/名称/说明；新增「全部 / 仅已设置 / 仅未设置」过滤（`setSettingFilter`）；簇导航按钮显示「可写 N / 危险 M」（后端 `_clusters_payload` 增 `danger` 计数）；面板 meta 改「N 项 · 可写 W 项 · 危险 D 项」。
- 清理 `settings_spec.py` 里残留的旧口径（`CLUSTERS` 标题/描述的「（只读）」、`group="高级（只读）"`、6 条描述里的「结构路径只读 / 仅走 SSH」）。

### P5 测试与文档

- `tests/test_web.py`：更新 16 处因旧「不可写/键名不出」契约失效的断言；新增 13 条用例——`test_all_env_and_yaml_writable`、`test_secret_rows_expose_name_and_status_not_value`、`test_secret_write_blank_keeps_and_clear_removes`、`test_cidr_guard_requires_current_ip`、`test_superusers_guard_rejects_wildcard_and_empty`、`test_permission_level_guard`、`test_database_url_guard_rejects_unreachable`、`test_dangerous_write_confirm_includes_warning`、`test_cluster_gate_still_blocks_siblings`，以及新 class `TestMobileLayout` 的 4 条（viewport/safe-area、窄屏 tabs 横滑、表格卡片化、设置行重排 + tab 跟随）。
- **首轮全量暴露的 4 条 test_web.py 之外的断言**（P5 起初只 grep 了 `tests/test_web.py`，全量门禁才抓到）已一并更新：`tests/test_config_write.py::test_unknown_key_not_writable`（改用真正不在 schema 的 `NOPE_NOT_IN_SCHEMA`/`AGENT_ENV_FILE`，并新增 `test_credential_key_is_writable_and_guarded`）、`tests/test_config_write.py::test_secret_specs_are_not_writable` → `test_secret_specs_are_writable_but_masked`、`tests/test_config_yaml.py::test_non_writable_path_rejected` → `test_non_schema_path_rejected`、`tests/test_repo_guards.py::test_settings_counts_match_schema`（改为断言新口径「213 env + 36 yaml 全部可写」「危险键（73 个，`settings_spec._DANGER` 集中映射表）」等文档字面量）。
- 文档同步：AGENTS.md（配置行 + Web 总览行）、`docs/features-interaction.md`、`docs/configuration.md`、`docs/operations.md`（新增「Web 设置写面：自锁与 SSH 恢复」）、`README.md`（配置速查/功能索引/运维速查）、`docs/plan-tts.md`（配置表口径）。

## 验证

```bash
.venv/bin/python -m pytest tests/test_web.py -q          # 258 passed
.venv/bin/python -m pytest tests/test_web.py::TestModalJs -q
node tests/modal_dom_test.js /tmp/opencode/page.js       # 30 passed, 0 failed
.venv/bin/python -m pytest -q                            # 全量，见下
.venv/bin/python -m ruff check agentcore plugins tests bot.py scripts
.venv/bin/python -m ruff format --check agentcore plugins tests bot.py scripts
.venv/bin/python -m pyright agentcore
.venv/bin/python scripts/check_review_docs.py
```

实测结果（本机 `.venv`，node 可用）：

| 命令 | 结果 |
|---|---|
| `pytest tests/test_web.py -q` | **258 passed** |
| `node tests/modal_dom_test.js /tmp/opencode/page.js` | **30 passed, 0 failed**（`TestModalJs` 挂载的同一份断言） |
| `pytest -q`（全量默认套件） | **5003 passed, 90 skipped, 168 warnings**（108.16s；首轮 4 failed 已在上面 P5 段修掉，第二次全量 5003 passed / 113.34s 复现一致） |
| `ruff check agentcore plugins tests bot.py scripts` | All checks passed! |
| `ruff format --check …` | 323 files already formatted |
| `pyright agentcore` | 0 errors, 0 warnings |
| `scripts/check_review_docs.py` | `[ok] 索引完整 / 产物均在 review/ / 文档地图无断链` |

（`ruff` 顺带修掉一处 F601：`_DANGER` 里 `POSTGRES_PASSWORD` 重复出现两次且文案不同，删掉靠前那条、**保持当前生效行为不变**，danger 计数仍 73。）

## 变异复核（3 项，全部被抓后反向编辑还原，未用 `git checkout --`）

| 变异 | 改动 | 结果 |
|---|---|---|
| 取消逻辑（P2） | `openModal()` footer 取消改成 `onclick="if (!_modalDirty()) closeModal()"` | `node tests/modal_dom_test.js` **6 条断言失败**（3a/3b/3c/5b/9a/9c），还原后 30 passed |
| secret 脱敏（P3） | `_env_settings_payload()` 的 `if s.secret: item["value"] = None` 改成 `item["value"] = raw` | `test_no_secrets_in_payload` / `test_credentials_and_urls_never_returned` / `test_secret_rows_expose_name_and_status_not_value` **3 条全红**，还原后 3 passed |
| CIDR 护栏（P3） | `_context_guard` 的 `if not any(addr in n for n in nets):` 改成 `if False and not any(...)` | `test_cidr_guard_requires_current_ip` **失败**（拿到 200 need_confirm 而非 400），还原后同子集 15 passed |

## 剩余风险与未验证面

- **手工验收未做（unknown）**：390×844 与 360×640 下逐 tab 的「无页面级横向滚动 / 输入框聚焦不放大 / 主要按钮 ≥44px」只在 CSS 契约层面由 `TestMobileLayout` 锁住，没有真实浏览器或真机验证。
- **自锁风险**：写面现在能改 `AGENT_WEB_ALLOW_CIDRS` / `AGENT_WEB_TOKEN` / `AGENT_WEB_WRITE` / `DATABASE_URL` 与全部结构路径。前置护栏只挡「明显会锁死自己」的写法（CIDR 不含当前 IP、DSN 不可达、token <16 位、`SUPERUSERS` 通配/空），**改坏后只能经 SSH 改回 `.env` 并重启**；`data/backups/config/` 留有 0600 改前备份可对照。恢复路径见 `docs/operations.md`「Web 设置写面：自锁与 SSH 恢复」。
- **既有顺序敏感性（unknown，非本次引入）**：变异复核期间，`test_secret_rows_expose_name_and_status_not_value` 在部分 `-k` 子集里曾以 `FileNotFoundError: .../llm-providers.json`（`agentcore/llm/providers.py::load` 缺失即抛）收场；整文件顺序跑与干净子集跑都绿，未展开追查。
- **回退**：P1/P2 纯前端可单独回退；P3/P4 回退需同时恢复 `settings_spec`/`config_yaml` 的 `writable`/`secret` 语义、护栏与相关测试，否则 `test_schema_covers_env_example_and_invariants` 等会红。
- 未 commit、未 push；`git stash list` 仍有 `stash@{0}: On docs/tts-backlog: BACKLOG: TTS 6.26 线上事故记录（docs/tts-backlog 未提交修改）`（开工前为保证工作区干净而 stash，与本次改动无关）。
