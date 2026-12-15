# 恢复演练标准流程（SOP）

本文定义 YunBot 数据库备份的**恢复演练**流程。目标不是“备份能校验”，而是证明一份非空备份能够真实恢复到一个隔离库，并通过行数、向量、迁移账本与启动修复校验。

真实生产库的破坏性恢复不属于演练；演练只写固定名临时库 `yunbot_scratch`。

## 1. 范围与安全边界

- **源库只读**：只执行 `COUNT`、元数据查询和向量抽样 `SELECT`，不写源库。
- **目标库固定**：`scripts/drill_restore.py` 从 `DATABASE_URL` 解析出 `yunbot_scratch`，restore 显式写入该临时库；不会写回 `DATABASE_URL` 指向的库。
- **独占临时库**：脚本会 `DROP DATABASE IF EXISTS yunbot_scratch WITH (FORCE)`。运行前必须确认没有其他演练、诊断或人工会话使用该名字。
- **共享 PG 实例谨慎**：`FORCE` 会踢掉临时库上的所有连接。多人共用同一个 PG 实例时，必须先约定独占窗口；无法约定时只跑 `--dry-run`。
- **备份必须非空**：拒绝空文件、0 字节 sidecar、JSONL-only 目录和加密备份直读。加密备份先按与正式恢复相同的方式解密到临时文件。
- **同源要求**：备份必须来自当前 `.env` 指向的同一部署/数据库；否则行数与向量对账必然失败。
- **凭据不外泄**：脚本已对连接串密码打码；不要把 `.env`、完整 DSN、psql/docker 命令行或备份内容贴进日志、工单或聊天。

## 2. 前置条件

在**部署目录**执行（脚本从当前目录向上查找 `.env`）：

```bash
cd /home/xiaji/apps/yunbot
test -x .venv/bin/python
test -s data/backups/<backup>.sql.gz
# SHA256 sidecar 若存在则必须非空；旧备份缺失时降级为可读性校验并记录
test ! -e data/backups/<backup>.sql.gz.sha256 || test -s data/backups/<backup>.sql.gz.sha256
! pgrep -f '[d]rill_restore|[s]cratch_db'
```

此外：

- 宿主机有 `pg_dump`/`psql`，或运行 PG 的容器内客户端可用；
- `EMBEDDING_DIM` 与备份内 `vector(dim)` 一致；
- 备份对应的 schema 不高于当前代码；正式恢复的高版本 schema 需另行审批；
- 演练期间不要让另一个进程创建/使用 `yunbot_scratch`。

## 3. 标准步骤

### 3.1 选择备份并记录指纹

```bash
.venv/bin/python scripts/backup_db.py list
stat -c '%n %s bytes %y' data/backups/<backup>.sql.gz
sha256sum data/backups/<backup>.sql.gz
cat data/backups/<backup>.sql.gz.sha256   # 存在时；应与上一行摘要一致
```

要求：文件存在、大小非零、文件名与 sidecar 指向同一份备份。优先选最新成功备份；需要复现历史故障时可显式指定旧备份。

### 3.2 只读预检（不建库）

```bash
set -o pipefail
.venv/bin/python scripts/drill_restore.py \
  --dry-run \
  --file data/backups/<backup>.sql.gz \
  2>&1 | tee /tmp/yunbot-restore-drill-preflight.log
```

通过条件：退出码 0，输出包含 `verify：pg_dump` 与 `SHA256 一致`。旧备份没有 sidecar 时只能做可读性检查，应作为降级结果记录，不能写成“校验和通过”。

### 3.3 全流程演练（真实恢复）

```bash
set -o pipefail
.venv/bin/python scripts/drill_restore.py \
  --file data/backups/<backup>.sql.gz \
  --max-drift-pct 10 \
  --sample 4 \
  2>&1 | tee /tmp/yunbot-restore-drill.log
```

脚本依次执行：

1. `verify_backup`：SHA256（有 sidecar 时）+ 完整可读性检查；
2. 创建 `yunbot_scratch`；
3. `restore_database`：把 `pg_dump` 真实灌入临时库；
4. 行数对账：源库 vs 恢复库，默认容忍备份后 10% 增量；
5. 向量校验：`vector(dim)` 类型、非空率、维度集合、等距样本 md5；
6. `migrate` + `repair_schema`：从空账本重建迁移版本并通过启动修复；
7. 成功后删除临时库；失败保留现场。

### 3.4 判定通过

必须同时满足：

- 退出码为 `0`；
- 输出含 `restore 完成`（真实恢复，不是仅 verify）；
- 行数对比完成且没有超阈项；
- 向量抽查完成，维度/非空率/指纹无异常；无向量表时明确记录“跳过”及原因；
- `账本自愈：通过`；
- 输出含 `恢复演练通过` 且 `已清场`；
- `yunbot_scratch` 已不存在。

### 3.5 记录证据

每次演练至少保存：

| 字段 | 内容 |
|---|---|
| 时间 | 开始/结束时间、时区 |
| 备份 | 绝对路径、字节数、SHA256、是否最新 |
| 源库 | 打码后的 DSN 或部署标识，不写密码 |
| 恢复 | 临时库名、restore 是否真实执行、退出码 |
| 对账 | 表数量、超阈项（应为 0） |
| 向量 | 维度、非空率、样本数、指纹结论 |
| 迁移 | 账本版本、repair 结论 |
| 清场 | 临时库是否删除 |
| 日志 | 脱敏后的日志路径/摘要 |
| 结论 | `PASS` / `FAIL` / `DEGRADED`（无 sidecar/无向量表等） |

日志归档到受控运维位置；不要归档备份本体、`.env` 或含真实消息内容的 SQL。

## 4. 失败处理

1. **不要立即删除现场**：先保存脱敏日志、临时库版本、失败阶段与报错。
2. 若失败发生在 restore/对账/自愈阶段，`yunbot_scratch` 会保留，便于排查。
3. 证据保存完毕后，显式清场：

```bash
.venv/bin/python scripts/scratch_db.py drop --yes
```

4. 失败结论不得写成“备份可用”。区分：
   - `verify` 失败：备份损坏或选错文件；
   - `restore` 失败：客户端、权限、schema 或备份格式问题；
   - 行数/向量失败：备份不完整、非同源或备份后增量超阈值；
   - 自愈失败：当前代码无法从备份 schema 迁移到最新版，阻断上线。
5. 若脚本中断（Ctrl-C/超时），临时库可能仍在；按同一清场流程处理。

## 5. 无生产备份时的合成演练

开发环境允许构造**非空、含虚构数据**的备份，但必须走真实 `pg_dump` → `restore_database` 通路，不能手写一个假文件骗过 verify：

1. 在隔离开发库中执行当前 migration；
2. 插入可识别的虚构行（如 `drill-*` 标记）与至少一条非空向量；
3. 执行 `scripts/backup_db.py backup --strategy pg_dump` 生成真实 dump；
4. 记录 SHA256；
5. 让演练的源库 DSN 指向该开发库；
6. 按 §3 全流程执行。

合成演练只能证明“脚本与 schema 自愈链路可用”，不能替代生产备份演练。

## 6. 频率与触发条件

建议 cadence：

- 每月至少一次生产备份全流程演练；
- 变更备份策略、迁移、向量维度、恢复脚本后，下一次变更必须带演练；
- 发布包含数据库 migration 的版本前必须演练目标备份；
- 灾难恢复或误操作后，先恢复演练通过再宣布业务恢复。

共享 PG 实例不挂自动 timer；无法保证 `yunbot_scratch` 独占时只跑 `--dry-run`。

## 7. 与正式恢复的区别

- 演练：写 `yunbot_scratch`，源库只读，成功清场。
- 正式恢复：写 `DATABASE_URL` 指向的生产库，会 `DROP + CREATE`，必须先停机、做 pre-restore 快照并按事故流程审批。
- 备份按设计排除 `schema_migrations` 与统计/原文归档四表；演练验证的是“其余表 + 迁移账本自愈”链路。群聚合历史与原文归档的灾难恢复需另做归档回灌演练，不能据本演练宣称“全库可恢复”。

## 8. 执行记录

最近一次生产备份演练（2026-12-15，`PASS`）的脱敏证据见
[恢复演练执行记录](../review/restore-drill-20261215.md)。
