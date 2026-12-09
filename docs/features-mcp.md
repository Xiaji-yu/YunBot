# 通用 MCP 客户端

> 返回 [README](../README.md)。MCP 是通用能力扩展，不是博客专用插件；首个真实服务是 `blog.xiaji.xin`。

## 能力范围

- 传输：Streamable HTTP、SSE、stdio。
- 能力：tools、resources、resource templates、prompts、completions、列表/资源订阅。
- 服务端回调：sampling（使用当前聊天模型）、roots（仅配置白名单）、elicitation（QQ 多轮问答）。
- 动态工具：每个 `tools/call` 工具注册为 `mcp_<server>_<tool>`，保留服务端参数 schema。
- 稳定元工具：`mcp_resources_list`、`mcp_resource_templates_list`、`mcp_resource_read`、`mcp_resource_subscribe`、`mcp_resource_unsubscribe`、`mcp_prompts_list`、`mcp_prompts_get`、`mcp_complete`。
- 本地辅助：`mcp_draft`（长正文一次性草稿）、`mcp_status`（连接与能力状态）。

首版不包含 OAuth；Web 控制台提供独立的「MCP」配置页。

## 配置

默认文件：`data/state/mcp-servers.json`（0600，容器持久化目录）。可用 `AGENT_MCP_CONFIG_FILE` 覆盖。

完整示例见 [`docs/examples/mcp-servers.json`](examples/mcp-servers.json)。

最小 HTTP 配置：

```json
{
  "version": 1,
  "servers": [
    {
      "id": "blog",
      "name": "Blog",
      "transport": "http",
      "url": "https://blog.xiaji.xin/mcp",
      "headers": {
        "Authorization": "env:BLOG_MCP_TOKEN"
      },
      "enabled": true
    }
  ]
}
```

`env:NAME` 在运行时解析；也可以把 token 直接写入 0600 文件。stdio 示例：

```json
{
  "id": "local",
  "name": "Local MCP",
  "transport": "stdio",
  "command": "python",
  "args": ["-m", "my_mcp_server"],
  "env": {"MY_SETTING": "value"},
  "enabled": true
}
```

配置损坏或单个 server 连接失败只降级 MCP 功能，不阻断 bot 启动。手工修改文件后可用超管技能 `mcp_config_reload` 热重载，失败时再重启进程。

## 聊天内配置（超管私聊）

超管私聊可以直接用自然语言让 bot 增删改 MCP server，不需要登录服务器：

| 技能 | 作用 |
|---|---|
| `mcp_config_list` | 列出已配置 server（不含 token/header 值） |
| `mcp_config_show` | 查看单个 server 的端点与启用状态 |
| `mcp_config_save` | 新增或更新 HTTP/SSE server（token 省略保留、空串清除） |
| `mcp_config_remove` | 删除 server |
| `mcp_config_enable` | 启用/停用 server |
| `mcp_config_reload` | 从磁盘重载并重连 |

写操作和远端 MCP 调用一样先展示摘要，回复“确认”才落盘；落盘使用原子写 0600，随后热重载，不需要重启。聊天内只开放 HTTP/SSE，stdio（等于任意命令执行）仍需 SSH 改配置并重启。URL 会做内网/保留地址检查，命中时在确认摘要里明确警告，但不会阻止有意的内网部署。

> token 不会回显，但通过聊天发送的 token 会出现在本轮模型上下文中；优先使用 `env:NAME` 引用 `.env`，避免把长期凭据直接贴在聊天里。

## 权限与确认

- 仅 `SUPERUSERS` 可用，超管私聊和群聊均可。
- cron / unattended 轮次看不到 MCP 技能，handler 也会拒绝。
- 每次远端调用（包括只读列表/读取）都先展示摘要；同一用户在同一会话回复“确认”才执行，“取消”放弃。
- 待确认操作按 `user + chat` 隔离，TTL 180 秒，单次消费；同一会话不会覆盖旧待确认项。
- 确认摘要不显示 token；长正文只显示长度，二进制只显示文件名/大小或句柄。

## 长正文与图片

LLM 直接内联的 `content` / `text` / `body` 上限 2000 字符，超过时拒绝并引导使用草稿：

1. 模型调用 `mcp_draft(content=...)`。
2. 引擎把该工具调用中的正文从历史和日志替换为长度与 SHA-256 摘要，只保留返回的 `d_...` 句柄。
3. 后续 create/update 工具传 `content_ref: "d_..."`。
4. 确认执行时读取并一次性消费草稿；草稿文件 0600，TTL 30 分钟。

图片或其它二进制使用工作区文件引用，例如 `data_ref` / `file_ref`。handler 在工作区根约束内读取 bytes，base64 只在 MCP 调用内部出现，不进入工具参数、历史或日志。

MCP 返回的超长文本会保存到工作区 `mcp-output/`，工具结果只保留预览与路径；图片/音频资源同样落盘并返回路径，后续可用文件发送技能投递。

## Web 配置页

`/agent-web` 的「MCP」标签展示 server 列表与运行状态（连接、工具/资源/提示数量）。开启受控写入面后支持：

- 新增 / 编辑 / 删除 MCP server；
- HTTP / SSE / stdio 传输与超时、重连、roots、sampling/elicitation 开关；
- 测试连接（使用当前保存的配置）；
- Bearer token、自定义 header、stdio env 的只写不回显编辑。

保存走登录会话 + 两段确认 + 审计，并在修改前自动备份旧配置。MCP manager 在启动期装配，**保存后需重启 bot** 生效；测试连接不会修改配置文件。

## 安全与可靠性

- MCP 服务端返回始终视为不可信内容，经统一围栏后进入 prompt 和历史；超级管理员私聊也不豁免。
- `mcp_draft` / `mcp_status` 是本地结果，不按服务端内容围栏。
- 读调用遇传输失败可指数退避重连并重试一次；写调用结果不确定时绝不自动重发。
- `listChanged` 只作为刷新线索；订阅丢失后退避重连并重新发现能力。
- 停机顺序保证 MCP 活到 debounce flush 之后、memory 关闭之前。
- sampling 不读取 bot 会话历史、不传工具，token 上限 1024，超时 30 秒。
- roots 只返回 `allowed_roots` 显式配置的路径；默认空列表。
- elicitation 只询问当前发起操作的用户和会话；form 模式支持单字段直答或多字段 JSON，url 模式等待用户回复“接受”后由 SDK 接收服务端的后续完成通知。

## 博客迁移

OpenCode 中的 MCP 名称是 `ftsb`，YunBot 配置名可改为 `blog`：

1. 在 `.env` 设置 `BLOG_MCP_TOKEN`，或把原 Authorization token 写入 0600 配置。
2. 复制示例配置到 `data/state/mcp-servers.json`。
3. 重启 bot。
4. 超管私聊发送“查看 MCP 状态”，确认 `blog` 已连接且发现 14 个工具。
5. 先做只读调用与取消确认；未获额外授权不做真实创建、更新、删除或上传。
