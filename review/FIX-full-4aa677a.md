# FIX-full-4aa677a.md

对应评审：[`review/REVIEW-full-4aa677a.md`](REVIEW-full-4aa677a.md)。  
分支：`fix/review-full-4aa677a`。修复日期：2026-12-07。

## 修复总览

- 首轮全量评审：**12H / 37M / 32L**。
- 修复分区：A 安全/沙箱/技能；B 消息/文档/出站；C 记忆/RAG/围栏；D Web/调度/备份/部署；E 渲染/群统计/文档。
- 修复期间旧 review workflow 对当前工作区做了二次复审，新增 H/M 已做第二轮补强。
- 未 commit/push 前由主代理统一执行默认/PG 全量、ruff、pyright、RUN_PERF、perf_baseline、lock/import/review-docs 门禁。

## 首轮 finding 修复

### A 安全/沙箱/技能

- H1：curl URL 操作数拒 `{}`/`[]`（IPv6 host 除外），运行时强制 `--globoff`。
- H2：`extract` 目标与每个最终路径复用 `_assert_writable`；Git section 尾注释可解析；扫描 `core.attributesFile`；拒父目录 symlink 绕行。
- H3：新增 `WorkspaceFS.read_bytes` 原始字节通道；20MiB 超限明确拒绝；文本/二进制按 bytes 发送；`fs_read` 2MiB 截断加提示。
- M1：静态界定算术指数与嵌套幂；M2：拒 grep/ls/find 解引用与 wc/du 列表文件；M3：`pack_zip` 0600，删除无消费方 file_sender 缓存；L1/L2/L3/L5 对应修复。

### B 消息/文档/出站

- H4/H11/H12、M5–M15、L6–L16、M34(outbound) 已落地。
- 文档 ACL 与主 ACL 对齐（superuser 豁免）；quota/notice lock Windows 兼容；源文件 chmod 失败无孤儿；文档总配额为“全局上限 + incoming scope 优先”；HTTPCore 私有接口不存在时 fail-closed。

### C 记忆/RAG/围栏

- H4(system prompt)/H5/H6/H7、M16–M22、L4/L17–L21 已落地。
- M17 同轮跨批累积，扫描上限内不足时显式蒸馏短正文，不丢弃；budget 无 fcntl 时进程内锁 + 一次性告警。

### D Web/调度/备份/部署

- H8/H9、M4/M11(Web TTL)/M23–M30/M35、L22–L29 与 copy2 0644 窗口已落地。
- 备份按钮改 `data-name` + 事件委托；prune 区分 corrupt/unreadable；trusted 统一布尔解析；nudge/预算结构路径只读；恢复快照强制 pg_dump；systemd 非 root；发布 latest 仅 main；state 损坏 fail-closed；投递前推进状态；cron pending 有界；checksum 不可读拒绝；CI/镜像/Actions 固定。

### E 渲染/群统计/文档

- H10、M31–M34、M36/M37、L30–L32 与文档漂移已落地。
- 日志目录/当前/轮转文件私有化；群统计空缓冲 retention；个人周报本人峰值与本周刷新；周报空 ACL fail-closed；归档切词卸载线程；词云日志正文开关；字体覆盖缓存有界 LRU；长消息完整词频 `words` 列；flush 期间新消息去重状态保留。

## 二次复审补强

| 分区 | 补强内容 |
|---|---|
| A | Git 父仓库逃逸/branch 写 refs/rev:path；extract 与 pack_zip 原子写；fake-IP SSRF 默认严格；summarize_url 输出围栏；db_query 危险函数；审计日志脱敏；wiki 渲染预算；guest/manifest 校验；proc_kill PID+starttime 绑定；WorkspaceFS mkstemp；build/npm 流式输出；handler 双层门禁；fs_delete/list；NapCat 200 非 JSON uncertain |
| B | Debouncer 热切换共享锁与合并 parts；文档 TTL 惰性 + 周期入口；引用/转发会话归属校验；文本三态；文件回声 size=0；provider active 失效；配额先消费后返；DNS pinning 单 IP 失败语义 |
| C | 围栏 CR/NEL/VT/FF/U+2028/U+2029 与 Cc/Cf；/reset 清摘要；脏 tool_calls 严格过滤；ingest 历史同名来源清理；embedding 错误体/维度 fail-closed；LLM_MODELS key 日志；seed 库名/维度；摘要合并；facts 唯一索引；prune 退出码；archive 最新优先倒序扫描 |
| D | 镜像复制原子性；scheduler drain；systemd Web 写面；一次性任务近期重试；.part O_NOFOLLOW；归档恢复流式；AGENT_BUDGET_DIR 只读；.env.bak gitignore；TOTP 收紧；文档 TTL 每小时调度；self_update CI 门禁；cron trusted 回执一致 |
| E | stats/archive flush 取消恢复；message_id 跨 flush recent-id LRU；代码围栏内表格；overview 主机名字体；午夜单次取时；loguru 正文开关；备份排除统计表文档；长正文词频内存上限 |
| 主代理 | `dashboard._parse_timeout` 非有限值；`.env.example`/docs 的 fake-IP 默认严格说明 |

## 变异复核

- 各线在相关测试文件上执行“改坏→必须红→精确还原”，覆盖 H/M 关键路径。
- 首轮：A 关键变异捕获；C 19/19 + 返工 3/3；B 对抗回归与返工；D 26/26 + 返工 5/5 + 第二轮 15/15；E 多轮变异（含 overview now 首轮存活后加固）。
- 第二轮：A 各分支变异捕获；B 热切换/TTL/会话校验/三态/回声/配额回归；C 13/13 + 返工 2/2；D 15/15；E 取消恢复/recent-id/内存上限/围栏/字体/loguru/文档守卫。
- 主代理最终门禁结果见下节。

## 验证

- 默认全量：**4518 passed / 90 skipped**（93.41s）。
- ruff check + format：**双绿**（286 files）。
- pyright agentcore：**0 errors / 0 warnings**。
- `uv lock --check`：**73 packages**。
- `import bot`：**ok**。
- `git diff --check`：通过。
- `check_review_docs.py`：结构自检通过。
- PG 全新空库：**4624 passed / 9 skipped**（113.10s）。
- RUN_PERF：**9 passed**；perf_baseline：**无劣化**。
- `--write-stats`：已重写为 **111 文件 / 4608 收集（4518 通过 + 90 跳过）**。
- `--check-stats`：**通过**（BACKLOG 计数与 pytest 实测一致）。

## 遗留 / 未验证面

- sandbox curl 的 DNS 校验与实际连接仍有 TOCTOU/rebinding 窗口；本轮关闭 fake-IP/loopback 解析绕过，未实现 DNS pinning。
- `proc_kill` 的 starttime 检查与 `os.kill` 之间仍有极窄竞态，未引入 `pidfd`。
- 群统计 daily upsert 在取消发生在“已提交但调用未返回”的极小窗口时，仍可能重试双计；raw 归档有 ON CONFLICT 幂等兜底。
- loguru sink 早于 NoneBot import 会被 `logger.remove()` 清掉，启动顺序问题已入 BACKLOG。
- 未做真实 OneBot/NapCat 二进制文件联调、真实 systemd/Docker 构建、生产规模恢复、真实 LLM 注入服从测试。
- 二次复审发现的自更新 CI 门禁已实现，但未调用真实 `gh`/GitHub API；需要远程 CI 与后续运维验证。
