# 飞书消息平台适配层（v1）

本仓库在同一进程内同时支持 QQ（OneBot v11）与飞书自建应用。两个平台共享
`plugins/agent_runtime` 的 Agent 引擎、记忆、人格、知识库、预算、工具注册表
与调度器；各自有独立适配层与身份空间：

- QQ 身份保持裸 ASCII 数字（用户/群）。
- 飞书用户规范化为 `feishu:<open_id>`，群规范化为 `feishu-group:<chat_id>`。
  环境变量里可写裸 ID 或带前缀形式，加载时会统一归一化；非法空值/多余冒号会
  被拒绝并告警（fail-closed）。

## 1. 飞书开发者后台准备清单

以下步骤以飞书开放平台控制台当前界面为准（不同租户/版本的入口名称可能略有
差异）。凭据只写入本机 `.env` 或秘密管理工具，**禁止提交仓库**。

- [ ] 创建企业自建应用（得到 App ID 与 App Secret；只在本机填写）
- [ ] 在「应用能力」中启用 **机器人**
- [ ] 在「事件订阅」中选择 **使用长连接接收事件**（不要选 Webhook）
- [ ] 订阅事件：`im.message.receive_v1`
- [ ] 在权限管理中按控制台实际 scope 名称申请并发布（需管理员审批）：
  - 读取/接收用户发给机器人的单聊消息（如 `im:message.p2p_msg:readonly`）
  - 读取群聊中 @ 机器人的消息（如 `im:message.group_at_msg:readonly`）
  - 读取群内全部消息（群上下文缓冲与群统计需要；如 `im:message.group_msg`）
  - 以应用身份发送消息（如 `im:message:send_as_bot` / `im:message`）
  - 下载消息中的图片等资源（如 `im:resource`）
  - 读取群信息（如 `im:chat:readonly`）
  - 如需在日志/提示中显示成员姓名，可按需申请通讯录只读权限；未申请时由
    事件里已有信息或 open_id 回退
- [ ] 发布应用版本（权限/事件变更后必须重新发布并等待生效）
- [ ] 把机器人拉入指定的**测试群**（群内 @ 机器人需 @ 真实机器人；`@所有人`
  不触发）
- [ ] 若企业后台限制外部群/特定部门，确认测试群与测试成员在可用范围内

> 上述 scope 名称仅作对照提示，具体以开发者后台显示的权限项与审批说明为准。
> 没有「群内全部消息」权限时，机器人只能在被 @ 时收到消息，群上下文缓冲不会
> 有未唤醒消息。

## 2. 环境变量示例

只写入本机 `.env`（占位符，禁止真实凭据入库）：

```env
# 仅当两项均非空时启用飞书适配层；缺一项静默跳过，不影响 QQ
FEISHU_APP_ID=cli_xxxxxxxxxxxxxxxx
FEISHU_APP_SECRET=your-app-secret

# 飞书超管 open_id（逗号分隔；裸 ID 或 feishu: 前缀均可）
FEISHU_SUPERUSERS=ou_xxxxxxxxxxxxxxxx

# 飞书群 chat_id 白名单（逗号分隔；留空 = 不响应任何飞书群）
FEISHU_ALLOWED_GROUPS=oc_xxxxxxxxxxxxxxxx

# 飞书用户黑名单（逗号分隔；命中静默拒绝，superuser 豁免）
FEISHU_BLOCKED_USERS=

# 复用现有配置
AGENT_WAKE_WORDS=小助手,助手
AGENT_GROUP_CONTEXT=1
AGENT_GROUP_CONTEXT_LINES=10
AGENT_GROUP_CONTEXT_TTL=900
AGENT_TURN_TIMEOUT=180
AGENT_DEBOUNCE=3

# 出站可靠性加固（v2.1.1）：单会话在途+排队上限，超限不调用引擎
FEISHU_OUTBOX_QUEUE_MAX_PENDING=64
# 处理中消息表情；关闭后仅走纯文本回复
FEISHU_PRESENCE=1

# 群统计（opt-in）：与 QQ 共用同一套聚合/渲染管线
AGENT_GROUP_STATS=1
# 可选：只统计部分飞书群；留空 = 继承 FEISHU_ALLOWED_GROUPS
AGENT_GROUP_STATS_ALLOWED_GROUPS=
# 统计黑名单：支持 QQ 数字或 feishu:<open_id>，排除其它机器人
AGENT_GROUP_STATS_BLOCKED_USERS=
```

> `AGENT_TURN_TIMEOUT`、`AGENT_DEBOUNCE`、`AGENT_VISION*` 等是既有配置，语义与
> QQ 共享。
> Web 设置页可编辑全部 5 个飞书键，`FEISHU_APP_SECRET` 只写不回显。

## 3. 白名单与超管语义

- **启用条件**：`FEISHU_APP_ID` 与 `FEISHU_APP_SECRET` 均非空。缺失时只记一次
  非敏感日志并静默跳过飞书适配层，QQ 侧不受影响。
- **私聊**：仅 `FEISHU_SUPERUSERS`（归一化 `feishu:<open_id>`）中的用户可用；
  未授权私聊按统一 deny 文案拒绝，黑名单用户静默拒绝（不回复）。
- **群聊**：群必须在 `FEISHU_ALLOWED_GROUPS` 白名单内；群内普通成员可以通过
  @机器人（或 mention open_id 命中机器人自身）或 `AGENT_WAKE_WORDS` 自定义
  唤醒词触发。超管在群里同样必须命中群白名单。未触发消息只进入群上下文
  缓冲，不调用引擎。
- **黑名单**：`FEISHU_BLOCKED_USERS` 命中者在私聊/群聊均静默拒绝；superuser
  命中黑名单时豁免（防止误拉黑锁死）。拒绝文案复用 QQ `acl.deny` 的统一文案。
- **技能权限**：QQ 专属技能（OneBot 文件/图片发送、语音点歌/TTS、提醒/定时
  推送、文档/文件读取、QQ 管理动作等）在飞书会话中 schema 不可见且
  execute 硬拒绝；中性技能（计算、时间、搜索、网页抓取、知识库、工作区读写、
  运维只读、HA、`render_text_image`、`render_pivot_image` 等）按统一
  AccessPolicy 对飞书开放。两个图片渲染 skill 与 QQ 同名，但注册表按平台
  分发独立 handler：QQ 走 OneBot，飞书走 `OutboundImage`。技能权限的白名单/
  级别语义与 QQ 一致：飞书超管并集自 `FEISHU_SUPERUSERS`，群白名单并集自
  `FEISHU_ALLOWED_GROUPS`。
- **群统计**：`AGENT_GROUP_STATS=1` 时，飞书白名单群的消息进入与 QQ 共用的
  聚合管线；`AGENT_GROUP_STATS_ALLOWED_GROUPS` 可收窄但不能越界，
  `AGENT_GROUP_STATS_BLOCKED_USERS` 支持 `feishu:<open_id>`。合并转发整条不采集。

## 4. v1 能力与限制

已支持：

- 纯文本对话（私聊 / 白名单群 @ 或唤醒词触发），长回复使用飞书 SDK 纯文本
  分块发送；普通文本出站仅 `OutboundText`，不渲染 Markdown/卡片/文件。
- 图片渲染 skill：`render_text_image`（文字/长文卡片）与 `render_pivot_image`
  （数据透视表/图表）对飞书开放，白名单群普通成员可用；复用 agentcore 渲染器、
  共享并发闸门、10 秒渲染超时与 5 MiB 图片上限，图片经专用 `OutboundImage`
  通道发送，渲染或确定性发送失败降级文本，`uncertain` 不重发。
- 入站图片：仅处理 `type=image` 的资源；`AGENT_VISION=1` 时才经飞书资源接口
  下载，校验数量/单图与总量预算/MIME 魔数/超时，复用现有 `data:` URI 与
  `extra_images` 约定。关闭识图时不下载、不送图；失败或超限记录非敏感日志并
  降级文本回合。
- 单层引用回复：读取 `InboundMessage.reply` 的 `message_id/text/sender_id`；
  缺文本时通过 `fetch_message` 限时补取，失败忽略引用；截断 300 字，以不可信
  引用围栏注入并标注发送者/机器人自身锚点；不递归引用链，不进入事实抽取。
- 群上下文缓冲：所有非自身群消息（含未 @、未授权、黑名单）先写入共享
  `group_context`，按 `feishu-group:<chat_id>` 隔离；仅在无引用的裸唤醒注入
  不可信围栏，不进入事实抽取。
- 群统计命令：白名单群内 `/发言榜`、`/词云` 无需 @ 机器人即可触发；沿用
  冷却、上一完整周/滚动 7 天窗口与数据门槛，图片经飞书出站通道发送；
  发送失败降级文本，`uncertain` 不重发。
- 个人点评：白名单群普通成员可 @ 机器人说「点评我一下」等，由 LLM 调用
  `my_group_review`；只评当前用户，沿用门槛/冷却/周缓存/事实围栏/预算硬闸门，
  卡片发送失败降级文本。
- 防抖合并：短信/图片/最新消息元数据在共享 `Debouncer` 中合并；引擎在主事件
  循环执行，受 `AGENT_TURN_TIMEOUT` 总超时约束，异常/超时/空回复回退
  `[echo] ...`（与 QQ 约定一致）；日志不输出正文与凭据。
- 同会话出站保序：`outbound_queue.py` 将普通回复、群命令、图片通道与超管通知
  统一按会话串行发送，不同会话仍可并行。`FEISHU_OUTBOX_QUEUE_MAX_PENDING=64`
  是该会话正在发送与排队的合计上限；已满时不调用引擎，拒绝的回复以
  `failed/outbox_queue_full` 记账。引擎调用仍受既有并发上限约束，队列只保序、
  不重排、不重发，等待队列的时间不额外计入引擎超时。取消排队中的调用方
  只取消自身，不会连带取消同会话正在发送的前序回复；前序发送失败或被取消
  也不会阻断同会话后续发送。
- 跨重启事件去重：`seen.py` 以 `(app_id, event_type, event_id)` 为唯一键，
  在 SDK 桥接之后、handler 之前 `claim`，正常返回（含 ACL 拒绝、群命令、入防抖
  队列）后 `done`；只有副作用前的异常才 `release`，引擎失败/超时不自动重跑。
  并发投递只允许一个 claim；记录 TTL 24 小时，磁盘最多保留 10,000 条，启动
  及定期清理过期项。默认文件 `data/state/feishu_seen.sqlite3`（目录 `0700`、
  文件 `0600`、WAL），只存事件标识、状态与时间，不存正文；损坏文件隔离到
  `.corrupt-ns` 并告警。SQLite 打开或写入失败时当前事件丢弃、不调用引擎，
  不影响 QQ。去重是幂等标记而非持久消息队列，崩溃前未完成的事件不补跑，
  已合并但尚未处理的消息仍可能丢失。
- 处理中表情：`FEISHU_PRESENCE=1`（默认）时，仅 ACL 通过且确要调用引擎的回合
  对最终合并锚点添加 `TERMINATING` 消息表情，正常/异常/超时退出尽力移除；
  取消时移除转有界后台任务，由停机 `drain` 等待，不延长回复总时限。添加与
  移除各有 5 秒独立超时；接口缺失、拒绝或回执无 `reaction_id` 时降级，
  不写 outbox、不重发。关闭开关后不调用表情接口。channel 通过启动时的
  惰性 getter 解析，transport 就绪后即可添加表情。
- 出站三态记录：`sent` / `failed` / `uncertain` 写入 `agentcore.outbox`（只记
  target/outcome/ref/无正文 detail）；单次发送外层 30 秒超时，超时按
  `uncertain` 处理且绝不重发，SDK 层强制 `RetryConfig(max_attempts=1)` 禁止自动重试。
  停机队列 drain 超时时未完成发送记 `uncertain/shutdown_cancelled`，不重发。
- 停机：共享生命周期先 scheduler drain，再 quiesce 飞书入站（保留出站通道），
  然后双平台 debounce flush、MCP/stats/archive/growth、memory 关闭，最后在
  extra_closers 阶段关闭 channel 与 lark 线程资源；两平台 shutdown 钩子共用
  同一幂等入口。

明确不支持（v1 范围外）：

- 文件/语音/视频/合并转发消息不下载、不解析（仅保留为文本占位清理或忽略）；
  普通对话出站仍仅纯文本，群统计、个人点评与图片渲染 skill 走专用图片通道，
  不支持通用出站图片/文件/卡片/富文本。
- 不支持交互卡片回调、表情回应事件、合并转发展开、`@所有人` 触发。
- 不安装 QQ `RoundContext`；QQ 专属命令/路由（`/reboot`、`/update` 等）仍只
  走 QQ 侧。
- 通用流式卡片/交互审批/Pairing 不在当前范围（P4）；普通对话仍只发送纯文本，
  处理中反馈用消息表情模拟，不是 Typing 消息类型。

## 5. 长连接排障

- **启动日志**：未配齐 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 时只出现一次
  「飞书适配层未启用…已静默跳过」，属正常跳过；QQ 仍正常启动。
- **独立线程/事件循环**：飞书长连接在独立线程与独立 asyncio loop 中启动，
  显式绑定 `lark_oapi.ws.client.loop`，入站事件只经
  `asyncio.run_coroutine_threadsafe` 桥回主 loop；不要在 lark 回调线程直接
  跑 engine/DB。启动会等待真实 WS 建连信号（`channel.is_ready` 或 SDK 的
  `_ws_client._conn`），建连超时/延迟失败不会误报为可用。
- **启动失败隔离**：channel/凭据/网络失败只把飞书标记为不可用，不抛到全局
  阻断 QQ；日志只含异常类型，不打印 app_secret、token、消息正文。SDK 日志级别
  固定为 ERROR，并对 WS URL 中的 `access_key` / `ticket` 等临时凭据脱敏。
- **重连日志**：出现「飞书长连接重连中 / 已恢复」说明 WS 层自动重连在运行；
  若长时间反复重连，检查服务器出网、DNS、代理、应用是否已发布以及长连接
  事件订阅是否启用。
- **收不到群消息**：确认机器人已在测试群、已订阅 `im.message.receive_v1`、
  已申请「群内全部消息」权限并发布；普通消息只进群上下文，必须 @机器人或
  命中唤醒词才会回复。
- **群内 @ 不触发**：确认机器人身份已成功解析（日志中应有 bot identity）；
  确认消息 mention 的 open_id 是机器人自身，或 `mentioned_bot=True`。
- **发送失败**：查看日志 `飞书回复投递完成 outcome=...` 与
  `agentcore.outbox` 账本（`AGENT_OUTBOX_FILE`，默认
  `data/state/outbox.jsonl`）；`uncertain` 不会自动重发，需人工确认后处理。
- **去重文件异常**：`data/state/feishu_seen.sqlite3` 损坏会隔离为
  `.corrupt-ns`，开启后新事件重新 claim；SQLite 打开/写入失败时当前事件
  静默丢弃并告警，应检查目录/文件权限与磁盘空间。不要删除正在使用的库来
  “修复”重复消息；该文件仅含事件标识，可按备份策略清理。
- **表情未显示/残留**：确认后台已授予消息 reaction 权限；回执缺
  `reaction_id`、接口超时或 SDK 拒绝时本轮降级，主回复不受影响。取消路径
  可能留下表情直到后台清理完成。

## 6. 真机联调清单（私密凭据 + 测试群）

1. 本机 `.env` 填入真实 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`（不提交、不贴
   到聊天/日志），把测试账号 open_id 写入 `FEISHU_SUPERUSERS`，测试群
   chat_id 写入 `FEISHU_ALLOWED_GROUPS`；重启 bot。
2. 启动日志确认出现飞书适配层启用与长连接启动日志；无凭据/正文泄露。
3. 用非超管账号私聊机器人：应收到统一拒绝文案；黑名单账号应静默无回复。
4. 用超管私聊：发送文本、提问（验证记忆/人格/中性技能）、长文本触发分块；
   确认回复锚点正常、日志无正文。
5. 在测试群发普通消息（不 @）：机器人不回复；再 @机器人提问：回复且能把
   刚才群聊上下文纳入理解（确认群上下文未进入事实抽取）。
6. 在测试群发送自定义唤醒词 + 文本：触发回复；发送 `@所有人`：不触发。
7. 发送图片（开启 `AGENT_VISION=1`）：模型能识别；再发超大/损坏图片：日志
   记录校验失败并降级文本，不崩溃。
8. 引用一条消息再提问（包括引用机器人自己的消息、引用缺正文消息）：
   验证围栏、发送者/自身锚点与 300 字截断。
9. 断开网络/重启机器人后恢复：观察重连日志；重投同一事件时不应重复调用
    引擎（可检查 `feishu_seen.sqlite3` 与回合日志）；离线期间不保证补发消息。
10. 模拟发送超时/失败：检查 outbox 中 `uncertain` 记录且没有自动重发，确认
    群/私聊没有重复消息。
11. 长时间提问：处理中应出现/消失消息表情；设为 `FEISHU_PRESENCE=0` 后不应
    有任何表情调用。测试环境让处理超过 `AGENT_TURN_TIMEOUT`，确认回退回复
    与清理在时限内完成。
12. 同时启用 QQ 与飞书：验证共享记忆/人格/知识库只初始化一次，QQ 原有命令、
    Web 总览与健康检查不回归。
