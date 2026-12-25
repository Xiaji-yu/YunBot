# AC：飞书群聊能力对齐 QQ

**日期**：2026-12-25
**范围**：飞书群聊的群统计、群命令与个人点评；不改 QQ 现有语义。
**目标**：飞书白名单群与 QQ 群共享同一套 `agentcore.groupstats` 数据管线，并获得等价的群聊能力。

## 功能范围

1. 飞书群消息按 `FEISHU_ALLOWED_GROUPS` 白名单采集群统计；`AGENT_GROUP_STATS_ALLOWED_GROUPS` 可收窄，但不能越界；统计黑名单支持飞书用户。
2. 飞书群内 `/发言榜`、`/词云` 无需 @ 机器人即可触发；仅白名单群可用；沿用冷却、窗口、数据门槛与图片渲染；图片走飞书出站通道，失败降级文本。
3. 飞书群内 `my_group_review` skill 可用：只评当前用户，沿用门槛、冷却、周缓存、事实围栏与预算硬闸门；卡片发送失败降级文本，uncertain 不重发。
4. 平台无关的 `render_text_image`、`render_pivot_image` 对飞书开放并与 QQ 同名共存；QQ handler 不被覆盖，飞书 handler 走图片出站通道，渲染失败降级文本，uncertain 不重发。
5. 群上下文、ACL、黑名单、平台隔离与现有隐私边界不回归。

## 非目标

- 不在本轮实现飞书群管理动作（禁言/踢人）与 QQ 专属运维命令。
- 不在本轮实现周报自动推送；先打通采集、查询与个人点评。

## 验收标准

1. `tests/test_feishu_group_stats.py` 覆盖：飞书群采集、收窄白名单、越界忽略、黑名单排除、合并转发不采集。
2. 命令测试覆盖：无 @ 的 `/发言榜`、`/词云` 可触发；非白名单群拒绝；冷却生效；图片成功与 uncertain 不重发。
3. 个人点评测试覆盖：飞书普通群成员可调用；只取当前用户；数据不足不调 LLM；卡片失败降级文本。
4. 图片渲染测试覆盖：两个 skill 对飞书 schema 可见；同名 QQ handler 保留；飞书 handler 调用图片出站；渲染失败降级文本；发送 uncertain 只调用一次。
5. 既有飞书测试全通过：`tests/test_feishu_messages.py tests/test_feishu_transport.py tests/test_platform_ids_and_feishu_acl.py`。
6. 全量门禁：`pytest -q`、`ruff check .`、`ruff format --check agentcore plugins tests bot.py scripts`、`pyright`、`scripts/check_review_docs.py` 通过。
7. 文档 `docs/feishu.md` 明确新增能力、配置与限制；不提交真实凭据，不连接生产库。

## 可执行断言

```bash
.venv/bin/pytest -q \
  tests/test_feishu_group_stats.py \
  tests/test_feishu_image_render.py \
  tests/test_feishu_messages.py \
  tests/test_feishu_transport.py \
  tests/test_platform_ids_and_feishu_acl.py
```
