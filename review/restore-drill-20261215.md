# 恢复演练执行记录（2026-12-15）

- **结论**：`PASS`
- **标准流程**：[恢复演练标准流程](../docs/restore-drill.md)
- **执行脚本**：`scripts/drill_restore.py`
- **部署目录**：`/home/xiaji/apps/yunbot`
- **解释器**：`/home/xiaji/apps/yunbot/.venv/bin/python`
- **开始 / 结束**：2026-12-15 21:32:03 / 21:33:27（+08:00，约 84 秒）

## 备份

| 字段 | 值 |
|---|---|
| 文件 | `/home/xiaji/apps/yunbot/data/backups/yunbot-2026-12-15.sql.gz` |
| 大小 | 187,877,290 bytes |
| 备份时间 | 2026-12-15 03:34:23 +08:00 |
| SHA256 | `e1e0d310165a4fe24d8b1546b07dbb295cbcbf3124ac4e0dfe8d5dba9578ec69` |
| sidecar | 与实算摘要一致 |
| 类型 | `pg_dump`（非加密、非空） |

## 演练结果

| 阶段 | 结果 |
|---|---|
| verify | 通过；`pg_dump`，SHA256 一致 |
| 临时库 | 创建 `yunbot_scratch`，连接串已打码 |
| restore | **真实恢复完成**（不是仅 verify） |
| 行数对账 | 8 张表对比完成，差值均在默认 10% 容忍内 |
| 向量 | 非空 `42475/42475`，维度 `[1024]`，等距抽查 4 个样本，无异常 |
| 迁移自愈 | `migrate + repair_schema dim=1024` 通过 |
| 清场 | 已删除 `yunbot_scratch` |

关键输出：

```text
[2/6] verify：pg_dump，校验和：SHA256 一致
[4/6] restore 完成
[5/6] 行数：8 张表对比完成（差值均在容忍内）
[6/6] 向量：非空 42475/42475，维度 [1024]，抽查 4 个样本
    账本自愈：通过（migrate+repair dim=1024）
已删除 yunbot_scratch
✅ 恢复演练通过：备份可用，migrate/repair 自愈 OK，已清场
```

## 事后独立核验

- `SELECT 1 FROM pg_database WHERE datname='yunbot_scratch'` => 0 行（临时库确实不存在）。
- `systemctl is-active yunbot.service` => `active`。
- `agent-demo-db-1` => `Up 9 days (healthy)`。

## 边界与未验证项

- 本次备份按设计排除 `schema_migrations` 与统计/原文归档四表；演练证明“其余 8 张表 + 迁移账本自愈”链路可恢复，**不等于全库可恢复**。
- 群聚合历史与原文归档的灾难恢复仍需另做归档回灌演练。
- 本次未做正式生产库破坏性恢复，也未验证应用服务在恢复库上的完整启动；只验证到 `migrate` + `repair_schema` 启动前自愈链路。
- 日志保存在 `/tmp/opencode/restore-drill-20261215.log`；未归档备份本体、`.env` 或 SQL 内容。
