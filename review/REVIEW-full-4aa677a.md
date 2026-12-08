# YunBot 全量代码评审报告

**评审范围**：全量 HEAD `4aa677a`（431 个受版本控制文件，其中 284 个 Python 文件、111 个测试文件；Python 合计 133,558 行）  
**评审日期**：2026-12-07  
**评审方式**：5 线并行子代理初审（deepseek-flash）→ 5 线交叉复核（step-5）→ 主代理逐条实证（默认/PG 双套件、ruff、pyright、RUN_PERF、perf_baseline、最小复现）  
**工作区状态**：评审开始与均为 `git status --porcelain` 空；本轮仅新增/更新 `review/` 产物

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **12 条 H**（含条件性项），涉及沙箱 RCE、SSRF、跨用户提示词注入、备份/文件静默损坏、日志隐私与文档目录越界删除 |
| 各主题 | 安全边界存在新高危；消息/文档链路缺少 ACL 与围栏；记忆/RAG 有跨 turn 重放与永久停更；Web/备份/调度有数据丢失与权限漂移；渲染/群统计有阻塞与隐私问题 |
| 测试 | 默认 **4142 passed / 83 skipped**；PG 全新空库 **4240 passed / 9 skipped**；共 111 文件 / 4225 收集 |
| 静态门禁 | ruff check + format 双绿（286 文件）；pyright 0 errors；RUN_PERF 9 passed；perf_baseline 无劣化；`uv lock --check` 73 包通过；`import bot` ok |
| 依赖 | 锁文件无漂移；OSV 查询 `pypdf 7.3.0` 无已知匹配漏洞；未做完整 73 包 CVE 审计 |
| 门禁（§8.3） | **存在 H，阻断合并/发布**；修复 H 与对应回归前不建议切 release/发布 |

> 证据口径：`【已复现】` 表示主代理或子代理实际运行/仿真得到；`【推演】` 表示静态逻辑链。提示词注入类 H 已验证“载荷进入越权位置/围栏外”，未验证真实 LLM 必然服从。

## 1. 已实证的问题

### 1.1 H 级问题（12 条）

#### H1【已复现】沙箱 `curl` URL globbing 可绕过 IP 字面量 SSRF 校验

**位置**：`agentcore/workspace/runner.py:1015-1038`

```python
candidates = [a for a in args if not a.startswith("-")]
for u in candidates:
    if not u.startswith("https://"): ...
for u in candidates:
    if ip_literal_is_safe(_url_host(u)) is False: ...
```

`https://{127.0.0.1}/` 的 hostname 不是 IP 字面量，校验返回放行；curl 默认展开花括号后直连回环。主代理实测 `check(...) == (True, "")`，curl 实际请求 `127.0.0.1:1`。需 superuser + medium，但属于沙箱 SSRF 边界突破。  
**建议**：强制 `--globoff`，并在参数校验层拒绝 URL 操作数中的 `{}`/`[]`（IPv6 另行解包判定）。

#### H2【已复现】`extract(dest=".git")` 可覆盖 Git 配置并绕过执行守卫，最终 `git diff` 执行任意命令

**位置**：`agentcore/skills/archive_skills.py:99-110`；`agentcore/workspace/runner.py:465,470-490,529-572`

```python
p = (root / rel).resolve()
if p == root or root not in p.parents: ...
if reserved_root(p.relative_to(root)): ...
return p, ""
```

`_resolve_dest` 未复用 fs 的 git 元数据禁写；压缩包条目名合法即可写入 `.git/config`。进一步利用 Git 合法但仓库正则不接受的 `[filter "evil"] # comment`，再以 `core.attributesFile` 指向未被扫描的属性文件，可让白名单 `git diff` 启动 clean filter。主代理在临时 Git 仓库完整复现：守卫返回空串，`git diff` 实际执行 `/bin/sh -c ...`。  
**建议**：`_resolve_dest` 与每个最终 target 复用 `_assert_writable`；用 `git config --null --list` 解析配置并扫描 `core.attributesFile` 指向的文件；必要时禁止在含仓库配置的工作区执行 git。

#### H3【已复现】`send_workspace_file` / `send_markdown_file(path=...)` 静默截断超过 2MB 的文本，二进制/大文件声称不实

**位置**：`agentcore/workspace/fs.py:21,138`；`agentcore/skills/file_sender.py:122,148`；`agentcore/skills/workspace_skills.py:239-241`

```python
_MAX_READ_BYTES = 2 * 1024 * 1024
data = head + f.read(min(size, _MAX_READ_BYTES) - len(head))
...
content = await fs.read(path, max_chars=_SEND_MAX_CHARS)
```

3,145,728 字节文本经同一读取通道只返回 2,097,152 字符，且因 `max_chars=20MB` 不追加截断提示。用户收到不完整文件却无法察觉，属于静默损坏。  
**建议**：文件发送使用独立原始字节读取通道；超限明确拒绝；二进制按 bytes 原样发送；若暂不支持，删除“二进制/大文件也能发”的声称。

#### H4【已复现·边界构造】文档文件名、群名片与 at 名称可跨用户进入 prompt，且位于围栏外

**位置**：`plugins/qq_agent_adapter/doc_ingest.py:48-49,155-158`；`plugins/qq_agent_adapter/pipeline.py:1219-1231`；`agentcore/loop/engine.py:876-884`；`plugins/qq_agent_adapter/media.py:575-578,693-696`

```python
def _clean(text: str, limit: int = 80) -> str:
    return _CONTROL_RE.sub(" ", text or "").strip()[:limit]
...
if notes:
    text = f"{text}\n{chr(10).join(notes)}".strip()
```

群成员可控制文件名/群名片；文档 hint 按群共享并进入其他成员的 user 消息，at 名称进入被提及者的 user 消息，当前提问者群名片还直接进入 system prompt。主代理复现恶意文件名进入共享 hint、恶意名片进入 system prompt；子代理用实际 `pipeline.build_payload` 复现跨用户 payload。模型服从程度为【推演】。  
**建议**：身份锚点与文件名作为显式不可信数据围栏注入；user 文本只保留 `[@QQ:n]`；群名片不要原样拼进 system prompt。

#### H5【已复现】Unicode 零宽字符/全角破折号可绕过围栏 lookalike 清洗

**位置**：`agentcore/safety.py:20,27-37`；`agentcore/rag/retriever.py:61-64`

```python
_FENCE_LOOKALIKE_RE = re.compile(r"^\s*-{5,}.*-{5,}\s*$")
...
line = _HYPHEN_RUN_RE.sub(lambda m: " ".join("-" * len(m.group(0))), line)
```

`\u200b----- 网页内容结束 -----`、`--\u200b--- ...`、全角破折号均未匹配并原样返回。引用、转发、搜索、wiki、SSH、shell、KB 等共用该围栏；`retriever.format_block` 的来源名也未清洗。  
**建议**：匹配前做 Unicode 归一/Cf 过滤/破折号归一；来源名同口径清洗；补零宽、全角、混合形态回归。

#### H6【已复现·函数判定，条件性 H】`fs_read` / `fs_list` 不在不可信工具围栏名单

**位置**：`agentcore/loop/engine.py:107-156,1806-1822`；`agentcore/skills/workspace_skills.py:73-92`

`_result_needs_fence("fs_read") == False`，handler 原样返回工作区文件内容并落库。只有显式配置 `AGENT_GROUP_EXTRA_SKILLS=fs_read` 时群聊可达；默认配置不可达。但该场景下群成员上传的文件可进入持有超管技能的非 trusted 群聊工具循环。  
**建议**：将 `fs_read/fs_list` 纳入围栏与 trusted 豁免名单；补“群文档 → 超管群聊 fs_read → 带围栏”回归。

#### H7【已复现·内存仿真】修复前写入的原始 tool 结果在历史重放时仍不围栏

**位置**：`agentcore/loop/engine.py:201-263,530-563`；`agentcore/memory/store.py:1529-1543`

当前只在 tool 结果写入时围栏；`_sanitize_history` / `_project_history` 不重新识别工具名。主代理构造 legacy `search_web` raw tool 行，下一轮投影仍为原文。生产库是否存在此类历史行未核对。  
**建议**：读路径按前置 `assistant.tool_calls` 的 `tool_call_id → function.name` 补围栏，或做一次性迁移并加版本标记。

#### H8【已复现·JS handler，条件性 H】备份文件名可形成存储型 XSS

**位置**：`plugins/qq_agent_adapter/web.py:2432-2434,4920-4933`；`agentcore/backup/db_backup.py:811-815`

`esc()` 不转义单引号，而文件名被拼进单引号 `onclick`。主代理用 Node VM 执行生成的 handler，`yunbot-a');globalThis.__xss=1;//.gz` 成功注入。利用前提是能写入/改名备份目录；共享 NAS/多用户目录时可窃取 sessionStorage 中的会话 token。  
**建议**：改用 `data-name` + 事件委托；文件名白名单；`esc` 增加单引号转义。

#### H9【已复现·故障注入】`prune_backups` 将瞬时 I/O 错误当损坏并永久删除备份

**位置**：`agentcore/backup/db_backup.py:875-897,955-963`

`verify_backup` 把 NFS/USB/权限/瞬时读错误统一返回 `ok=False`，prune 不区分“已证明损坏”和“暂时不可读”即删除。主代理注入 `OSError("transient NFS read error")`，捕获到删除调用。  
**建议**：校验结果区分 `corrupt` 与 `unreadable/io_error`；只删除可证明损坏的文件；I/O 错误保留并告警。

#### H10【已复现·权限位】日志目录/文件过宽，聊天明文可被同机其他用户读取

**位置**：`agentcore/logging_setup.py:122-129`

代码用默认权限创建目录与 `TimedRotatingFileHandler`，未 chmod。当前工作区实测 `data/logs=0775`、`agent.log=0644`；默认 `AGENT_LOG_CONTENT=1` 时含聊天正文、LLM 输出和技能参数。  
**建议**：目录 0700、文件及轮转文件 0600；覆盖 rollover 新建路径；补权限断言。

#### H11【已复现】文档 sidecar 路径穿越可删除工作区外文件

**位置**：`agentcore/docs/store.py:131-136,159-161,174-179`

`DocEntry.rel_dir/file_name` 从磁盘 JSON 读取后直接参与拼路径。主代理通过 `WorkspaceFS.write` 写入恶意 `.meta.json`（`rel_dir="../../outside"`），`purge_expired()` 成功删除 `doc_root` 外文件。子代理曾降级 L，但主代理证明 fs 写通道可达，升格 H。  
**建议**：`_read_meta` 校验 `rel_dir == _safe_scope(scope)` 与 `file_name == _file_name(...)`；所有读写/unlink 前 `resolve().is_relative_to(doc_root)`；临时文件使用 `O_NOFOLLOW`。

#### H12【已复现】文档下载 DNS rebinding 可绕过 SSRF 校验读取 loopback

**位置**：`agentcore/docs/fetch.py:50-66,80-87,118-127`

`_safe_url` 解析一次，httpx 连接时再次解析，未绑定校验后的地址。主代理用前两次解析返回公网地址、第三次返回 `127.0.0.1` 的仿真，成功从本地 HTTP 服务读取 `INTERNAL-SECRET`。利用前提是攻击者能控制文件 URL host。  
**建议**：解析后固定 IP 连接并保留 Host/SNI，或使用支持 DNS pinning 的 transport；每次重定向重新固定。

### 1.2 M 级问题（37 条）

| 编号 | 位置 | 问题与证据 |
|---|---|---|
| M1 | `agentcore/skills/basic_tools.py:76-108` | `calc` 指数上限只认字面常量；`2**(999*1000*1000*1000)`、`((9**999)**999)**999` 均放行。public 技能可制造大整数，线程超时不能取消底层计算。【已复现·守卫】 |
| M2 | `agentcore/workspace/runner.py:982-984` | `grep` 无 flag 白名单，`-R/--dereference-recursive` 跟随工作区内 symlink 读出工作区外内容；`find -L/-follow`、`wc/du --files0-from` 同型。需预置 symlink。【子代理已复现】 |
| M3 | `agentcore/skills/archive_skills.py:414-437`；`file_sender.py:76-79,266-270` | `pack_zip` 与文件发送缓存按默认 umask 创建 0644；主代理实测 `pack_zip` 输出 0644。缓存无读取方、无 TTL/配额。 |
| M4 | `agentcore/scheduler/jobs.py:225-230`；`cron_web.py:195` | `trusted` 脏字符串失败解析按开启；`"disabled"/"nope"`、`bool("false")` 均为 True，可能静默提升 cron 执行权限。【已复现】 |
| M5 | `plugins/qq_agent_adapter/outbound.py:802-822` | 表格图片确定发送失败时正文被静默丢弃；现有测试只断言前言，未断言表格内容。【子代理已复现】 |
| M6 | `plugins/qq_agent_adapter/outbound.py:252-292` | 长回复硬切在每个 chunk 边界 `.strip()`，压平代码缩进；40 行代码切 16 段，15 段首行缩进丢失。【子代理已复现】 |
| M7 | `matcher.py:144-154,247-255`；`doc_ingest.py:378-416`；`store.py:204-218` | 非白名单群/黑名单用户仍触发文档下载解析；`AGENT_DOC_GROUP_DAILY` 只限制 `doc_read`，ingest 不限；全局 500MB 配额跨 scope 淘汰。【主代理已复现 ACL 绕过】 |
| M8 | `plugins/qq_agent_adapter/doc_ingest.py:34-36,401-416` | 全局 `_INGEST_LOCK` 串行化所有会话下载+抽取；两个独立 0.2s ingest 实测 0.401s，一个慢文件会拖住所有群/私聊。【已复现】 |
| M9 | `plugins/qq_agent_adapter/reboot.py:445-460` | `/reboot` 与 `/update` 互锁的放弃点在停机编排之后；放弃后 scheduler/memory 已关，进程半停且不自愈。【子代理已复现顺序】 |
| M10 | `plugins/qq_agent_adapter/debounce.py:231-247` | 外部取消 `flush_all` 时 shield 立即抛 `CancelledError`，inner runner 继续跑，memory 可能先关闭导致丢消息。【子代理用真实 Debouncer 复现】 |
| M11 | `outbound.py:113-127`；`matcher.py:615-623`；`web.py:124-161` | 数值 env 接受 `nan/inf`：出站可 `sleep(inf)`，回合/防抖可无超时，web session TTL 可永不过期。【子代理已复现】 |
| M12 | `agentcore/docs/fetch.py:175-178` | 非 httpx 异常分支记录 `current[:80]`，签名 URL token 可进日志。【主代理已复现】 |
| M13 | `agentcore/docs/store.py:315-329` | `recent(limit=-1)` 返回除最新外全部，`limit=0` 回落 5；违反“非正 limit → 空结果”不变量。【已复现】 |
| M14 | `agentcore/docs/store.py:280-294` | pages/meta 写失败被吞，`add_entry` 仍返回 `state="ok"`；调用方回执“已登记”但实际不可查，并留下孤儿文件。【已复现】 |
| M15 | `agentcore/docs/quota.py:21-30` | quota 文件损坏/读取失败按空计数 fail-open，可绕过每日限额。【已复现】 |
| M16 | `agentcore/loop/engine.py:1942-1949,2024-2028` | 步数耗尽后的收尾分支漏 `not unattended`，cron 伪用户仍触发成长计数/回顾。【子代理已复现】 |
| M17 | `agentcore/rag/distill.py:223-272`；`memory/store.py:2063-2087` | 最旧一批全为空/tool 或高 `min_chars` 短消息占满 batch 时水位不前进，永久停更；DB 重建后旧水位大于新 id 也永久停更。【子代理已复现】 |
| M18 | `agentcore/rag/distill.py:326-349`；`rag/ingest.py:512-534` | source 先写新水位/sha256、chunk 后写；kill/KeyboardInterrupt 留下“已处理但 0 chunk”，下一轮永久跳过。【子代理已复现】 |
| M19 | `agentcore/personas/growth.py:142-148,210-219` | 成长回顾/确认不检查预算硬闸，后台可继续烧 token；复核将摘要/事实抽取部分降级为同轮附加调用。【读码复核】 |
| M20 | `agentcore/personas/manager.py:41-46,204-230,280-301` | 旧人格文件扫描不执行正文上限；保存原子替换后 tombstone 失败可“报失败但人格已改”。【推演】 |
| M21 | `agentcore/rag/ingest.py:175-186` | 自动切块产物用 `write_text` 默认权限创建，可能 0644 泄漏源文件内容。【推演】 |
| M22 | `agentcore/budget.py:212-224,279-306` | 预算账本无文件锁，多进程各持旧 `_days` 后整份覆盖，静默丢用量。【推演】 |
| M23 | `settings_spec.py:1488-1495`；`web.py:6677-6680`；`nudge.py:637-644` | `AGENT_NUDGE_CONFIG` 默认可写且无路径校验，可覆盖 `.env`、`jobs.json`、`config.yaml`；主代理实测 save 将临时 `.env` 替换为 nudge JSON。 |
| M24 | `scripts/backup_db.py:196-209`；`db_backup.py:407-426` | `.sql.gz` 恢复前快照可能回退 JSONL，失败时无 DDL 可回退；日期文件名同日二次覆盖。【推演】 |
| M25 | `scripts/deploy.py:155-190,619-624` | systemd `--install` 未指定 `--run-as` 时默认 root 运行，放大 superuser/LLM 越权后果。【推演】 |
| M26 | `.github/workflows/docker-publish.yml:20-24,68-74` | 任意分支 `workflow_dispatch` 仍推送 `:latest`，可绕过 main 合并门禁发布供应链内容。【推演】 |
| M27 | `agentcore/scheduler/jobs.py:333-364`；`agent_turn.py:367-374` | `state.json` 损坏/读取失败按 `{}`，所有 enabled cron 立即执行；trusted job 可提前以超管身份运行。【子代理已复现】 |
| M28 | `scheduler/reminder.py:323-356`；`push.py:539-560`；`nudge.py:1732-1800` | 先发送后更新调度状态，DB 更新失败导致下一 tick 重复发送；fake store 实测两次 tick 发送 2 次。【子代理已复现】 |
| M29 | `agentcore/scheduler/cron_admin.py:24-49,209-228` | `/cron add` 预览 `_pending` 无 TTL/容量上限，长期 superuser 操作可无限保留完整任务消息。【子代理已复现】 |
| M30 | `agentcore/backup/db_backup.py:879-897,1003-1006` | checksum sidecar 存在但不可读被降级为 `missing`，恢复仍放行。【子代理已复现】 |
| M31 | `agentcore/groupstats/collector.py:123-147`；`raw.py:363-375` | 空缓冲早退导致保留期清理永不执行，安静群数据可无限超过 35/30 天保留承诺。【子代理已复现】 |
| M32 | `plugins/qq_agent_adapter/stats_route.py:398-434`；`groupstats/store.py:149-152` | 个人周报“最热时段”取群级直方图；“本周”点评缓存只按周起点，后续不更新。【子代理已复现】 |
| M33 | `plugins/qq_agent_adapter/stats_route.py:457-479` | 归档增强同步 jieba，2000×2000 字实测约 47.3s 阻塞事件循环。【子代理已复现】 |
| M34 | `agentcore/render/cloud.py:172`；`outbound.py:813` | `AGENT_LOG_CONTENT=0` 仍被词云 DEBUG 与表格异常 ERROR 绕过，记录词原文/LLM 输出前 40 字。【子代理已复现】 |
| M35 | `scripts/deploy.py:219-226`；`.env.minimal.example:14-16` | 最小模板 `api.example.com`/`sk-...` 不被占位判定识别，strict check 可放行未填 endpoint/key。【子代理已复现】 |
| M36 | `plugins/qq_agent_adapter/stats_route.py:278-285` | `ALLOWED_GROUPS` 为空时周报跳过 ACL 纵深检查，仍可向 weekly 群投递，违反空集 fail-closed。【子代理已复现】 |
| M37 | `agentcore/render/fonts.py:50-54,105-127`；`AGENTS.md:75,150` 等 | 字体逐码点覆盖缓存无上限；另有配置数/测试数/目录数/字体声明等多处文档漂移（详见 L 表）。 |

### 1.3 L 级问题（32 条，压缩列出）

| 编号 | 位置 | 问题 |
|---|---|---|
| L1 | `action_skills.py:61-62` | 容器/unit 名允许 `-` 开头，可被解释为 docker/systemctl flag。 |
| L2 | `file_sender.py:106-117,384-390` | `_reconstruct_content_from_memory` 恒返回空串，死代码。 |
| L3 | `archive_skills.py:328-329` | 解压完成后同步 `rglob` 全量排序，阻塞事件循环。 |
| L4 | `action_skills.py:254-266`；`engine.py:107-123` | `docker_ps` 回显容器名但未纳入不可信结果围栏。 |
| L5 | `archive_skills.py:223-228` | `zf.open(info)` 失败时已打开的 fd 可能泄漏。 |
| L6 | `outbound.py:430-442` | `AGENT_OUTBOUND_MAX_WAIT=0` 时每条出站打 WARNING。 |
| L7 | `outbound.py:455-477` | 淘汰 idle bucket 连同最小间隔锚点一起删除，可立即再发。 |
| L8 | `doc_ingest.py:275-282`；`matcher.py:257`；`store.py:218` | 文档名/ prune 文件名裸记日志，绕过 `AGENT_LOG_CONTENT`。 |
| L9 | `update_cmd.py:298-300` | `/update` watcher `create_task` 无强引用。 |
| L10 | `outbound.py:130-141` | 出站布尔 env 空串按开启，未走 `boolenv`。 |
| L11 | `group_context.py:227-230` | 单例 import 时固化 max_lines/ttl，上调配置不生效。 |
| L12 | `music/sender.py:90-93` | 点歌语音绕过进程级出站节流。 |
| L13 | `update_cmd.py:333-354` | 更新回执“检查未通知→发送→置 notified”非原子，多 bot 可重复通知。 |
| L14 | `model_switch.py:271-275` | provider reset 落盘失败未回滚运行态，却回执“未改动”。 |
| L15 | `pipeline.py:290-293,331` | 前置 at/face 段导致唤醒词触发后未剥离。 |
| L16 | `media.py:257-261,275-277` | 图片下载警告记录完整 URL，可能泄漏签名 query。 |
| L17 | `memory/store.py:1203-1213,2115-2126` | nebula 会话集合双实现不一致：PG 含 0 消息会话，内存不含。 |
| L18 | `rag/ingest.py:512`；`rag/distill.py:324` | embedding 条数不足时内存写空向量、PG 回滚，双实现分叉。 |
| L19 | `loop/engine.py:330-339,530-563` | 历史预算只计 tool_calls 前 4000 字符，但重发完整内容。 |
| L20 | `memory/schema_repair.py:145-158` | 合并重复会话时丢弃非存活行的 summary/水位。 |
| L21 | `llm/client.py:585-591` | LLM 错误响应体 800 字绕过 `AGENT_LOG_CONTENT`；是否含正文取决于上游。 |
| L22 | `scheduler/reminder.py:69-86` | “晚上/凌晨 12 点”被解析为中午 12:00。 |
| L23 | `cron_web.py:74-115` | 一次性任务 cron 表达式无年份，跨年日期可能提前一年触发。 |
| L24 | `settings_spec.py:377-385,698-706` | `AGENT_WEB_WRITE` 与 `BLOCKED_USERS` 描述与实现相反。 |
| L25 | `web.py:582-587`；`plugins/qq_agent_adapter/__init__.py:787` | `AGENT_BACKUP_ENABLED` 手解布尔，`disabled` 静默按开启。 |
| L26 | `Dockerfile:210-211` | healthcheck 固定 8080，修改 `PORT` 后必然误报。 |
| L27 | `web.py:5283-5324` | 登录限速按连接 IP，反代后共享桶可锁管理员。 |
| L28 | `web.py:2398-2403` | logout fire-and-forget，服务端撤销失败静默。 |
| L29 | `.github/workflows/ci.yml:1-9`；`docker-publish.yml:37-62`；`Dockerfile:17` | CI 最小权限/Actions SHA/基础镜像 digest 固定不完整。 |
| L30 | `tests/test_overview_render.py:266-272` 等 | 多条渲染护栏弱断言，删掉护栏仍可能通过。 |
| L31 | `groupstats/raw.py:361-375` | flush await 期间整体清空 `_pending_ids`，重复 message_id 可被静默合并。 |
| L32 | `groupstats/raw.py:352-353,396-421` | 归档重算词频只用截断后 2000 字，与实时口径不一致。 |

**L 批量关闭计划**：建议下一批随 H/M 修复 L1–L16、L22–L29、L31–L32（26 条）；L17–L21 属双实现/历史/日志边界，随对应 M 批处理（5 条）；L30 随渲染测试加固（1 条）。无建议长期遗留项。

## 2. 被证伪的发现

- **`sink.send_once` 对 `MessageSegment` 调 `len()` 抛 TypeError 导致重发**：证伪，实际返回长度。
- **`merge_parts` 全角数字 `isdigit()` 导致崩溃**：证伪，`int('１２')` 合法；协议端 message_id 非用户可控。
- **`PlayCooldown.try_acquire` 并发双放歌**：证伪，当前无 await，事件循环内原子。
- **最近图片/群上下文跨会话泄漏**：证伪，key 均含 user/group。
- **表格渲染仍在事件循环同步执行**：证伪，PIL 调用点均已 `to_thread`；真正阻塞是 M33 的 jieba。
- **词云底部裁字/宽表 5px/转义管道拆列回归**：证伪，`a5c3ee4` 已修且有像素/行为断言。
- **`SUPERUSERS=*` 复活**：证伪，acl 与 PermissionChecker 双层剔除。
- **群访客因 `AGENT_GROUP_EXTRA_SKILLS` 获得 superuser**：证伪，where 轴放行后仍过权限检查。
- **`delivery_user_id/delivery_group_id` 可改投递目标**：证伪，重复关键字在绑定期 TypeError。
- **`zip -T/-TT`、tar `--to-command`、`find -exec/-delete` 仍可执行**：证伪，已移出白名单。
- **摘要水位越过未喂行**：证伪，当前只推进到实际入参末条。
- **ingest `--replace` 先删后写丢知识**：证伪，新来源成功后才删旧。
- **InMemory/PG 大面积契约分叉**：证伪，仅 L17/L18 等少数边界。
- **176 个可见 env 键过期**：证伪，176 = 195 总键 − 19 secret；真正过期的是 secret 数量“18 个”。
- **`fs_read` 只对超管开放所以不是注入面**：证伪，超管群聊不是 trusted 通道，且可被显式加开。

## 3. 测试与文档状况

### 3.1 主代理实跑

- `.venv/bin/python -m pytest -q` → **4142 passed / 83 skipped**（92.70s，exit 0）
- 全新空 `yunbot_scratch` + `TEST_DATABASE_URL=... .venv/bin/python -m pytest -q` → **4240 passed / 9 skipped**（110.76s，exit 0）
- `.venv/bin/python -m ruff check agentcore plugins tests bot.py scripts` → **All checks passed**
- `.venv/bin/python -m ruff format --check ...` → **286 files already formatted**
- `.venv/bin/pyright agentcore` → **0 errors, 0 warnings**
- `RUN_PERF=1 .venv/bin/python -m pytest tests/test_perf.py -q` → **9 passed**
- `.venv/bin/python scripts/perf_baseline.py` → **无劣化**（阈值 1.5x，噪声下限 5ms）
- `uv lock --check` → **Resolved 73 packages**
- `.venv/bin/python -c 'import bot'` → **ok**
- `.venv/bin/python scripts/check_review_docs.py` → **索引完整/产物位置/文档地图通过**
- `git diff --check 5742d61..HEAD` → 通过

### 3.2 文档一致性

- `BACKLOG.md` 机器计数块已更新为 111 文件 / 4225 收集，与实测一致。
- `AGENTS.md` 仍写 110 文件 / 4191 条、185 env / 18 簇；实测为 111 / 4225、195 env / 19 簇。
- `docs/operations.md`、`docs/deploy-nas.md` 的运行期目录数、`data/ssh` 挂载说明过期。
- `docs/features-interaction.md` 的 secret 数“18 个”过期（实际 19）；“176 可见键”正确。
- `docs/features-messaging.md` 仍写表格使用文泉驿，默认已是屏显臻宋。
- `agentcore/groupstats/tokenize.py:4` 仍写“消息原文不进任何存储”，与独立归档开关不符。
- `AGENT_DOC_GROUP_DAILY` 文档“解析次数”实际只限制 `doc_read`，不限制 ingest 下载/抽取。

### 3.3 未验证面清单

- 真实 LLM 对提示词注入载荷的服从程度；本轮验证的是边界构造与围栏失效。
- 生产库是否存在修复前写入的 raw tool 历史行。
- 真实 OneBot/QQ 文件 URL、群文件回声、`get_msg/get_forward_msg` 字段形态。
- 真实 Chromium/Playwright 中的备份 XSS；本轮为 Node VM handler 执行。
- 真实 NAS/USB 瞬时 I/O 故障、多用户备份目录权限、systemd 安装与 Docker 构建。
- 完整 73 包 CVE 审计；仅查询 pypdf 7.3.0 无 OSV 匹配。
- CI 最新 run；本轮未推送，CI 状态未变。

**门禁结论**：存在 H，按 §8.3 **阻断合并/发布**。H 修复并复验前不建议发布。

## 4. 已验证为“无问题”的关键项

- 默认/PG 双套件全绿，store 契约、迁移、备份恢复既有用例未回归。
- 停机顺序、幂等、flush deadline 既有实现未被本轮破坏（新问题在外部取消路径 M10）。
- 出站“结果不确定绝不重发”主链仍按 `isinstance` 判定，未发现超时/断连重复发送。
- 长回复节点上限先重打包、不丢字符。
- 最近图片缓存不跨用户/跨群，群聊默认不复用。
- RAG 摘要水位不越过未喂行；KB `--replace` 新来源成功后才删旧。
- facts 作用域、`/memory` 会话隔离、provider key 只写不回显主链仍成立。
- 迁移 advisory lock、事务、校验和、版本守卫仍存在。
- 七个渲染入口均已 `to_thread`；词云坐标、宽表直排、转义管道已修。
- `uv.lock` 新鲜、ruff/pyright/perf 门禁全绿。

## 5. 与在库报告的衔接复核

上一份 `REVIEW-af76a6f..5742d61.md` 的 M1–M12/L1–L11 已由 `a5c3ee4` 修复，本轮双套件与对应代码复核未发现这些具体问题回归。当前 H/M 主要来自：

1. `5742d61..HEAD` 新增的 PDF/文档读取链路（H4/H5/H11/H12、M7/M8/M12–M15）；
2. 既有沙箱/围栏/调度/备份的存量缺口被全量审查首次覆盖（H1/H2/H6–H10、M1–M6/M9–M11/M16–M37）；
3. 文档计数与配置声称漂移（M37/L24–L26）。

## 6. 修复优先级建议

1. **P0（发布阻断）**：H1/H2/H3/H9/H10/H11；H4/H5/H7/H12 同批修复并补对抗样例。
2. **P1（条件性高危与高风险 M）**：H6/H8；M1/M4/M7/M8/M9/M10/M11/M23/M27/M28/M30。
3. **P2（正确性与资源）**：M5/M6/M12–M22/M31–M37。
4. **P3（工程收敛）**：L 批按 §1.3 计划关闭；文档计数纳入机械守卫。

修复阶段每条 H/M 必须带回归测试，并对“改坏实现 → 用例必须失败”做变异复核；全量 pytest + PG + ruff + pyright + RUN_PERF 复验后，再更新本报告对应 FIX 文档。
