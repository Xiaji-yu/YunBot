# YunBot 2.0.0 全量代码评审报告

**评审范围**：`v1.9.6..272c802`（26 个 commit；`git diff --stat`：123 files changed, 11987 insertions(+), 796 deletions(-)）
**评审日期**：2026-12-21
**评审方式**：4 条只读审查线（权限与执行管理 / 记忆存储与迁移 / 消息调度与更新生命周期 / 沙箱 Web 与文档测试）＋主代理逐条实证（真实测试、纯内存复现、临时隔离 PG、Node VM、DNS rebinding 本机复现）
**工作区状态**：评审开始时 `main @ 272c802`，`git status` 干净；评审期间未修改业务代码、配置或测试，只新增本报告并更新 `review/REVIEW-WORKFLOW.md` 索引，未 commit/push。

## 0. 结论摘要

| 项目 | 结论 |
|---|---|
| 最高风险 | **H1 `repo_read` 秘密目录denylist不完整**；**H2 `fetch_url` DNS rebinding 可打到内网** |
| 发布建议 | **阻断**：按 `review/REVIEW-WORKFLOW.md` §8.3，存在 H 级问题不得以“未验证面”降级 |
| 新增/存量 | 2.0.0 新增权限、管理工具、星云与更新链路问题；同时复述 `REVIEW-c24a808..410762e.md` 中仍未处置的 M1、M3–M11 |
| 计数 | **H2 / M15 / L11** |
| 门禁 | ruff check/format、pyright、Node DOM、PG 契约、覆盖率全量 pytest、`check_review_docs --check-stats` 均通过 |
| 声称核对 | “秘密文件默认拒绝”“内网地址一律拒绝”“/update 有 migration 门禁”“普通群成员可读公开工具”均与实现不符 |

### 审查线

1. **权限与执行管理**：`agentcore/skills/{access,levels,permissions,registry,self_awareness,admin_skills,local,shell_skill}.py`、`plugins/qq_agent_adapter/{agent_management,command_levels,matcher}.py`。
2. **记忆、存储与迁移**：`agentcore/memory/{store,nebula,schema_repair}.py`、`agentcore/embedding/client.py`、`agentcore/loop/engine.py`、`scripts/migrate.py`、PG 契约测试。
3. **消息、调度、更新与生命周期**：`plugins/qq_agent_adapter/{pipeline,outbound,sink,reboot,update_cmd}.py`、`agentcore/scheduler/agent_turn.py`、`scripts/self_update.py`、`lifecycle.py`、`health.py`。
4. **沙箱、Web、文档与测试**：`agentcore/workspace/{runner,fs}.py`、技能沙箱、`web_page_parts/script_memory.py`、Node DOM 用例、`docs/`、`.env.example`、`CHANGELOG.md`、CI。

## 1. 已实证的问题

### H1（项目浏览/隐私，已复现）`repo_read` 默认放行秘密目录中的文本文件

**位置**：`agentcore/skills/self_awareness.py:50-72`、`:126-139`、`:167-185`、`:423-437`

```python
_HIDDEN_PARTS = frozenset(
    {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}
)
# data/ 下只有这两类是代码/语料性质，其余运行数据默认拒绝。
_PUBLIC_DATA_SUBDIRS = frozenset({"skills", "kb_samples"})
...
if rel.parts and _norm_part(rel.parts[0]) == "data":
    ...
return None
```

**证据【已复现】verified**：在 `/tmp/opencode` 建隔离项目树，写入 canary 后调用真实 `SkillRegistry.execute("repo_read", user_id="10000", path=".aws/credentials.json")`：

```text
canary_returned= True denied= False
```

同法确认 `secrets/api-token.txt`、`private/notes.md` 均默认放行；`.env`、`config.yaml`、`data/state/*.json` 被拒。根因是默认策略只特判 `data/`，没有把 `.aws/`、`.config/`、`secrets/`、`private/` 等目录列为默认拒绝，且 `_SECRET_NAMES` 只有固定 basename。

**触发/影响【推演】high**：部署在这些目录保存 `credentials.json`、token 文本或私有笔记时，superuser 在白名单群内让模型调用 `repo_read` 即可把内容读入上下文；群聊围栏只标记来源，不能阻止模型复述。2.0.0 新增该项目浏览面，文档却声称“秘密文件与运行数据目录默认拒绝”。

**建议**：改为“默认拒绝所有非公开目录，仅 `AGENT_REPO_READ_ALLOW` 显式打开”；无条件拒绝 `.aws/.config/secrets/private/backups` 等秘密目录与已知 basename；allow 项只能是目录且不能覆盖秘密门禁；补 canary 对抗测试。

### H2（SSRF，已复现）`fetch_url` 校验后重新 DNS 解析，可 rebinding 到回环/内网

**位置**：`agentcore/skills/web_fetch.py:89-113`、`:116-133`

```python
infos = await asyncio.to_thread(socket.getaddrinfo, host, ...)
ips = {str(info[4][0]) for info in infos}
if bad:
    return f"目标解析到内网/保留地址（{', '.join(bad)}），已拒绝抓取"
...
async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
    async with client.stream("GET", current, ...) as resp:
```

**证据【已复现】verified**：起本机 `127.0.0.1` HTTP 服务，仅把 `socket.getaddrinfo` 的第一次调用返回公网 IP、后续返回回环 IP，调用真实 `fetch_page_raw("http://rebind.invalid:<port>/")`：

```text
dns_calls= 2 http_hits= 1 canary_returned= True
```

即校验通过后实际连接到了本机服务并取回正文。`agentcore/docs/fetch.py:92-156` 已有 `_PinnedNetworkBackend` 可复用。

**触发/影响【推演】high**：普通群成员可用 `fetch_url`；攻击者控制域名 DNS 即可让 bot 访问云元数据/内网管理面。代码注释与 `docs/features-skills.md:115-118` 已披露该残余，但“已披露”不消除 H 级可利用性。

**建议**：与文档下载链一致，把已校验 IP pin 到 transport，保留 Host/SNI；逐跳重新校验并 pin；补 rebinding 回归。

### M1（更新运维，存量复述，已复现）每日 update runner unit 缺 `AGENT_UPDATE_OK=1`

**位置**：`scripts/systemd/yunbot-update-runner.service:7-13`、`scripts/self_update.py` preflight

```ini
[Service]
Type=oneshot
User=xiaji
WorkingDirectory=/home/xiaji/apps/yunbot
EnvironmentFile=/home/xiaji/apps/yunbot/.env
ExecStart=/home/xiaji/apps/yunbot/.venv/bin/python /home/xiaji/apps/yunbot/scripts/update_runner.py
```

**证据【已复现】verified**：真实 `preflight({})` 返回 `(False, 'AGENT_UPDATE_OK 未设置：当前不是生产方式启动的进程，拒绝更新')`；unit 未注入该标记。**影响**：每日 check-only runner 永远 `refused`。**建议**：unit 增加 `Environment=AGENT_UPDATE_OK=1` 并加文本断言。

### M2（生命周期，存量复述，已复现）双 shutdown 钩子各建完整预算，报告互相覆盖

**位置**：`plugins/qq_agent_adapter/__init__.py:1305-1309,1334-1345`、`bot.py:58-96`、`plugins/qq_agent_adapter/lifecycle.py:242-252`

```python
total_budget = _shutdown_budget() if budget is None else max(0.0, float(budget))
deadline = time.monotonic() + total_budget if total_budget > 0 else None
report = ShutdownReport(path=report_path if report_path is not None else _report_path(), ...)
```

**证据【已复现】verified**：两次真实 `shutdown_agent(budget=0.2)` 顺序调用，总耗时约 `0.302s`，最终 JSON 只剩第二次的 `scheduler.drain → … → memory.aclose`，第一次同组步骤被覆盖。**影响**：实际停机可接近双倍预算，报告无法还原全过程。**建议**：进程级单例共享 deadline/report，或只保留一个生命周期所有者。

### M3（生命周期，存量复述，已复现）非法 `AGENT_SHUTDOWN_REPORT` 路径跳过全部清理

**位置**：`plugins/qq_agent_adapter/lifecycle.py:63-68,248-261`

```python
path = Path(raw).expanduser()
return path if path.is_absolute() else Path.cwd() / path
...
report = ShutdownReport(path=report_path if report_path is not None else _report_path(), ...)
try:
```

**证据【已复现】verified**：设 `AGENT_SHUTDOWN_REPORT=~no-such-user-x/report.json`，真实 `shutdown_agent` 抛 `RuntimeError`，所有 closer 调用列表为空。**影响**：纯诊断配置错误阻断 scheduler drain、debounce flush、memory aclose。**建议**：路径解析放入 try，失败只禁用报告。

### M4（生命周期/健康，存量复述，已复现）健康任务异常会在 stop 时重抛，阻断 shutdown

**位置**：`plugins/qq_agent_adapter/health.py:69-83`、`plugins/qq_agent_adapter/__init__.py:1305-1309`

```python
if self._task is not None:
    self._task.cancel()
    try:
        await self._task
    except asyncio.CancelledError:
        pass
    self._task = None
```

**证据【已复现】verified**：让真实 `HealthMonitor._loop` 抛 `RuntimeError`，`stop()` 抛 `RuntimeError` 且 `_task` 仍非空。**影响**：心跳异常会跳过后续 `shutdown_agent`。**建议**：`_loop` 每轮隔离异常；`stop()` 捕获任务异常并继续清理。

### M5（生命周期，存量复述，已复现）`0=不限` 把 `None` 传给要求有限数值的 scheduler

**位置**：`plugins/qq_agent_adapter/lifecycle.py:163-201,262-271`

```python
if native_param is not None:
    result = await factory(**{native_param: timeout})
elif timeout is None:
    result = await factory()
```

**证据【已复现】verified**：`budget=0` 时 `_timeout` 返回 `None`，真实 `ctx.run(..., native_param="timeout")` 把 `timeout=None` 传给 scheduler；替身 scheduler 保持未完成状态，而 memory 已关闭。**影响**：文档允许的“受控诊断”配置会让 drain 抛 `TypeError`/无法推进。**建议**：native 参数禁止 `None`，或映射到组件明确支持的哨兵；对 resistant closer 到点放弃并继续。

### M6（健康，存量复述，已复现）PG 初始化失败降级 InMemory 后仍可报健康

**位置**：`plugins/qq_agent_adapter/__init__.py:412-423`、`plugins/qq_agent_adapter/health.py:109-129`

```python
elif getattr(self._memory, "db_url", None):
    db = False
    errors.append("db: pool unavailable")
...
and db is not False
```

**证据【已复现】verified**：driver 已连接 OneBot、scheduler started、Web mounted，memory 为无 `db_url` 的 InMemory，真实 `_snapshot()` 返回 `{'db': None, 'healthy': True, 'errors': []}`。**影响**：更新门禁无法区分“未配置 DB”与“配置 DB 但降级”，可能把无持久化进程判为健康。**建议**：心跳记录 `db_configured/db_mode`，降级时显式 unhealthy/degraded。

### M7（健康，存量复述，已复现）DB 健康探测无总超时，可永久停写心跳

**位置**：`plugins/qq_agent_adapter/health.py:109-117`、`scripts/health_check.py:52-66`

```python
await pool.fetchval("SELECT 1")
...
conn = await asyncpg.connect(url, timeout=5)
try:
    await conn.fetchval("SELECT 1")
```

**证据【已复现】verified**：pool.fetchval 永远等待时，真实 `_snapshot()` 被外部 0.05s `wait_for` 判为超时。**影响**：DB 卡死可让心跳过期；独立探测也只限连接、不限查询。**建议**：两处都加显式查询/总超时，超时记 `db=False` 并继续写心跳。

### M8（更新配置，存量复述，已复现）`AGENT_UPDATE_HEALTH_STABLE_SEC` 不传播到 `/update` 子进程

**位置**：`plugins/qq_agent_adapter/update_cmd.py:304-324`

```python
"--setenv=AGENT_UPDATE_OK=1",
f"--working-directory={ROOT}",
sys.executable,
str(ROOT / "scripts" / "self_update.py"),
```

**证据【已复现】verified**：设父进程 `AGENT_UPDATE_HEALTH_STABLE_SEC=0`，捕获真实 `_spawn_update` argv，`stable_env_propagated=False`。**影响**：运维配置的 live 开关对 `/update` 无效。**建议**：systemd-run 显式 `--setenv` 传播已验证值，或文档降级为仅直接运行脚本有效。

### M9（文档声称，存量复述，已复现/推演）`/update` 文档声称有 migration 门禁，实际直接 merge

**位置**：`README.md:263`、`docs/operations.md:300`、`scripts/self_update.py:804`

```text
/update：拉 main → CI/工作树/migration 门禁 → ...
proc = git("merge", "--ff-only", f"{REMOTE}/{BRANCH}", timeout=120)
```

**证据【已复现】verified（静态控制流）**：`main()` 在 merge 前只有 CI/工作树/备份等检查，无 migration diff 检查；merge 后启动时迁移。**影响**：运维误以为合并前会被 migration 门禁阻止。**建议**：更正文档，或给 `/update` 补 merge 前 migration 检查。

### M10（更新回执，存量复述，推演 high）新进程回执只等 120s，慢回滚完成前可能静默放弃

**位置**：`plugins/qq_agent_adapter/update_cmd.py:410-422`

```python
deadline = time.time() + 120.0
while time.time() < deadline and str(data.get("status") or "") in _RUNNING:
    await asyncio.sleep(_NOTIFY_POLL)
...
return
```

**证据【推演】high**：默认 boot 90s + 健康稳定 30s 已占满 120s；若随后回滚再等旧版本启动/健康，终态可超窗。代码注释依赖“下次连接再看”，但回滚后的进程可能保持连接且不健康，不一定有下一次 `on_bot_connect`。**建议**：动态等待 boot + 健康 + 回滚预算，或持久化待发送回执。

### M11（消息流水线，已复现）嵌套引用会丢弃纯媒体与嵌套合并转发

**位置**：`plugins/qq_agent_adapter/pipeline.py:619-657`

```python
own_text = quoted.get("text") or ""
if not (own_text or child_text):
    continue
...
for image in child_images + (quoted.get("images") or []):
```

**证据【已复现】verified**：用真实 `_expand_nested_quotes` 加替身 `resolve_quoted_media`：

```text
pure_image      text='' images=0 files=0
nested_forward  text='' images=0 files=0
```

**影响**：引用纯图片/合并转发时上下文为空；`forward_id` 未复用二段解析。**建议**：内容判定纳入 `images/files/forward_id`；内层 forward 复用 `_quoted_forward_content`，保持同一围栏。

### M12（更新回执，已复现）watcher 看到 `rolling_back` 即退出，回滚前失败终态无人发送

**位置**：`plugins/qq_agent_adapter/update_cmd.py:388-407`

```python
if status in {"restarting", "rolling_back"}:
    return  # 交给新进程的 on_bot_connect
```

**证据【已复现】verified**：用 AST 提取真实 `_watch_result`，状态序列 `{} -> rolling_back -> failed`，输出 `sent=[]`。**影响**：`_rollback` 在重启前因 schema/reset 失败时，旧进程不退出、新进程不连接，`failed` 回执永久丢失。**建议**：watcher 继续等 `rolling_back` 到终态，仅确认进入不可逆重启时交接。

### M13（更新回滚，已复现）无数据库部署在启动失败时无法自动回滚

**位置**：`scripts/self_update.py:661-679`

```python
if verify_schema:
    current = _schema_versions()
    if current is None:
        return False, "无法确认数据库迁移状态，拒绝自动回滚代码..."
```

**证据【已复现】verified**：AST 提取真实 `_rollback`，`_schema_versions()->None` 时返回 `(False, ...)`，`git reset` 与重启调用均为空。**影响**：内存模式部署把“确认没有数据库”和“查询失败”混为一谈，坏更新可能留在运行中。**建议**：schema 查询返回三态 `()/tuple/None`，仅查询失败拒绝回滚。

### M14（不可信内容边界，已复现）`qq_zone_list` 原始空间内容未过围栏

**位置**：`plugins/qq_agent_adapter/agent_management.py:532-547`、`agentcore/loop/engine.py:149-170,211-221`

```python
result = await _call_onebot(context.bot, "get_qzone_msg_list", {"pos": start, "num": count})
if result.get("status") == "ok":
    return _ok(data=result["data"])
```

**证据【已复现】verified**：真实 `_result_needs_fence("qq_zone_list")` 返回 `False`；AccessPolicy 允许 high superuser 在白名单群调用该只读技能。**影响【推演】high**：QQ 空间消息/ visitor 内容作为外部文本直接进入非 trusted 群聊工具循环与历史，存在间接提示注入面。**建议**：加入 `_UNTRUSTED_TOOL_RESULTS`，或 handler 内始终围栏；不要加入 trusted 直通表。

### M15（权限/功能契约，已复现）缺少 `read_only=True` 使公开只读能力对新群策略不可见

**位置**：`agentcore/skills/llm_info.py:29-41`、`agentcore/skills/doc_skills.py:59-65,81-104`、`agentcore/skills/registry.py:431-448`、`agentcore/skills/access.py:112-121`

```python
@registry.register("current_model", ..., permission="public")
...
self.skills[manifest.name] = Skill(..., read_only=bool(getattr(manifest, "read_only", False)), ...)
...
return (read_only and required == LEVELS["low"] and ...)
```

**证据【已复现】verified**：

```text
current_model flags = public / read_only=False
ordinary_group_schema = []
AGENT_PERMISSION_LEVEL=low 时 low superuser 私聊 schema = []
doc_list/doc_read flags = public / read_only=False / all，普通群 schema = []
public+guest=True 的 prompt skill 注册后 read_only=False，普通群 schema = []
```

**影响**：普通白名单群成员无法查询当前模型、读取本会话文档；`/skill --public --group` 安装的 prompt 技能对普通群成员也不可用，与“群内 public low 只读面”和文档承诺不符。**建议**：`current_model`、`doc_list/doc_read` 显式标只读；prompt manifest 增加 `read_only` 或按类型默认只读；补真实 checker 下的群可见性漂移测试。

### L 级问题（11 条）

| # | 位置与关键代码 | 触发/影响 | 建议 | 证据 |
|---|---|---|---|---|
| L1 | `agentcore/memory/nebula.py:73-76,115-116,168-169`；`script_memory.py:280-290` `userStars[c.label]=true; if (c.tier===0 && userStars[c.label]) continue;` | 4 位十六进制标签碰撞会隐藏另一用户的事实簇恒星；`100075` 与 `100372` 同为 `c7d5` | 前端按坐标/簇 key 判断共位，标签改长 token | 【已复现】verified：碰撞对存在且前端判定集合相交 |
| L2 | `agentcore/memory/store.py:1041-1042` `self.user_chat_counts[user_id]=0`；`:2161-2166` `UPDATE ... WHERE user_id=$1` | 对无 `user_state` 用户 reset：内存新增零值用户，PG 不建行，星云用户数分叉 | PG 用 `INSERT ... ON CONFLICT` 或内存不创建零值 | 【已复现】verified：内存返回该用户，PG 行不存在 |
| L3 | `scripts/migrate.py:200-204` `if not blocked: return`；`schema_repair.py:104-114` 未开 destructive 时直接 False | 维度不匹配但未开 `--allow-destructive` 时 `vector_blocked=[]`，CLI 仍打印成功、退出 0 | 单独回报 `dim_mismatch/vector_skipped` 并不零退出 | 【已复现】verified：`_report_blocked({})` 不抛，stdout 有“修复完成” |
| L4 | `script_memory.py:743-756` `await fetch(...); nebSetDetailHtml(head + ...)` | 快速点击 A/B 时旧响应覆盖新详情；关闭后仍写隐藏 DOM | 递增请求序号/AbortController，写前校验仍选中 | 【已复现】verified：Node VM 逆序返回后最后一次写入为 `STALE-FIRST` |
| L5 | `agentcore/memory/nebula.py:155-176,188-193`；`script_memory.py:253-260` | 用户核心无独立上限；2 万用户生成 20000 clusters/points，`build_payload` 0.543s，浏览器每帧排序 O(N log N) | 用户核心确定性 Top N，保留真实总数 | 【已复现】verified（ payload 规模/耗时）；浏览器卡顿【推演】high |
| L6 | `pipeline.py:619-639` 递归每个 reply，无总节点预算 | 多层分叉引用可放大 `get_msg` 调用；深度 3 的二叉链实测 7 次 | 加每轮总节点/API 预算与 deadline | 【已复现】verified（7 次调用）；协议端多 reply 可达性 low |
| L7 | `matcher.py:815-830` 裸 `send_group_msg/send_private_msg` 未 `note_sent_message`；`outbound.py:164-193` 台账只记显式登记 | 兜底/降级回复无法用 `qq_recall_own` 撤回，与“当前会话自身消息”描述有差距 | 统一收口投递出口，或收窄工具文案 | 【推演】high（静态） |
| L8 | `agent_management.py:215,239-242,335-337` `_known_group_files[file_id]={"group_id":...}` | 多 bot 相同 file_id 时，第二个 bot 在自己群内也被误判 `cross_group` | 键加 `self_id`，归属记录保存 self_id | 【已复现】verified：bot2 `denied cross_group`，自身群 API 调用 0 |
| L9 | `scripts/update_runner.py:90-102,168-175` diff 失败返回 `["(无法比较 migration: ...)"]` 后被判 `migration_required` | 无法比较被伪装成“需要迁移”，误导运维 | 返回 `(comparable, changes)` 或异常；不可比较写 `failed` | 【已复现】verified：`returncode=1` 时得到非空 changes 列表 |
| L10 | `scripts/update_runner.py:40-47,72-78` `skipped` 不在 `NOTICE_STATUSES`，`write_notice` 直接 unlink | 更新锁占用导致 skipped 时，既有“有更新/CI 失败”提示突然消失 | skipped 保留旧 notice，或仅明确成功/新检查结果时替换 | 【已复现】verified：skipped 后 notice 文件不存在 |
| L11 | `settings_spec.py:1798-1807` `AGENT_HEALTH_INTERVAL` 标 `live=True`；`health.py:44-57` 构造时固化 `_interval` | Web 改间隔后心跳仍按旧值，live 声称失真 | 标 `live=False`，或每轮读当前 env | 【已复现】verified：构造后 env 从 0.25 改 9，monitor 仍 0.25 |

## 2. 被证伪/降级的发现

| 怀疑 | 结论 | 依据 |
|---|---|---|
| 畸形 embedding 响应仍可放行破坏性维度迁移 | **证伪** | `embedding/client.py:46-105` 严格校验对象、条数、索引、有限数值与维度；`dim_is_verified` 只接受 probe/config |
| 普通群成员可借 grant/extra 获得写或 superuser 技能 | **证伪** | `access.py:96-121`、`permissions.py:80-95`；真实 checker 下普通群仅 public low read_only |
| superuser 群内 high 可运行 `run_shell` | **证伪** | `registry._handler_level_override` 将群内 high 封顶 medium；`shell_skill` 要求 at_least(high) |
| 模型可传 `user_id/group_id` 覆盖当前身份 | **证伪** | 引擎调用 registry 前 pop 身份参数；registry 只注入真实 user/group |
| 嵌套引用可跨群读取 | **证伪** | 每次 `get_msg` 带当前 group/user/type，`_session_mismatch` 拒绝显式不一致 |
| file_id 可冒充 message_id 导致误删 | **证伪** | `_response_message_id` 只接受 `-?[0-9]+`，不读 `file_id` |
| 项目浏览可借绝对路径/外部 symlink 越界 | **证伪** | `_resolve_repo_path` 解析后 `relative_to(root)`；H1 是 denylist 不完整，不是路径边界失效 |
| Web 星云新增 XSS | **证伪** | 标签/正文经 `esc()`，数值经 `num()`，kind 固定映射，id 经 `encodeURIComponent` |
| 工作区可经 `.gitattributes`/`find -exec` 执行命令 | **证伪** | 写入面拒 git 保护路径；runner 仍为 argv 白名单且拒 find 执行动作 |
| 群文件下载复用任意 URL 客户端 | **证伪** | `download_group_file` 复用 `docs.fetch.download_document`，含 DNS pinning |
| `skill_config_get/list` 未围栏 | **存疑，未单列 M** | 安装型 prompt 本身被设计为系统提示词、属部署者信任内容；若产品认定第三方 prompt 不可信，应加入围栏名单 |
| `/status` 对普通群成员暴露预算/cron ID | **存疑** | 命令门禁允许 low read_only，但 `budget.py` 注释称内部用量“只应出现在管理员可见 /status”；需产品确认是否收窄输出 |

## 3. 测试与文档状况

### 3.1 实跑门禁

| 检查 | 结果 |
|---|---|
| `.venv/bin/ruff check agentcore plugins tests bot.py scripts` | **PASS**，`All checks passed!` |
| `.venv/bin/ruff format --check agentcore plugins tests bot.py scripts` | **PASS**，`407 files already formatted` |
| `.venv/bin/python -m pyright agentcore` | **PASS**，`0 errors, 0 warnings, 0 informations` |
| `TZ=Pacific/Midway .venv/bin/python -m pytest -q --cov=agentcore --cov-report=term-missing --cov-fail-under=80` | **PASS**，`5678 passed, 95 skipped, 195 warnings in 744.13s`；总覆盖率 **86.22%**（阈值 80%）。第一次 600s 工具超时终止，未记通过；第二次完整跑完 |
| Web JS（`tests/test_web_layout.py::TestModalJs` + `::TestNebulaJs`） | **PASS**，`3 passed`；包含页面 `node --check`、modal DOM、星云手势 DOM |
| PG 契约（独立 pgvector 容器 + `yunbot_scratch`） | **PASS**，`189 passed, 1 deselected`；另单独跑 `test_pg_dump_backup_and_restore` **1 passed**，合计 **190 passed** |
| `git diff --check v1.9.6..HEAD` | **PASS**，无输出 |
| `.venv/bin/python scripts/check_review_docs.py --check-stats` | **PASS**：索引/产物/README/CHANGELOG 通过；`BACKLOG 计数与 pytest 实测一致`（默认套件口径 5773 collected / 5678 passed / 95 skipped） |

PG 环境：独立容器 `yunbot-review-pg-20261221`，`--network host`、PostgreSQL 仅监听 `127.0.0.1:55432`、独立数据目录 `/tmp/opencode/yunbot-review-pg-20261221`；管理连接与 `TEST_DATABASE_URL` 均指向该容器，未使用生产 `/home/xiaji/apps/yunbot` 或已有 `agent-demo-db-1`。`scripts/scratch_db.py create` 只在该独占实例-drop/create 固定 `yunbot_scratch`。

### 3.2 文档与声称

- 版本号：`pyproject.toml`、`uv.lock`、`CHANGELOG.md` 均为 `2.0.0`；锁文件仅项目自身版本变化，无第三方依赖升级。
- `CHANGELOG.md:10-27` 的新增管理工具、群聊低权限、三级门禁、自身台账、引用修复、更新健康门禁与 schema 查询修复均有实现对应。
- 与实现不符：`README.md:263` / `docs/operations.md:300` 的 `/update migration 门禁`；`docs/features-skills.md` 的“秘密文件默认拒绝”；“普通群成员 public low 只读面”遗漏 `current_model/doc_*/guest prompt`。
- `BACKLOG.md` 头部 DOCS-STATS 为 `5773 collected / 5678 passed / 95 skipped`（2026-12-21）；`check_review_docs.py --check-stats` 已实跑默认套件并确认计数一致【verified】。
- CI 只显式安装 ffmpeg，未 pin/安装 Node；`TestModalJs`/`TestNebulaJs` 在缺 node 的 runner 上会 skip。本地 Node v24.17.0 已实跑通过，但 CI 的 DOM 门禁仍依赖 runner 预装环境。

### 3.3 未验证面与 Quality Gate

| 未验证面 | 关联 | 门禁结论 |
|---|---|---|
| 真实 GitHub Actions 运行 | 全部门禁 | 本地未跑 CI；不得宣称 CI 通过 |
| 真实 systemd timer/unit、Docker `SIGTERM` 时序 | M1–M5 | M 已本地复现控制流；真实外部时序未验，但无 H  downgrade |
| 真实生产 `/update` 全链路 | M8–M10、M12、M13 | 关键分支已复现/推演；生产未跑 |
| 真实浏览器像素布局与大规模星云帧率 | L4、L5 | 纯 L/观测项，可降级记录 |
| 真实 QQ 协议端的多 reply 段可达性 | L6 | low，需协议端样本 |
| 生产 `.env`、真实会话、provider、2FA、备份 | H1 | **未读取**；只用 canary 复现 |

**Quality Gate：阻断。** 按 §8.3，H1/H2 任一存在即不得合并/发布；不能用“文档已披露残余”或“需要生产环境”降级。

## 4. 已验证为“无问题”的关键项

1. **embedding 维度安全**：响应解析与 `dim_is_verified` fail-closed，未见畸形响应放行 TRUNCATE/ALTER 的路径【verified，静态 + 既有测试】。
2. **PG/内存双实现契约**：独立 scratch PG 上 `test_migrations/test_store_contract/test_pg_store/test_persistence` 190 passed；分页 `before_id`、offset 占位符、作用域一致【verified】。
3. **权限最小化**：普通群成员只拿 public low read_only；grant/extra 不能穿透；`SUPERUSERS=*` fail-closed；模型不能覆盖身份【verified，真实 policy/registry 矩阵】。
4. **trusted cron**：每轮重验 owner 属清洗后的 SUPERUSERS；私聊轴用 `None`；多目标逐个过群白名单【verified，静态 + 测试】。
5. **不可信围栏**：`self_environment/repo_tree/repo_read`、搜索、wiki、MCP、fs/log 等均进入围栏或 trusted 本地直通表；伪造围栏行会被中和【verified】。
6. **出站三态**：超时/断连不重发；转发/文件仅在确定性失败时降级；多目标媒体真实回执优先【verified，静态 + 测试】。
7. **沙箱写入面**：路径 `resolve()` 遏制、父目录 symlink 拒绝、`.git/.gitattributes/.gitmodules` 写保护、原子 0600 写入【verified】。
8. **文档下载**：`docs.fetch` 固定已校验 IP、逐跳复查、禁用环境代理、`O_NOFOLLOW` 临时文件【verified，静态】。
9. **Web 基本安全**：星云渲染使用转义与数值规整，未发现新增 XSS；Node 语法与 DOM 用例通过【verified】。
10. **依赖/版本**：本区间未新增/升级第三方依赖；`uv.lock` 只有项目版本变化【verified，git diff】。

## 5. 与在库报告的衔接复核

上一份增量报告为 `review/REVIEW-410762e..workdir.md`（H1/M6/L4），修复记录 `review/FIX-410762e..workdir.md`；更近的 ops 报告为 `review/REVIEW-c24a808..410762e.md`（H0/M11/L9）。

| 上轮编号 | 当前状态 | 本轮依据 |
|---|---|---|
| 410762e H1 畸形 embedding | **已修** | 严格解析器落地，本轮未发现回归 |
| 410762e M1–M6、L1–L4 | **已修/未见回归** | 文档收窄、CLI blocked 非零、游标分页、随机审计标签、clear 锁、脚本 dim_verified 均存在；本轮新发现 L1–L5 属星云新面/其它路径 |
| c24a808 M1 runner unit | **仍待修** | 本轮 M1 |
| c24a808 M2 健康稳定窗计时 | **已修** | `self_update._wait_health_stable` 已分启动宽限/稳定窗，固定 probe 超时 |
| c24a808 M3–M8 | **仍待修** | 本轮 M2–M7 |
| c24a808 M9 环境变量传播 | **仍待修** | 本轮 M8 |
| c24a808 M10 migration 门禁声称 | **仍待修** | 本轮 M9 |
| c24a808 M11 120s 回执 | **仍待修** | 本轮 M10 |
| c24a808 L1–L9 | 部分仍存在/未逐条重开 | 本轮未把它们全部计入新发现；修复阶段应按原报告逐项复核 |

## 6. 修复优先级建议

1. **P0 / 阻断**：H1 项目浏览默认拒绝秘密目录并补 canary；H2 `fetch_url` 复用 DNS pinning。
2. **P1 / 发布前必修**：M2–M7 生命周期与健康；M1 runner unit；M11–M13 引用与更新回滚/回执。
3. **P1 / 权限功能收口**：M14 空间内容围栏；M15 公开只读工具与 guest prompt 的 `read_only` 契约。
4. **P2 / 文档与配置**：M8–M10 更新配置/门禁/回执预算。L 级单轮 11 条触发 §3 收敛规则：本轮建议批量关闭 L9–L11（runner 状态/notice/health live）与 L1–L8 中低成本项；若需遗留，必须逐条写明“有意保留”理由，不得连续两轮原样遗留。
5. **回归要求**：每条修复搬入对应主题测试（`test_self_awareness.py`、`test_web_fetch.py`、`test_lifecycle.py`、`test_health.py`、`test_update_cmd.py`、`test_self_update.py`、`test_pipeline.py`、`test_memory_nebula.py`），并重跑全量 lint/type/test 与 PG 契约。
