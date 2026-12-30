# 踩坑记录（按现象查）

> 面向部署者和日常使用者：**先按「你看到的现象」查，再看原因与处置**。
> 这里只收录本仓库线上真实发生过、且已有记录的问题；每条末尾注明出处，细节（证据、修复、回归用例）以出处为准。
> 写给开发者的通用教训见 [GENERAL-GUIDELINES.md](GENERAL-GUIDELINES.md) §6。
> 标「已修」的条目描述的是修复前的行为，升级到对应版本后不再复现，保留下来是为了排障时能对上号。

## 先查日志

多数「功能像坏了」最后都是配置没生效。排障顺序：

1. `data/logs/agent.log`（`AGENT_LOG_DIR` 可改）。
2. `agent.log` 里没有时，再看 `journalctl -u <服务名>`（容器看 `docker compose logs`）。NoneBot 框架层的报错走另一条日志通道，是否并入 `agent.log` 取决于启动顺序，这一点在 CHANGELOG 1.0.9「已知待修」中仍列为 XM-1。2026-11-04 的私聊全静默事故里，唯一的 ERROR 就只在 journald，白隐身两个多小时。
3. 先搜 `WARNING`。人格不生效、provider 配置与 `.env` 不一致这类问题，日志里每轮都会明说（见下文「人格约束不生效」）。
4. 需要时把 `AGENT_LOG_CONTENT` 临时置回 `1`，才能看到 `[msg]` / `[reply]` 正文。

## 改了配置却不生效

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 改了 `.env`，私聊 `/reboot` 之后新加的白名单群仍没反应，但老群一切正常 | `/reboot` 是进程内自替换，不重读 `.env`；旧值被原样带进新进程（2026-10-12 事故）。修复后 `/reboot` 会从文件重读，但 **systemd 的 `EnvironmentFile=` 和容器的 `env_file` 部署例外**：`.env` 在启动时进的是环境层；启动日志若出现「启动期环境漂移」WARNING，说明进程环境与 `AGENT_ENV_FILE` 指向文件同名键不一致，Web 保存可能被覆盖 | 这两种部署改 `.env` 后必须 `systemctl restart` 或 `docker compose up -d --force-recreate bot`（`docker compose restart` 不会重新注入 `env_file`），不能只 `/reboot`；按启动 WARNING 列出的键名核对并重启服务 |
| 未授权的功能完全不回话，连提示都没有 | 访问控制对未授权请求默认不回话，早期只记 DEBUG 日志，所以「配置没生效」看起来就像「功能坏了」 | 同上，先确认重启方式；现在未授权会记一条 WARNING（含会话键），去日志里确认请求到底有没有到、以什么身份到的 |
| 设置页提示 `settings rev 计算失败（yaml:某键），按未知版本处理` | 生产 `config.yaml` 缺少新增的键（2026-12-11 发现于 `agent.history_max_age_hours`） | 引擎会用默认值，不影响运行；把提示里的键按默认值补进 `config.yaml` 即可消除 |

出处：[BACKLOG §6.5](../BACKLOG.md)、[operations.md「容器部署的三条运维注意」](operations.md)、[BACKLOG §6.26](../BACKLOG.md)、[CHANGELOG](../CHANGELOG.md)（1.0.6「私聊全静默根因」、1.0.9「已知待修」）。

## 模型与 Provider

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 「主模型失效」的私聊推送里，主模型名还是很久以前 `.env` 里写的那个 | 推送文案曾从 `.env` 的 `LLM_MODEL` 取值，而实际路由以 `data/llm-providers.json` 为准（2026-12-07 事故，已修） | 已修。启动日志里的 `env 里的 LLM_* 与 data/llm-providers.json 不一致——以文件为准` 属于提示，不是故障 |
| 想换备用模型，改了 `.env` 没用 | provider 文件一旦存在就是权威值，`.env` 的 `LLM_*` 只在首次迁移时用 | 在 web「模型」标签里调整候选顺序：链首是主模型，其后依次是备用 |
| 主模型被停用后，推送或恢复通知里的模型名不对 | 通知里的两个名字曾取自不同来源（同上事故） | 已修。仍不对时，以 `model_status()` / web「模型」页显示为准 |
| TTS 报 `TTS provider 拒绝请求：HTTP 404`，随后 `TTS_SEND_FAILED` | 未单独配置 TTS 时，TTS 复用当前聊天 Provider 的地址和密钥；该服务商不提供语音接口（2026-12-11 事故，当时已 `/tts off`） | **成对**配置 `AGENT_TTS_BASE_URL` 与 `AGENT_TTS_API_KEY`，不要只改其中一个；恢复步骤见出处 |
| 推理模型回复经常是空内容，日志反复出现 `LLM empty output ... finish_reason=length` | 旧版未配置 `LLM_MAX_TOKENS` 时默认 1024，推理模型把预算耗在 reasoning 上（issue #137，已修） | 已修：未配置时 OpenAI 兼容线路省略 `max_tokens`、Anthropic 默认 8192；空正文截断会自适应提高重试预算并记录生效值与 reasoning token。仍出现时显式调大 `LLM_MAX_TOKENS` 或给 provider 设 `max_tokens` |

出处：[BACKLOG §6.24](../BACKLOG.md)、[configuration.md](configuration.md)（`LLM_FALLBACK_MODEL` 说明）、[BACKLOG §6.26](../BACKLOG.md)、[issue #137](https://github.com/Xiaji-yu/YunBot/issues/137)。

## 对话、记忆与人格

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 回复把几天前的旧话题说成「刚才」 | 会话历史窗口早期只按条数和预算截取，没有时间维度（2026-10-13、2026-11-21 两次事故，均已修） | 已修：超龄原文默认不进窗口（`agent.history_max_age_hours`，默认 72，0 关闭），窗口跨天时会标注每条消息的时间 |
| 人格要求「回复简短」却不生效 | 日志里每轮都有 `configured persona '<名字>' not found; falling back`：运行目录里没有这个人格文件，全部回退到默认人格（2026-11-17 事故，已修） | 先在日志里搜 `persona`。把人格文件放进运行时目录 `data/personas/`（不是包内目录），确认 web「人格」标签能看到 |
| 引用别人的消息提问，模型把被引用者的话记成了你本人的长期记忆 | 事实抽取曾把引用内容一并当作你的发言（2026-09-28，已修） | 已修：抽取只看你自己发出的消息。当时被污染的记录已清理 |
| 一轮里连续多次调用工具后回「这轮想得太久」 | 旧默认 `max_iterations=8` 过紧，复合任务在查询阶段耗尽步数；耗尽后只有日志/模型自述，没有稳定用户提示（issue #142，已修） | 已修：默认上限 20；剩余 ≤3 步提示模型优先完成写操作；耗尽收尾并在用户可见正文附步数上限提示（收尾为空也回含上限的兜底）。仍频繁出现时可在 web「模型与 LLM」里调大「思考步数」（`agent.max_iterations`），写入后即时生效 |

出处：[BACKLOG §6.7](../BACKLOG.md)、[BACKLOG §6.22](../BACKLOG.md)、[BACKLOG §6.21](../BACKLOG.md)、[BACKLOG §6.3](../BACKLOG.md)、[BACKLOG §6.17](../BACKLOG.md)。

## 定时任务与消息投递

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 私聊发 `/reboot`，机器人不重启，反而用聊天语气回了一句 | 重启模块没有被加载，命令落到了聊天处理链（2026-09-30 事故，已修） | 已修。当前不重启时改用 web 的重启入口，或 `systemctl restart` |
| 定时任务到点从不触发，`/cron` 也没有回应 | 调度器的装配在部分启动路径下没有接线（启动事故，已修） | 已修。复现时先看启动日志有无 scheduler 相关报错 |
| 定时推送每天都在同一时刻失败，从未成功过 | PostgreSQL 部署下，定时任务的会话标识被当成数字型会话 id 使用，整轮失败（已修）。内存实现在开发环境里不会触发，所以此前没被发现 | 已修。复现时在日志里搜 `invalid literal for int` |
| 私聊完全没有回复，日志里也只有一条框架报错 | 防抖合并环节出错后，消息被框架静默丢弃（已修） | 已修。若再出现「全静默」，先看 `agent.log` 最早的那条 ERROR |
| 只是提到了「文件」两个字，正文回复就被替换成了「文件已发送」 | 早期按关键词判断「用户要文件」（2026-10-22 事故，已修） | 已修：关键词判断已删除，是否发文件由模型按语义决定 |
| 群名片里带特殊字符的用户发言后，所有群的发言统计都停止更新 | 一条含非法字节的名片使整批写入反复失败（2026-10-20 事故，已修）。特征是日志每 30 秒一条 `群统计 flush 失败` | 已修：落库前统一清洗。若日志再次成批出现该行，按出处排查 |

出处：[BACKLOG §6.4](../BACKLOG.md)、[CHANGELOG](../CHANGELOG.md)（cron 装配、私聊静默、agent_turn 修复条目）、[BACKLOG §6.12](../BACKLOG.md)、[BACKLOG §6.11](../BACKLOG.md)。

## Web 管理页

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 做敏感操作时提示确认码无效或已过期 | 确认窗口曾是 30 秒，而去私聊取码再来回往往超过它（2026-10-25 事故，已修） | 已修：窗口改为 5 分钟，与验证码有效期一致 |
| 备份下载显示成功，但浏览器没有开始下载 | 早期把整个备份文件作为接口响应返回，大文件在手机或内嵌浏览器里会静默失败（已修） | 已修：现在改走浏览器原生下载。仍未下载时在服务器上用 CLI 备份：`python scripts/backup_db.py backup` |
| 页面直接 403、登录提示 token 无效、写面整体消失 | 多为 Web 访问范围、token 或写开关被改坏 | 只能经 SSH 改回 `.env` 并重启；改前备份在 `data/backups/config/` |

出处：[BACKLOG §6.16](../BACKLOG.md)、[operations.md「Web 设置写面：自锁与 SSH 恢复」](operations.md)、[operations.md「记录保全」](operations.md)。

## 容器与 NAS 部署

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 文字卡片、表格渲染失败，没有任何报错 | 把空卷挂到了整个 `/app/data`，镜像自带的字体目录被遮住 | 只挂 `data/` 下的运行期子目录，不要挂 `data/` 本身 |
| 容器重建或升级后，web 里配的 provider、2FA、主动联系目标都不见了 | 这些状态文件默认在容器内的 `data/` 根下，不在挂载范围内 | 按 `.env.example` 的「data/ 根单文件状态重定向」注释块，把相关文件迁到 `data/state/` |
| 绿联 Docker UI 提示「无效的配置文件」 | 其解析器不支持带默认值的变量、长格式的依赖声明等写法 | 使用 [deploy-nas.md](deploy-nas.md) §4 的最小可用配置 |
| bot 启动失败，日志报 `not a directory: Are you trying to mount a directory onto a file`、项目显示 `Project launch failed`，但 `db` 正常 | `config.yaml` 以单文件方式挂载，但首次部署时宿主机上没有这个文件，Docker 把它建成了目录 | 停项目后执行 `ls -ld /volume2/docker/yunbot/config.yaml` 确认是 `d`，再 `rmdir /volume2/docker/yunbot/config.yaml && touch /volume2/docker/yunbot/config.yaml && chmod 600 /volume2/docker/yunbot/config.yaml`（非空目录先移走内容），或删目录后上传仓库自带的 `config.yaml`；重新部署。也可用 `deploy.py docker` 预建并检测该文件，详见 [deploy-nas.md](deploy-nas.md) §1 |
| 调大停机刷新超时后，停机时反而丢消息 | 刷新超时大于容器/systemd 的停止宽限期，进程被强制终止 | 调大 `AGENT_SHUTDOWN_FLUSH_TIMEOUT` 时同步调大 `stop_grace_period`（systemd 为 `TimeoutStopSec`） |

出处：[operations.md「挂载边界」「容器部署的三条运维注意」](operations.md)、[deploy-nas.md](deploy-nas.md)。

## 自己跑测试或改数据库结构时

| 你看到的现象 | 原因 | 怎么办 |
|---|---|---|
| 跑测试后真实会话历史被清空 | 测试曾误连生产库执行了清表（已修） | 现在测试启动时会硬性拒绝与生产库相同的地址。用 `python scripts/scratch_db.py create` 生成 `TEST_DATABASE_URL` |
| 本地测试全过，提交后 CI 失败 | 本地 `.env` 或恰好存在的运行时目录泄漏进了测试进程 | 测试所需环境在用例内显式给出；本地复现时不要依赖开发机上的 `.env` |
| 新建的表结构有错，但在开发库上一直没发现 | 开发库里同名表已存在，建表语句被跳过 | 改动表结构后，在全新空库上跑一遍完整测试 |

出处：[tests/conftest.py](../tests/conftest.py)（`_guard_destructive_pg_tests` 说明）、[operations.md「Schema 迁移」](operations.md)、[GENERAL-GUIDELINES.md](GENERAL-GUIDELINES.md) §6。
