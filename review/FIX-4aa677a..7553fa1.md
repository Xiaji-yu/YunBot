# FIX-4aa677a..7553fa1.md

对应评审：[`review/REVIEW-4aa677a..7553fa1.md`](REVIEW-4aa677a..7553fa1.md)。  
工作分支：`main`（本轮修改未提交；未自动 commit/push）。修复日期：2026-12-08。

## 修复总览

- 评审结论：**1H / 7M / 34L**；H1 按发布阻断处理。
- 修复分区：A 安全/技能；B Web/消息元数据；C 转发/RAG；D 自更新/CHANGELOG；E P2 必修与文档；F P2 独立项；G 原显式遗留逐条处置；H 文档与门禁收口。
- 所有修复均配回归测试；关键修复执行“改坏 → 必须红 → 精确还原”的变异复核。还原使用 cp 备份/反向编辑，未使用 `git checkout -- <file>`。
- 最终默认/PG 全量与静态门禁结果见文末「验证」。

## 行为变更清单（从 X 改为 Y）

1. **M-1 群聊搜索**：`search_web` / `search_multi` 的 manifest 从“未声明 guest、被 `install()` 收窄为 private”改为显式 `guest=True`，恢复群聊 schema 可见与执行。
2. **M-4 蒸馏末批**：`scan_limit_reached` 从“末批必须满批”改为“累计扫描达到单批容量即视为已尽力”；末批不满但库已见底时不再逐轮重扫。
3. **M-5 登录限速 IP**：可信代理下从“XFF 第一跳”改为“从右往左剥可信代理，取第一个不可信跳”；非法跳 fail-closed 回 peer；失败桶键数上限 4096。
4. **M-6 `/update` CI 门禁**：新增 `AGENT_UPDATE_SKIP_CI_CHECK=1`（systemd unit `Environment=` 注入，不写入 `.env`）作为显式逃生门；跳过时在 `data/logs/update.log` 留痕。
5. **E3 群上下文 TTL**：`nan` 从 `max(1.0, nan) → 1.0` 改为与 `inf/-inf` 一样回退 `TTL_DEFAULT`，并 WARNING。
6. **E5 时间解析**：`半夜12点` 从中午 12:00 改为次日 00:00；`半夜3点` 保持 03:00；events 的 `夜里/夜间12点` 死分支变为可达。
7. **F4 CI Checks 查询**：从单页默认 30 条改为每页 100 条、最多 20 页；超页数上限 fail-closed。
8. **评审门禁**：`check_review_docs.py` 的“新增命令”判据从扫描整段 diff 改为只扫 `plugins/` 新增行，避免把上下文行里的既有命令误报为新增。
9. **AGENTS 测试计数**：删除手抄计数，改为引用 BACKLOG 的 `DOCS-STATS` 机器块，由 `--check-stats` 实跑核对。

## 首轮 finding 修复

### A 安全/技能（P0）

- **H1 围栏 lookalike 穷举**：`agentcore/safety.py` 删除 13 字符破折号白名单，改为按 `unicodedata.category(ch) == "Pd"` 全类别归一，并显式覆盖数学减号、连字符点、片假名长音符与方框绘图横线族；`agentcore/rag/retriever.py` 复用同一入口。新增 35 组 Pd/非 Pd 对抗样例与 RAG 来源名负例。
- **M-1 群聊搜索恢复**：`agentcore/skills/search.py`、`agentcore/skills/builtin.py` 两处 manifest 补 `guest=True`；新增群聊 schema 可见性与 AST 钉死测试。
- **附带测试隔离修复**：`tests/test_pipeline.py::TestVisionGate::test_unrecognized_value_warns_once_then_off` 补 `boolenv._warned.discard(...)` 复位。该缺陷已在独立 worktree 复现为存量问题，与本轮改动无关。

### B Web / 消息元数据（P1）

- **M-5 登录 IP 与失败桶**：`plugins/qq_agent_adapter/web.py` 新增可信 peer 判定、XFF 从右向左解析、非法跳 fail-closed、`_LOGIN_FAIL_MAX_KEYS=4096` 溢出淘汰；新增可信代理预置 XFF、全可信链、非法跳、键数上限回归。
- **M-2 元数据短字段折叠**：`plugins/qq_agent_adapter/doc_ingest.py::_clean` 与 `pipeline.py::_display_filename/_display_url` 统一折叠 `[-=*_]{2,}`，阻止文件名/URL 在围栏行中携带 `----- … -----` 形态；新增文件名、URL、单连字符不影响回归。

### C 转发 / RAG（P1）

- **M-3 标准 OneBot 转发归属**：`plugins/qq_agent_adapter/media.py` 新增 `_forward_child_group_ids`；顶层 `group_id` 缺失时校验子消息群号，任一不一致即拒绝；私聊预期不把子消息 `user_id` 当归属字段，避免误拒。
- **M-4 蒸馏末批不满**：`agentcore/rag/distill.py` 修正 `scan_limit_reached`，末批不满但累计达到单批容量时继续蒸馏；新增“稀疏库见底必须蒸馏”和“不足一批仍等待”双向回归。

### D 自更新 / CHANGELOG（P1）

- **M-6 `/update` 逃生门**：`plugins/qq_agent_adapter/update_cmd.py` 读取 `AGENT_UPDATE_SKIP_CI_CHECK` 并传 `--skip-ci-check`；`scripts/self_update.py` 区分 gh 缺失与未登录/API 不可达，给出两条处置，跳过门禁写审计日志；`docs/operations.md` 补前置与逃生门说明。
- **M-7 CHANGELOG 勘误**：从 1.2.0“新增”移除 `AGENT_FETCH_ALLOW_RANGES`，改在“变更”记录其默认值从 `198.18.0.0/15` 收紧为空；删除“新增 `/update`”失真描述（该命令已在 1.0.5 发布），保留 1.2.0 新增的 CI/Checks 门禁说明。

### E P2 必修与文档

- **E1 文档清理计数**：`agentcore/docs/store.py::_remove_entry` 返回 bool；`purge_expired` 只在真实删除成功时计数，配额 prune 日志同理。
- **E2 `.part` 防 symlink**：`agentcore/docs/fetch.py` 下载临时文件 `os.open` 增加 `O_NOFOLLOW`；新增预置 symlink 不写穿回归。
- **E3 群上下文 TTL**：`plugins/qq_agent_adapter/group_context.py::_ttl` 拒绝非有限值并回退默认；新增 `inf/-inf/nan/Infinity/bad` 与消息过期回归。
- **E4 loguru 测试卫生**：`tests/test_logging_setup.py` 两用例改为只移除自己登记的 sink；清理后发探针验证旁路 sink 仍存活，避免裸 `logger.remove()` 清全局。
- **E5 半夜时间解析**：`agentcore/scheduler/events.py`、`reminder.py` 补 `半夜` 与 events 的 `夜里/夜间`；新增 12 点/3 点双向断言。
- **E6–E9 文档同步**：`docs/configuration.md` 补 `AGENT_WEB_TRUSTED_PROXIES`；`docs/features-messaging.md` 与 AGENTS 出站投递行补文本/图片/文件/转发/语音三态；CHANGELOG 修正 `.git` 配置覆盖表述；AGENTS 沙箱行更新 `du/wc`、curl/git 边界。
- **新发现：评审门禁误报**：`scripts/check_review_docs.py::check_changelog` 只扫 diff 新增行；`tests/test_check_review_docs.py` 新增上下文行不算新增、新增行仍被捕获双向回归。

### F P2 独立项

- **F1 curl 非法端口**：`agentcore/workspace/runner.py::_curl_domain_rejection` 捕获 `urlsplit().port` 的 `ValueError`，返回明确“端口非法”，不再逃逸成通用执行失败。
- **F2 IDN DNS pin**：`agentcore/docs/fetch.py` 新增 `_pin_key`，`pin` 与 `connect_tcp` 共用 IDNA 归一；新增 IDN、ASCII、未 pin 拒绝回归。
- **F3 drain 语义**：`agentcore/scheduler/__init__.py::drain` docstring 明确 `timeout=0` 为不限时；新增零超时等待在飞任务自然完成且不取消的回归。
- **F4 Checks 翻页**：`scripts/self_update.py::ci_checks_passed` 分页查询，新增 page2 失败与页数上限回归。
- **F5 归档取消恢复**：`tests/test_group_archive.py` 新增切词线程期间取消 flush 的恢复测试，验证批次原样还回且二次 flush 不双写。
- **F6 state 恢复文档**：`docs/features-community.md` 明确 `data/cron/state.json` 损坏时修 JSON，不删除/清空，避免 enabled/trusted 任务下一 tick 全量立即执行。

### G 原显式遗留 17 条

#### G1 沙箱/技能（子代理 1，已完成）

- **Git 守卫键**：实测 `_GIT_HARDENING` 已是正确的 `core.alternatesRefsCommand=`；新增拼写守卫，并把 `gpg.program`、`log.showSignature` 纳入仓库配置拒绝集，spawn 前拦截签名程序执行。
- **`.git` 指针越界**：`_resolve_gitdir` 用 `lstat` 拒 `.git` symlink；`gitdir:` 目标必须 `resolve(strict=True)`、为目录且仍位于工作区；合法内部指针放行。
- **`fs.list` symlink 尺寸**：首轮在 skill 层加 wrapper，主代理复核后要求下沉根因；最终 `WorkspaceFS.list` 用 `lstat()`，symlink 固定 `LINK 0`，不读目标类型/大小；skill 恢复调用 `fs.list`，删除重复 wrapper。
- **calc 字符串化**：`evaluate()` 捕获大整数 `str()` 的 `ValueError`，返回明确“计算结果过大”。
- **tab 伪围栏**：`_normalize_fence_line` 在围栏匹配归一阶段删除 tab；非匹配行的普通 tab 缩进保留。
- **fake-IP 升级告警**：`web_fetch.py` 与 `runner.py` 首次实际拒绝 `198.18.0.0/15` 时各 WARNING 一次，提示 `AGENT_FETCH_ALLOW_RANGES` 与升级影响；显式放行不告警。
- **验证**：相关套件 537 passed；下沉 root cause 后相关套件 392 passed；ruff 双绿；变异 11/11 + 下沉补强 1/1 捕获，cp 还原 SHA-256 一致。

#### G2 消息/运维（子代理 2，已完成）

- **reboot 锁错误语义**：`try_acquire_update_lock()` 仅把 `EAGAIN/EWOULDBLOCK` 视为占用；建目录、打开、ENOSPC、EACCES、EIO 等错误原样抛出。`_update_lock_held()` 遇非占用错误时告警后放行 `/reboot`，并明确记录“无法确认更新锁状态、本次停机窗口无互锁保护”，不再因环境退化关死唯一自愈通道。
- **出站内容日志开关**：转发、群文件、私聊文件与逐块异常只记 `err_type`；私聊文件结果经 `log_text()`；三处 traceback 用 `exc_info=log_content_enabled()`。`AGENT_LOG_CONTENT=1` 仍保留完整诊断。
- **`split_message` 裁边统一**：单段快速路径返回裁边后的 `paras`；纯空白返回 `[]`；缩进与行尾空格不变。
- **不可读备份可观测性**：保持 unreadable fail-closed 保留且不参与 keep 轮转；新增 ERROR 汇总不可读份数/字节、keep 值与“目录只增不减”风险及修复建议；测试证明不可读备份未删、可读旧备份仍正常轮转。
- **发版 tag 流程**：`CONTRIBUTING.md` 明确 release 分支先 PR 合 main，本地 main 快进后创建 annotated tag 并显式 `git push origin v<version>`，移除推不出 main 上 tag 的 `--follow-tags` 指引。
- **验证**：相关完整主题套件 317 passed / 1 skipped；ruff 双绿、git diff --check 通过、pyright 目标文件 0 errors/warnings；变异 9/9 捕获，cp 还原后核心回归 49 passed。

#### G3 LLM/Web

- **recovered 通知模型语义**：provider 路径保留进入请求时的实际服务快照，即使备用与主模型同名也不过滤；legacy 池路径快照 `_last_served`，降到第三候选时恢复通知报第三候选；`recovered` 不再回落到链次模型，快照缺失时 `fallback_model=""`。
- **蒸馏水位重置取舍**：保留现有重扫行为并补注释/文档。仅凭“旧水位 > latest”无法区分消息库重建与旧消息仍保留；直接停更会让重建库永久不再蒸馏。回归锁定 WARNING、旧历史重新进入 prompt、旧来源不被删除。
- **历史 tool content 契约**：字符串原样；合法文本 content-block 数组按文本块换行拼接；dict、标量、混合非法数组整条工具响应丢弃，并同步过滤对应 `assistant.tool_calls`，避免孤儿调用与历史预算绕过。
- **单 provider 空备用覆盖**：补文档与回归，明确单 provider 链不能把链首冒充备用；变异为 `chain[0].model` 后测试失败。
- **Web 动态 onclick**：设置项与 provider/search 动态动作改 `data-*` + 事件委托，动态 ID 一律 `esc()`；Node 用例注入单双引号与 `<img onerror>`，验证无原始载荷/动态 inline handler。
- **部署占位识别**：`is_placeholder` 新增大小写不敏感 `CHANGE_ME`、`<...>`；裸域名补 network-path 前缀后按 hostname 判断，支持子域与端口路径。

### H 文档与计数

- `AGENTS.md` 全量套件计数改为引用 BACKLOG `DOCS-STATS`，不再手抄；新增守卫测试并完成变异复核。

## 变异复核

| 批次 | 覆盖 | 结果 |
|---|---|---|
| A | H1 旧白名单、去方框族、两处 guest 移除 | 4 组均红，逐字节还原 |
| B | XFF 第一跳、非法跳不 fail-closed、去键上限、元数据不折叠 | 6/6 红，逐字节还原 |
| C | 蒸馏旧条件、短正文一律蒸馏、转发子消息校验移除/伪造 | 5/5 红，逐字节还原 |
| D | 去 env 门控、旧错误文案、去审计留痕 | 3/3 红，逐字节还原 |
| E code | purge 计数、O_NOFOLLOW、TTL、loguru 清理、时间解析 | 7/7 红，逐字节还原 |
| E 门禁 | 整段 diff 扫描、完全不扫新增行 | 2/2 红，逐字节还原 |
| AGENTS 计数 | 改回旧手抄计数 | 1/1 红，反向编辑还原 |
| F | curl try/except、IDN key、drain 零超时、Checks 翻页、取消恢复 | 5/5 红，逐字节还原 |
| G3 | recovered 回落/同名过滤、水位重置/WARNING、tool content 形状、单 provider 备用、Web 委托、占位识别 | 13/13 红，cp 还原一致 |
| G1 | Git 守卫、gitdir、fs.list、calc、tab、fake-IP；lstat 下沉补强 | 11/11 + 1/1 红，cp 还原 SHA-256 一致 |
| G2 | reboot 锁、日志正文开关、split 裁边、unreadable 汇总、tag 流程 | 9/9 红，还原后核心回归 49 passed |

## 验证

- A–F 各批相关子集均实跑通过；F 批子集 **390 passed / 7 skipped**。
- E 批收尾相关子集 **420 passed**；`scripts/check_review_docs.py` 结构自检通过。
- G1 相关套件 **392 passed**；G2 主代理复跑 **317 passed / 1 skipped**；G3 主代理复跑 **801 passed**。
- `pyright agentcore`：**0 errors / 0 warnings / 0 informations**。
- `ruff check` 全仓通过；`ruff format --check` 在 F 批修复 3 个遗留格式问题后 **286 files already formatted**。
- 默认全量：**4672 passed / 90 skipped / 169 warnings**（109.42s）。
- PG 全新空库：**4778 passed / 9 skipped / 169 warnings**（113.05s）；验证后已删除 `yunbot_scratch`。
- RUN_PERF：**9 passed**；单独 perf_baseline：**无劣化**（split_message 1.08x；此前与全量并发的 2.36x 为无效竞争结果）。
- ruff check：通过；ruff format --check：**286 files already formatted**；pyright agentcore：**0 errors / 0 warnings / 0 informations**。
- uv lock --check：**73 packages**；import bot：**ok**；check_review_docs 结构自检：通过。

## 遗留 / 未验证面

- 真实 LLM 对围栏形状与行中标记的服从程度未做在线模型实验；本轮验证的是载荷进入越权位置被阻断。
- 真实 OneBot/NapCat `get_forward_msg` 响应字段形态未联调；实现按标准顶层仅 `messages` 的形态补子消息校验。
- 真实 gh 不可达/国内网络下的 `/update` 端到端未执行；M-6 为内存仿真与命令级回归。
- `reminder.py` 既有 `"夜里": 12` 映射导致“夜里3点”仍为 15:00；这是本轮报告范围外的既有偏差，未静默改动，留待后续专项。
- 蒸馏水位重置仍选择“重扫并提示清理重复 source”，而非直接停更；该取舍已补文档与回归锁定。
- G3 未做真实浏览器、OneBot、LLM E2E，也未使用真实 PG JSONB list 历史行；相关行为由单元/Node 回归覆盖。
