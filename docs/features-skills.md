# 工具、沙箱与权限

> 本文自 `README.md` 拆分而来（2026-10-16）；返回 [README](../README.md)。

## 配置一览

> **必配** = 不设置则该功能不可用（示例值即占位符）；**选配** = 有可用默认值或仅用于调优。全局必配见 [configuration.md](configuration.md)。

| 配置项 | 标注 | 默认 | 说明 |
|---|---|---|---|
| `SUPERUSERS` | **必配**（管理权限） | 空 = 无管理员 | 管理权限身份；私聊可用，群聊需另命中 `ALLOWED_GROUPS` |
| `ALLOWED_GROUPS` | **必配**（群聊） | 空 = 所有群不响应 | 现有群白名单；普通数字群成员命中后默认仅获得 public low 只读 agent/命令能力（显式允许群员的 `render_text_image`、`render_pivot_image` 除外），不是用户白名单 |
| `AGENT_PERMISSION_LEVEL` | 选配 | `medium` | `low` / `medium` / `high` 能力上限；superuser 私聊与白名单群内按真实级别放行，low 档纯只读；普通群成员按 low 收窄（显式允许的群员工具仍可用） |
| `AGENT_GROUP_EXTRA_SKILLS` | 选配 | 空 | 只加开已注册的 **public 且 read_only** 技能；非只读或未知项忽略并告警 |
| `WORKSPACE_DIR` | 选配 | `data/workspace` | `fs_*` / `run_command` 根目录 |
| `AGENT_KILL_CONFIRM_TTL` / `AGENT_BUILD_TIMEOUT` | 选配 | `120` / `300` | 两段确认 TTL / 构建脚本超时 |
| `AGENT_DB_CONNECT_TIMEOUT` / `AGENT_DB_TIMEOUT_MS` / `AGENT_DB_MAX_ROWS` | 选配 | `10` / `10000` / `200` | `db_query` 限制 |
| `AGENT_EXTRACT_MAX_ENTRIES` / `AGENT_EXTRACT_MAX_MB` | 选配 | `20000` / `1024` | `extract`/`pack_zip` 解压炸弹上限（条目数 / 总大小 MB） |
| `AGENT_FETCH_ALLOW_RANGES` | 选配 | 空（严格模式） | `fetch_url` SSRF 额外放行段；仅透明代理部署按需显式填写 |
| `AGENT_LOG_ALLOWLIST` | 选配 | `/var/log` | `log_tail` 允许目录 |
| `AGENT_SSH_HOSTS` + `AGENT_SSH_KEY_<名>` 或 `AGENT_SSH_PASSWORD_<名>` | **必配**（启用 `ssh_run`） | 空 = 整个功能关闭 | 内网主机清单与凭据（密码不进 argv/日志） |
| `AGENT_SSH_KNOWN_HOSTS` | 选配 | 默认路径 | 不得落在 fs 可写工作区内 |
| `AGENT_HA_BASE_URL` + `AGENT_HA_TOKEN` | **必配**（启用 `ha_*`） | 空 = 整个功能关闭 | HA 地址 / 长期令牌；令牌不进 Web 写面 |
| `AGENT_HA_PLATFORM_PRIORITY` | 选配 | 空（按平台名字典序） | 跨集成重复实体去重优先级（如 `xiaomi_home,xiaomi_miot`），保存即生效 |
| `AGENT_HELP_IMAGE` | 选配 | `1` | `/help` 图片菜单（缺 Pillow/字体自动退回文本） |
| `AGENT_SKILLS_DIR` | 选配 | `data/skills` | prompt 型（`*.yaml`）与自定义代码型（`*.py`）技能共用目录 |
| `AGENT_PROJECT_DIR` | 选配 | 自动识别源码树 | `repo_tree` / `repo_read` 的项目根；识别不到时这两项不注册 |
| `AGENT_REPO_READ_ALLOW` | 选配 | 空 | 显式放行的非公开目录（只接受目录），相对项目根；不能覆盖秘密目录门禁 |
| `AGENT_REPO_READ_DENY` | 选配 | 空 | 额外拒绝的目录，相对项目根；优先于 allow，不能用来放行密钥 |

## 工具集（skills）

模型可调用的工具按用途分组（`/skills` 可查当前可见性；`superuser` 类仅管理员可见）：

| 分类 | 工具 | 权限 | 说明 |
|---|---|---|---|
| 信息 | `search_web` | public | 联网搜索（需 `SEARCH_API_KEY`；结果带发布日期，query 不写死历史年份） |
| 信息 | `search_multi` | public | 多查询并行搜索、去重合并（一次问多个方面） |
| 信息 | `fetch_url` | public | 抓网页正文，**含逐跳 SSRF 校验与 DNS pinning**，结果按不可信数据围栏 |
| 信息 | `xiaoheihe_post` | public | 抓小黑盒（xiaoheihe.cn）帖子：标题/作者/时间/正文/图片（分享链接 302 到 JS 空壳，`fetch_url` 抓不了，走官方匿名接口 + 本地 hkey 签名） |
| 信息 | `summarize_url` | public | 抓取 + 中文摘要（先一句话概括，再列要点） |
| 信息 | `current_model` | public | 回答"你当前用哪个模型"：生效型号 + 主/备线路（降级中会说明主模型当前不可用） |
| 自我认知 | `self_capabilities` | public | 实时列出**当前轮实际可见**的 skill 与脱敏项目结构；不枚举隐藏的管理员技能 |
| 运维 | `self_environment` | **superuser** | 运行环境（容器/宿主机）、项目根、工作区、技能/日志目录、systemd 服务与版本 |
| 运维 | `repo_tree` / `repo_read` | **superuser** | 以项目根为起点的受限目录树 / 文本文件只读；默认只公开代码/文档模块，秘密目录、git 元数据与运行数据默认拒绝 |
| 信息 | `translator` / `summarizer` / `polisher` / `coder_reviewer`（prompt 技能，`data/skills/*.yaml`） | public | 互译 / 摘要 / 润色 / 代码评审 prompt 技能，即装即生效 |
| 信息 | `wiki_prts` / `wiki_blhx` | public | MediaWiki 在线直查（`AGENT_WIKI_SITES` 选启用站点）。见 [features-memory-and-kb.md](features-memory-and-kb.md) |
| 实用 | `now` / `date_calc` | public | 当前时间、星期几、日期加减、天数差 |
| 实用 | `unit_convert` | public | 长度/重量/数据/时间/速度/面积/温度换算（中英文单位） |
| 实用 | `random` | public | 抽签、随机数、骰子（2d6+3）、抛硬币 |
| 实用 | `calc` | public | 安全算术（四则/幂/取模 + sqrt/round/log 等函数白名单） |
| 实用 | `get_weather` | public | 天气查询（wttr.in），可带未来几天预报 |
| 文档 | `doc_list` / `doc_read` | public | 列出/读取本会话 7 天内上传的 PDF/文本。私聊仅 superuser；群聊每群每天 10 次解析；正文过不可信围栏，长文档本地压缩后交给模型，可按页码读原文（见 [features-messaging.md](features-messaging.md)「文档读取」） |
| 文件 | `send_markdown_file` / `send_workspace_file` | public / **superuser** | `content` = 把文本存成文件发出去；`path` = 把工作区里的文件**原样**发出去（服务端直读，不经模型、无 6000 字截断；`send_workspace_file` 是它的 superuser 别名）。群聊自动上传群文件；上传失败如实告知，**不会改成私发** |
| 图片 | `render_text_image` | public | 把文字/歌词/长文渲染成项目风格长图（纸色底、墨线面板）直接发到当前会话；支持 Markdown 标题（转为卡片内小节标题）、粗体/斜体/粗斜体、删除线、高亮、行内代码、链接、wiki 链接（`[[笔记|别名]]`）、`#标签`、无序/有序/任务列表、引用、代码围栏、Obsidian callout 与分隔线；标准 Markdown 表格（以及模型漏写 `|---|` 分隔行时自动补全的管道表格）与连续空格分隔的纯文本表格自动按固定列宽对齐，并使用浅灰表头、无外框、左对齐的卡片内嵌样式；两列键值表行数较多且宽度允许时，自动按两行一组压成四列以缩短长图，其余文字保持正文换行；Obsidian YAML frontmatter 与 `%%注释%%` 不渲染，`![[图片]]` 仅显示文件名占位、不读取本地文件，HTML 不执行；6000 字软上限（超出截断并在图内标注）、12000 字硬上限（拒绝并提示摘要/分段）、标题 100 字软截断、画布高 ≤4000px、渲染 10s 超时 + 并发闸门 2；无中文字体或渲染失败降级为文本；白名单群内普通群员可用（不标 read_only，仍串行） |
| 图片 | `render_pivot_image` | public | 对原始表格数据做分组聚合/透视，输出透视表 + 可选折线/柱状/饼图 PNG（固定 900px 宽、高 ≤4000px、PNG ≤5MB、渲染 10s 超时，与文字卡片共享并发闸门 2）；支持 1–2 个 `row_fields`、可选 1 个 `column_field`、1–3 个 `sum/avg/count/min/max` 指标；输入限制与聚合语义（含交叉表缺失显示 `—`、折线断线）见「数据透视表」说明；只绘制受控图形，不读文件、不联网、不执行公式/HTML/JS/Mermaid；渲染失败/无字体降级文本表格，多目标只渲染一次且 `IMAGE_UNCERTAIN` 不重发；白名单群内普通群员可用（不标 read_only，仍串行） |
| 音乐 | `play_music` | **restricted** | 群内语音放歌（需 `AGENT_MUSIC_API_URL` + `NAPCAT_HTTP_URL` + pysilk/ffmpeg；**群白名单硬闸**在 handler 内，未开放群调用即拒）。见 [features-interaction.md](features-interaction.md) 的「点歌 / 放歌」一节 |
| 语音 | `text_to_speech` | **restricted** | 把纯文本合成为 QQ 语音并发送（OpenAI 兼容 provider + pysilk/ffmpeg；默认关闭；群独立白名单、私聊仅管理员、cron 拒绝；正文不进历史/日志，uncertain 不重发）。见 [features-interaction.md](features-interaction.md) 的「TTS 文字转语音」一节 |
| 阶段 | `reminder_add` / `reminder_list` / `reminder_cancel` | **superuser** | 定时提醒（AC-cron-superuser-only 收窄：仅超管，私聊/群聊均可用，群友自助提醒下线；见 [features-community.md](features-community.md) 的「定时提醒」一节） |
| 阶段 | `cron_job_add` / `cron_job_list` / `cron_job_update` / `cron_job_cancel` | **superuser**（管理需 medium+） | 定时自主任务（agent_turn）：自然语言创建/查看/修改/取消自主任务（支持「每天下午2点半」「30 14 * * *」等），修改既有任务不新建副本；新增/修改支持 `targets` 多目标（最多 8 个，只跑一次 agent、逐目标投递，`partial` 禁止整轮重跑） |
| 社区 | `my_group_review` | public + group_member_allowed | `ALLOWED_GROUPS` 白名单群内普通成员可调用；群发言周点评（人格化锐评），per-user 冷却 + 完整周缓存（本周刷新）。见 [features-community.md](features-community.md) |
| 运维 | `system_status` | **superuser** | 主机概览：负载/内存/**swap 归因**/磁盘/进程/GPU/Docker（含本机信息，仅管理员） |
| 运维 | `proc_detail` / `disk_usage` / `port_check` / `service_status` / `log_tail` | **superuser** | 进程（CPU/内存/**RSS/swap**）、磁盘、端口监听、systemd 服务、日志尾部（全只读） |
| 动作 | `service_ctrl` / `docker_ps` / `docker_logs` / `docker_stats` / `docker_ctrl` / `proc_kill` / `run_build_script` / `npm_update` | **superuser** | 管理员动作类：服务/容器控制（自保护：拒 bot 自身与 DB 容器）、两段确认杀进程、构建脚本、npm 全局包更新（登记表制）；按 `AGENT_PERMISSION_LEVEL` 分档（见「权限级别与管理员动作类能力」一节） |
| 数据 | `db_query` | **superuser** | 在 `.env` 的 PostgreSQL 上执行**一条只读** SELECT/WITH，结果表格过围栏（未配 `DATABASE_URL` 即关闭；medium+ 级别） |
| 工作区 | `fs_list/read/write/mkdir/delete`、`send_workspace_file`、`run_command` | **superuser** | 沙箱工作区（low 档只有读与只读命令子集，见「权限级别」一节） |
| 远程 | `ssh_run` | **superuser** | SSH 登录 `.env` 登记的内网主机执行写死的只读诊断（见「SSH 远程只读诊断」一节） |
| 家居 | `ha_state` / `ha_capabilities` / `ha_history` / `ha_logbook` / `ha_statistics` / `ha_control` | **superuser** | Home Assistant 标准内置组件：状态/能力/历史/事件/长期统计查询与设备控制；动作按 domain 枚举、敏感域两段确认（见「Home Assistant 智能家居」一节） |
| MCP | `mcp_<server>_<tool>` / `mcp_resources_*` / `mcp_prompts_*` / `mcp_complete` | **superuser** | 通用 MCP 客户端：动态工具 + 资源/提示/补全 + 订阅/采样/roots/elicitation；每次远端调用需同一 user+chat 自然语言确认（见 [features-mcp.md](features-mcp.md)） |
| MCP 本地辅助 | `mcp_draft` / `mcp_status` | **superuser** | 长正文一次性草稿句柄 / 连接与能力状态；草稿正文不进历史与日志 |
| MCP 配置 | `mcp_config_list` / `mcp_config_show` / `mcp_config_save` / `mcp_config_remove` / `mcp_config_enable` / `mcp_config_reload` | **superuser** | 超管私聊聊天内管理 MCP server；写操作二次确认，保存后热重载；仅 HTTP/SSE，stdio 仍走 SSH |
| Skill 配置 | `skill_config_list` / `skill_config_get` / `skill_config_create` / `skill_config_update` / `skill_config_delete` | **superuser** | 超管私聊创建/修改/删除 **prompt 型** YAML 技能，写盘 0600 并热加载；`list/get` 返回的第三方 prompt 配置始终按不可信数据围栏（含 trusted 私聊），tool 型代码技能仍走 SSH 审核 |
| Shell | `run_shell` | **superuser** | `bash -c` 任意命令，**high 级专属**（见「run_shell」一节） |

MCP 相关技能仅在启动时至少有一个启用 server（MCP manager 已装配）时注册；空配置或全部 disabled 时不加载 manager，需先改配置并重启 bot。

**`fetch_url` 的安全边界**：只允许 http/https；解析后的所有 IP 必须是公网地址，
内网/回环/链路本地/云元数据（`169.254.169.254`）一律拒绝；不自动跟随重定向，
逐跳重新校验；限 2MB / 15s。抓回的正文按「不可信数据」围栏后再交给模型
（网页是典型的间接 prompt 注入载体）。

**`xiaoheihe_post` 的安全边界**：小黑盒分享链接（`api.xiaoheihe.cn/v3/bbs/app/api/web/share?...`）
实测 302 到 JS 渲染的空壳页面，`trafilatura` 抽不到正文，故本技能不走 HTML 路线，
而是调小黑盒 web/H5 端**自用的匿名 JSON 接口**（`/bbs/app/link/tree`），帖子本体在
`result.link`。边界：① link_id 用正则约束（`[0-9a-zA-Z]`，6~32 位），API 主机与路径
**硬编码**，LLM 给出的任何文本都进不了 URL 结构；② 连接前对 API 主机复用
`fetch_url` 的 SSRF 校验（内网/回环/保留段一律拒绝）；③ 匿名接口**无凭据**，
请求不带 cookie；④ hkey 签名按官方 bundle 算法**本地复算**（无浏览器/JS 依赖），
请求带官方 web 端同款公共参数；⑤ 正文过统一不可信围栏；⑥ 限 15s / 2MB / 输出
6000 字。**频次风控**：请求过于频繁时接口返回 `show_captcha`，技能会转告
「稍后再试」——按需抓取，不要拿它做轮询/监控。

> **`/reboot` 部署前提**：执行链末端是「退出进程等 supervisor 拉起」——用 systemd
> 需 `Restart=always`（`Restart=on-failure` 不会因 exit 0 重启），用 compose 需
> `restart: unless-stopped`。**裸 `nohup python bot.py &` 部署在 re-exec 也不可用时
> 重启即死亡**；那种部署请配置 `AGENT_REBOOT_CMD` 走外部命令。外部命令 spawn 后
> 有 0.5s 观察窗：子命令秒退非零（unit 名拼错、docker 未起等配置错误）会**自动
> 回退进程内 re-exec**，不再退出干等一个起不来的 supervisor。

> **`/reboot` 时序注意**：命令响应器是模块级注册，只有 bot **进程启动时**才装好。
> 所以「更新了代码后的第一次重启」只能手动做（`systemctl restart yunbot` /
> `supervisorctl restart ...`），之后 `/reboot` 和 web 重启按钮才可用、也才带上新代码。
> 症状对得上就是忘了这步：私聊 `/reboot` 没重启，反而由云崽当普通消息答了。

> **`.env` 改动何时生效**：re-exec 自替换只带进程**出生时**的真实环境变量，`.env`
> 由新进程从文件重新读（2026-10-12 修复；此前继承当前 environ，上一轮 `load_dotenv`
> 注入的旧值会熬过重启，「改 `.env` + `/reboot`」静默不生效）。**例外**：deploy 脚本
> 生成的 unit 带 `EnvironmentFile=.env`——`.env` 内容由 systemd 在 unit 启动时读入
> 环境层，改 `.env` 后要 `systemctl restart yunbot`（让它 re-read EnvironmentFile），
> `/reboot` 带过去的仍是 unit 启动时的旧值。web「全部设置」的可写键只改配置文件（`.env` / `config.yaml`）
> 本身，同样按上述规则在重启后生效。

> **重启完毕回执**：`/reboot` 重启完成后，云崽会往**同一条会话**补发一条
> 「☁️ 重启完毕，耗时 X.Xs，我回来了。」——耗时从指令生效算到新进程连上协议端
> （含宽限、停机 flush、exec、启动）。实现上是在 perform_reboot 前把「回执目标 +
> 起始时间」原子落盘到 `data/reboot-notice.json`，新进程由 bot 连接钩子一次性
> 消费（web 重启没有会话上下文，不发回执）。文件位置可用 `AGENT_REBOOT_NOTICE_FILE` 覆盖。

> **`fetch_url` 的 SSRF 连接边界**：每一跳先校验域名解析出的全部地址，再把实际 TCP 连接
> 钉到本轮校验过的 IP；Host 头与 TLS SNI 仍使用原域名，重定向逐跳重新校验与 pinning，
> 并禁用环境代理，避免 DNS rebinding 或代理侧二次解析绕过。`media.py` 的图片抓取是独立
> 链路，仍有各自的域名白名单与解析残余，不因 `fetch_url` 加固而改变。

> 透明代理（Clash 等 fake-IP）会把外网域名解析到 `198.18.0.0/15`。默认严格模式拒绝该段；
> 只有明确依赖代理且评估过内网转发风险时，才显式设置 `AGENT_FETCH_ALLOW_RANGES=198.18.0.0/15`。

**`log_tail` 只能读 `AGENT_LOG_ALLOWLIST` 指定目录下的文件（默认 `/var/log`）**，
端口检查读 `/proc/net/tcp`，服务查询只允许 `systemctl is-active/status` —— 全部只读。

## LLM 沙箱工作区（个人服务器）

`data/workspace/`（可用 `WORKSPACE_DIR` 覆盖，已 gitignore）是 LLM 的临时/缓存/产物目录。相关技能**仅管理员（SUPERUSERS）可用**：

- `fs_list / fs_read / fs_write / fs_mkdir / fs_delete`（**superuser**，群聊不可见）：读写工作区，路径锁定（`..` / 绝对路径 / 越界符号链接拒绝）。`fs_read` 单次最多返回 6000 字符（内容要进 prompt）——**要原样发整个文件用 `send_markdown_file` 的 `path` 参数（或 `send_workspace_file`）**：它由服务端直读后投递、不经过模型，因此没有这个截断；二进制与读不到的文件会如实拒绝而不是发个损坏文件
- `fs_delete`：需在聊天中回复「确认删除 XXXX」二次确认（确认码 8 位、10 分钟有效、连续输错作废）
- `run_command`：白名单命令执行（**不经 shell、逐参数校验**、20s 超时、输出流式截断、审计日志带操作者）
  - 允许：`git`(只读子命令 + 安全选项)、`grep/cat/ls/head/tail/wc/pwd`、`find`(仅搜索动作)、`curl`(GET-only https)。压缩/解压不在白名单内：解压用 `extract` 技能、打包用 `pack_zip` 技能（Python 标准库实现，2026-10-18 H1 方案 B——外部 zip/unzip/tar 退役，见下文「压缩与解压」节）
  - 只读运维命令：`ps` / `top`(须 `-b` 批量模式) / `free` / `df` / `du` / `uptime` / `uname` / `nproc` / `whoami` / `id` / `netstat` / `lscpu` / `vmstat` / `iostat` / `mpstat` 免参数；`pidstat` 走专属校验（**拒 `-e`**——sysstat 的 `-e <程序> <参数>` 会执行任意程序，其余采样 flag 按 arity 消费取值、位置参数限严格数字；`pmap` 仅 `-x/-d/-q/-p` + 数字 pid，**拒 rc 文件写面** `-n/-N/--create-rc*/-C/--read-rc*`——`pmap -n` 会在 HOME 落 `.pmaprc`——与内核地址 `-X`）；`swapon` 仅 `--show`/`-s`/`-v`（**拒 `-a/-d/-p` 与设备参数**，那是改 swap）；`systemd-cgtop` 须 `-b` 批量模式（且拒 `--machine/-M` 的独立、粘连与缩写形态，与 systemctl 同口径）；`ss` 仅展示/过滤选项（**拒 `-K/--kill`** 强断 socket、`-D` dump 文件）；`systemctl` 仅 `is-active/is-enabled/is-failed/status/show/list-units/list-unit-files/list-jobs`（拒 `--host/-M` 跨机）；`journalctl`/`dmesg`/`hostname` 仅只读选项（拒 `--file/--root/--directory/--rotate/--vacuum-*`、`dmesg -C/-c/-w`、位置参数改主机名）
  - **已禁用**：`python3` / `node` / `npm`（任意脚本 ≈ 任意代码）、shell 组合与命令替换、`find -exec/-delete`、`git --ext-diff/-c/--output`、`curl -o/-T/-d/-H` 等一切可写文件/上传/执行外部程序的参数
  - **没有 kill 与 systemctl 动作类子命令**（restart/stop/mask/edit…）：重启本服务请发 `/reboot`（superuser 直执行，含 C→B→A 三段式退路）；杀掉 LLM 沙箱进程的执行权不可回退，刻意不放行；服务/容器控制走动作类 skill（medium+，见「权限级别与管理员动作类能力」），任意命令仅在 high 档的 `run_shell`
  - 含路径分隔符（`/` 与 `\`）的参数 resolve 后必须仍在工作区内；子进程使用最小化环境变量（不继承 API key）
  - **配置注入防护**：仅校验「命令 + 参数」不足以防住「命令读取配置文件」这条路径，额外做了三层封堵——
    (1) `HOME`/`USERPROFILE`/`CURL_HOME` 指向工作区之外的专用沙箱目录，且 `GIT_CONFIG_GLOBAL`/`GIT_CONFIG_SYSTEM` 指向空设备、`GIT_CONFIG_NOSYSTEM=1`；
    (2) 所有 `git` 调用前缀注入 `-c` 覆盖（`core.fsmonitor`/`core.pager`/`diff.external` 等），`git diff` 追加 `--no-ext-diff`；
    (3) 若工作区仓库声明了**可执行外部命令的驱动**（`.gitattributes` 的 `filter=`、`filter.*.clean/smudge/process`、`diff.*.command/textconv`、`include.path`），直接拒绝在该仓库执行 `git` 并说明原因（fail-closed）
  - > 安全声明：以上是纵深防御而非硬隔离。git 的配置驱动执行面较宽，第 (3) 层是「拒绝已知形态」而非完备证明。**根治方案是容器/独立低权用户运行**，部署时建议配合 Docker 使用。

## 自我认知与项目目录（self_capabilities / self_environment / repo_*）

模型本来就能看到本轮工具 schema，但“看得见工具名”不等于“知道自己部署在哪、项目怎么组织”。这组 skill 把自我认知做成**按需查询的事实层**，system prompt 只加调用规则，不每轮注入整份项目介绍。

- `self_capabilities`（public）：从注册表实时生成当前用户/群可见的技能清单，因此新增、卸载、改权限后不会残留过期说明；同时返回不含绝对路径的脱敏项目结构。
- `self_environment`（superuser）：返回容器/宿主机、项目根、当前目录、工作区、技能/人格/任务/日志目录、systemd 服务或容器标识、应用版本。不返回 API key、数据库地址、主机 IP。
- `repo_tree`（superuser）：`path` 为相对项目根路径（默认 `.`），`depth` 限 1~3，条目与字符都有上限；受限项连名字也不显示。
- `repo_read`（superuser）：只读项目根内常见文本文件，限 256KB / 12000 字符；二进制拒绝，内容由引擎按不可信数据围栏。

项目根默认从 `agentcore` 包位置推导，只有识别到 `agentcore/ + bot.py` 源码树才启用 `repo_*`，避免把 site-packages 当根；源码部署通常不用配置，异常布局用 `AGENT_PROJECT_DIR` 显式指定。

默认只公开 `agentcore/`、`plugins/`、`tests/`、`docs/`、`scripts/` 与顶层非秘密文本；其它顶层目录必须由 `AGENT_REPO_READ_ALLOW` 显式放行（只接受目录）。无条件拒绝 `.aws/`、`.config/`、`.ssh/`、`secrets/`、`private/`、`backups/` 等秘密目录，以及 `.env*`、`config.yaml/yml`、私钥/证书、数据库、日志、`.git` 与 `data/` 运行数据子目录；拒绝绝对路径、`..` 越界和指向项目外的符号链接。`AGENT_REPO_READ_DENY` 可额外声明拒绝目录（优先于 allow）；allow/deny 都不能覆盖秘密文件与秘密目录门禁。

> `WORKSPACE_DIR` 不会被扩大成项目根：`fs_write` / `fs_delete` / `run_build_script` 仍只拥有原工作区。项目浏览是独立只读能力，不改变现有写入边界。

## 压缩与解压（extract / pack_zip，个人服务器）

外部 `zip` / `unzip` / `tar` 已于 2026-10-18（REVIEW-6745556..d730827 H1，方案 B）整体退出
`run_command` 白名单：历轮 4 个 H（`zip -T/-TT` 命令注入、tar 扫描超限告警放行、
`--strip-components`/`unzip -j` 展平、通配符 archive 名）全部出生在「Python 侧预扫描 vs
外部工具真实解压行为」的语义鸿沟里。现改由标准库实现的两个技能承担（仅管理员、medium+）：

| 技能 | 行为 |
|---|---|
| `extract`（**superuser**） | 解压工作区内的 zip / tar(.gz/.bz2/.xz) 到工作区子目录（默认 `<包名>_extracted`）。**两遍法**：先全量校验条目（穿越 / 绝对路径 / 盘符 / `.git*` 配置段 / 符号链接·硬链接·设备条目 / 条目数与总大小上限），零落盘；全部通过才写盘 |
| `pack_zip`（**superuser**） | 打包工作区目录为 zip（`name` 必须是工作区根下的单纯文件名）。不跟随符号链接；包内条目权限位固定 0600 |

**执行位从根上消失**：解压产物一律文件 0600 / 目录 0700（不看包内权限位）——「LLM 内容 →
可执行文件」的转化器不再存在，需要执行请让管理员手工 `chmod`。上限防解压炸弹：
`AGENT_EXTRACT_MAX_ENTRIES`（默认 20000 条）、`AGENT_EXTRACT_MAX_MB`（默认 1024 MB）。
条目名回显过 safety 围栏（压缩包来源不可信）。


## SSH 远程只读诊断（ssh_run，个人内网设备）

不在家里也想让云崽看一眼内网机器（OpenWrt/iStoreOS 小主机、NAS）时，用 `ssh_run`：

```bash
# .env（未配置 = 整个功能关闭，fail-closed）
AGENT_SSH_HOSTS=myserver=root@10.0.0.2:22
AGENT_SSH_KEY_MYSERVER=/home/you/.ssh/id_ed25519   # 私钥路径（推荐）
# 或 AGENT_SSH_PASSWORD_MYSERVER=——  密码经环境变量注入 sshpass，不进 argv/日志
```

- **host 只能来自 `.env`**：LLM 无法指定主机，也没有 SSRF/内网漫游面；未登记的 alias 一律拒绝
- **远程命令写死**：action 仅限 `free / uptime / hostname / uname / ps / ps_mem / top / meminfo / cpuinfo / disks / mounts / dmesg / logread / netstat / ifconfig / services / users`——全部只读。ssh 会把命令交给**远端用户 shell** 执行，因此这里不容许任何字符串插值（自由拼命令 = 把远端 RCE 权交给 LLM）
- **没有 shell 语义**：远端管道（`dmesg | tail`）写死在代码里，LLM 不能自己拼 `|`、`;`、`>`
- 连接参数：`BatchMode=yes`（禁交互）、`ConnectTimeout=5`、`StrictHostKeyChecking=accept-new` + 专用 `data/ssh/known_hosts`（TOFU：首次连接自动登记并在输出里留 Warning，之后严格校验——刻意**不设** `LogLevel=ERROR`，那会把这条首连 Warning 一起吞掉）、`-F /dev/null`（不读 bot 自己的 ssh config）、`IdentitiesOnly=yes`；输出 20s 超时 + 8KB 截断
- 私钥权限过宽（group/world 可读）会按未配置处理并记 WARNING；`AGENT_SSH_KNOWN_HOSTS` 可改 known_hosts 位置（不得落在 fs 可写工作区内——那里可被预埋 host key，配置了会拒绝执行）
- **输出按不可信内容处理**：远端主机的回显（dmesg/logread 等）进 prompt 前过 `safety.py` 围栏——失陷设备构造的提示注入无法直接驱使后续工具调用
- > 如实披露：`accept-new` 的**首次**连接可被同网段攻击者 MITM（换来一次远程只读命令执行权）；要收紧就预置 known_hosts 指纹。**不要把密码贴进聊天**——密码应待在 `.env` 里

## Home Assistant 智能家居（ha_*，标准内置组件，仅管理员）

`ha_*` 是 YunBot 标准内置组件，由 `agentcore/skills/builtin.py` 在启动时统一注册，
不需要从 skill 市场安装，也不是 `data/skills/*.py` 自定义技能。连接配置来自 `.env`；
**两项都配置才启用，缺任一即整体关闭（fail-closed）**，因此新部署不会默认连接任何 HA。

让管理员在 QQ 里查家里设备状态、历史与统计、开关灯/插座，不需要暴露 HA 到公网：

```bash
# .env（两项都配才启用；缺任一 = 整个功能关闭，fail-closed）
AGENT_HA_BASE_URL=https://ha.example.com   # 最终地址；不跟随重定向
AGENT_HA_TOKEN=eyJhbGciOi...               # HA「长期访问令牌」
AGENT_HA_PLATFORM_PRIORITY=xiaomi_home,xiaomi_miot  # 可选：跨集成重复实体优先级
```

- **权限**：`ha_state` / `ha_capabilities` / `ha_history` / `ha_logbook` / `ha_statistics` / `ha_control` 均为 `superuser`（schema 过滤 + handler 复查）；`ha_control` 另需 `AGENT_PERMISSION_LEVEL` ≥ `medium`（`low` 档不注册）。superuser 私聊可用；在群里仍只限 `ALLOWED_GROUPS` 白名单群
- **连接参数只来自 `.env`**：LLM 无法指定地址（没有 SSRF/内网漫游面）；token 不进日志、不入返回值、不走 Web 写面。`AGENT_HA_BASE_URL` 必须是 `http/https` 且不带凭据/查询串，非法配置记 WARNING 并整体禁用；技能不跟随重定向（3xx 直接报错，请把地址配成最终地址），REST 与 WebSocket 均不读取系统代理环境变量，避免凭据经过代理
- **实体范围**：不再设置实体登记表，合法 `entity_id`（`domain.object_id`）均可查询；`ha_control` 仍只允许 domain/action 与参数字段白名单中的操作
- **查询工具**：`ha_state` 当前状态（精确 `entity_id` 单查；否则支持 `domain` / `query` / `device_class` / `area` 过滤与 `limit` / `offset` 分页，`query` 不区分大小写匹配 `entity_id`、`friendly_name`、设备名、区域名与实体注册表别名，支持按分隔符分词、省略分隔符粘连（如 `bedroomtemp`）和拼写容错；`area` 先精确/包含匹配，再按近似名称匹配并提示可用区域。先过滤再格式化，按精确/前缀/包含/分词/近似相关性排序，隐藏实体降权并标注；结果行附带设备、区域与隐藏标记。不传任何筛选/分页参数时只返回各 domain 数量与示例摘要，避免倒出上百条状态。返回信息包含范围总数、当前范围数、匹配数、本次显示数与剩余数，超长单条记录以省略标记截断并尽量保留来源/冲突尾注，按行截断并提示下一步 `query` 或 `offset`；无匹配时给出近似候选与可用 domain）；`ha_capabilities` 实体能力与各 domain 支持的服务（支持同样的筛选/分页参数，可执行动作摘要始终在最前面，只为实际出现且受支持的 domain 请求 service）；`ha_history` 详细状态历史；`ha_logbook` 事件/自动化日志；`ha_statistics` 长期统计。设备名/区域/别名匹配通过 HA WebSocket `config/area_registry/list`、`config/device_registry/list`、`config/entity_registry/list` 读取并缓存 5 分钟，权限不足或 WebSocket 不可用时回退为仅按 `entity_id` / `friendly_name` 匹配（`area` 过滤会明确报不可用）。历史/日志单实体、默认 24h、上限 31 天；统计单实体、默认 24h、上限 366 天，支持 hourly/daily/monthly。时间参数必须带时区 ISO8601，拒绝未来/倒置/超窗请求。历史与事件记录走 HA REST API，统计通过本地 HA 的 WebSocket `recorder/get_statistics_metadata` 解析 statistic_id，再用 `recorder/statistics_during_period` 获取；Recorder 未记录的实体没有历史，统计按实体类型提供的 measurement 返回
- **动作按 domain + action + 字段枚举**：覆盖灯/开关/风扇/温控/窗帘/门锁/场景/媒体播放器等常见域，参数按动作白名单校验类型、范围和枚举；`ha_control` 接受 `data` 对象（旧 `value` 亮度参数兼容），未知字段拒绝。没有任意 service、template、fire_event 或 set_state 调用面
- **敏感域两段确认**：`lock` / `cover` / `alarm_control_panel` / `climate` / `scene` 首次调用只返回确认码（120s 有效，与完整参数绑定），带同一确认码且参数完全一致地二次调用才执行；一次确认只消费一次。确认码不进入日志与持久化会话历史（仅当前轮模型上下文可用），确认码签发/消费/拒绝均留审计
- **控制结果不确定性**：`ha_control` 的 POST 超时、连接错误、5xx、2xx 非 JSON 或空 2xx 响应返回 `uncertain:`；引擎对非只读技能在本轮停用该工具并禁止重试，避免重复开锁/触发场景。4xx 等可确认失败仍按普通错误返回
- **跨集成重复实体去重**：`ha_state` 列表/关键词查询与 `ha_capabilities` 读取实体/设备/区域注册表，按物理设备身份 + 能力合并不同集成平台（如 `xiaomi_home` 与 `xiaomi_miot`）的重叠实体。物理设备优先用规范化 MAC 等稳定标识（设备 `connections`/`identifiers` 或状态属性 `mac`）；双方都没有稳定标识时才使用严格的 `(manufacturer/model, area, device name)` 匹配，仍不能确认或 MAC 不同则不合并。`sensor` 按 `(domain, device_class, unit_of_measurement, 实体名称/原实体名归一标识)` 分能力（无名称时退回 `entity_id`），其他 domain 按 domain + `original_name`/`entity_name`/功能名匹配并同样以 `entity_id` 兜底，避免同设备多探头或多通道被误合并；某平台独有实体保留。`AGENT_HA_PLATFORM_PRIORITY` 指定首选平台，首选缺失或状态为 `unavailable`/`unknown` 时回退下一套；两套均有效且数值不同时保留首选并标注来源与另一平台值（如 `〔来源=xiaomi_home；xiaomi_miot=17.2°C，数值不同〕`）。注册表权限不足或 WebSocket 不可用时不做去重并明确提示；精确 `entity_id` 查询与 `ha_control` 不去重，两个平台的实体仍可直接查询/控制
- **结果过围栏**：设备上报的状态、friendly_name、属性、历史与日志属于设备侧可控文本，技能内用 `safety.fence_untrusted` 包裹后再返回；`ha_state` / `ha_capabilities` 单次输出上限 4000 字符：能力输出优先保留动作与实体摘要、分页 offset 持续推进，极端超长时以显式省略标记截断；超长单条记录以 `…（已省略）` 截断并尽量保留跨平台冲突/来源尾注

## 数据透视表渲染（render_pivot_image）

`render_pivot_image` 接收**原始表格数据**和透视配置，在服务端完成分组聚合后输出一张
透视表 PNG，并可附带折线图 / 柱状图 / 饼图。它是独立 public 技能，与
`render_text_image` 分工：纯文字/长文卡片用后者；表格汇总、分组透视和图表用前者。

- **输入**：`columns` 1–12 个不重复列名（每个 ≤40 字）；`rows` 1–200 行，每行长度等于列数，
  单元格只能是字符串/数字/`null`（字符串 ≤60 字，单元格总字数和 ≤12000）；`title` 可选
  （超 100 字截断并标注）；`row_fields` 1–2 个维度；`column_field` 可选 1 个交叉列（不能与
  `row_fields` 重复，列分组最多 6 个）；`values` 1–3 个指标，每项为
  `{field, agg, label?}`，`agg` 限 `sum/avg/count/min/max`；存在交叉列时只能有 1 个指标；
  `chart_type` 可选 `line/bar/pie`，省略则只渲染透视表。
- **聚合语义**：空白/`null` 维度统一显示为 `（空）`；分组保持输入中首次出现的顺序；已有分组
  没有有效数值时 `sum=0`、`count=0`、`avg/min/max=None`；交叉表中不存在的组合聚合结果为
  `None`（表格显示 `—`，折线断线，柱状图不画柱）；参与数值聚合的非空值必须是有限数字
  （拒绝布尔值、非数字字符串、NaN/Inf、绝对值 >1e15）；行分组最多 30 个，图表系列最多 6 条，
  饼图最多 8 个扇区且要求单指标、无交叉列、无缺失值、无负数和非全零。
- **绘制**：纯 Pillow 黑白灰报告，固定 900px 宽、高 ≤4000px、PNG ≤5MB、渲染超时 10s，
  与文字卡片共享并发闸门（每进程 2 个）；折线缺失值断线、柱状缺失不画柱、饼图跳过零值；
  仅支持上述图表，不含堆叠/横向柱图、环形图、面积图、散点图、多图拼版、公式或排序。
- **安全与降级**：不读取本地文件、不联网、不执行用户公式、不渲染 HTML/JS/Mermaid；单元格
  仅作为纯文本绘制。无字体、渲染失败、超时、图片过大、无可用 bot 或发送确定失败时，降级为
  可直接发送的 Markdown 文本表格（最多 2000 字并标注截断）；多目标任务只渲染一次、逐目标
  发送，目标撤销跳过并记回执，发送结果未知（`IMAGE_UNCERTAIN`）绝不重发。`render_text_image`
  与 `render_pivot_image` 共享单轮成功投递上限 3 次：达到上限后移除图片工具 schema 并提示模型
  直接用文字收尾，继续调用会被拒绝，本轮累计 2 次拒绝则中止循环，避免模型反复改写正文连续
  发图。日志只记规模和结果，不记录原始单元格内容。
- **权限**：`permission=public`、`min_level=low`，并通过注册元数据 `group_member_allowed=True`
  显式允许 `ALLOWED_GROUPS` 白名单群内的普通数字成员看到和调用（`render_text_image` 同样启用）；
  只影响真实白名单群，不开放私聊、非白名单群或 `__cron_multi_group__` 伪群；仍保持
  `read_only=False`，不会与其他工具并行执行。

## 入口、群白名单与三道门禁

- **agent 管理权限面向 `SUPERUSERS`**，不存在普通用户白名单。superuser 私聊可直接
  使用 agent，不受 `ALLOWED_GROUPS` 限制；superuser 在群里也**只**在现有
  `ALLOWED_GROUPS` 白名单群内可用 agent。白名单为空时所有群（包括
  superuser 所在的群）都不响应。
- **普通群成员在 `ALLOWED_GROUPS` 群内可进入 agent**，默认仅获得 `permission=public`、
  `read_only=true` 且 `min_level=low` 的技能（如网页搜索、基本信息查询）。唯一显式窄例外是
  代码注册时声明 `group_member_allowed=True` 的 public low 工具（当前为
  `render_text_image`、`render_pivot_image`）：仅真实白名单群内可见，不开放私聊或 cron
  伪身份，仍按 low handler 级别执行且保持 `read_only=False` 不并行。写技能、`run_shell`、
  `run_command`、管理技能及
  medium/high 技能均不可见、不可执行；handler 内的实际级别固定为 low，不读取全局
  medium/high。普通用户私聊不可用，非白名单群不可用；`ALLOWED_GROUPS` 是群白名单，不是
  用户白名单。
- **QQ 命令管理权限面向 `SUPERUSERS`**：普通数字群成员在 `ALLOWED_GROUPS` 群内
  仅可用 `min_level=low` 且 `read_only=true` 的命令（如 `/help`、`/status`）；
  medium/high 命令、写命令与私聊命令一律拒绝（黑名单静默）。superuser 私聊与
  群内都按 `AGENT_PERMISSION_LEVEL`；superuser 群内必须命中 `ALLOWED_GROUPS`，
  high 档可使用 high 写/执行技能，low 档纯只读。QQ 命令当前均按 medium 及以下校验（无
  额外 high 门槛命令）；写/管理命令仅 superuser 且命中白名单群可用，`/2fa`、`/skill`
  等 private_only 命令保持私聊专属，不随群内权限级别放开。
- 一次工具调用经过三道门禁：**入口 ACL**（谁能在哪个会话使用 agent）→
  **registry 可见性/执行检查**（where 轴与 permission）→ **handler 身份与能力
  复查**。模型给出的参数、自称的身份或提示词内容都不能改变授权。
- superuser 私聊与白名单群内都按 `AGENT_PERMISSION_LEVEL` 放行：**high 档包含
  high 专属写/执行技能（如 `run_shell`、`run_command`），medium 档可使用
  medium 写/执行技能，low 档纯只读**。群内放宽只针对已确认的 superuser；
  群白名单、技能 permission 与 handler 复查仍各自生效；`/2fa` 与 `/skill`
  等明确的私聊专属命令不随级别放开。
- `AGENT_GROUP_EXTRA_SKILLS` 只加开已注册的 **public 且 read_only** 技能；
  非只读或未知技能忽略并告警。它不会绕过群白名单，也不是用户白名单。
- **QQ 空间能力见 [features-messaging.md](features-messaging.md#nonebot-消息管理)**：
   SnowLuma `1.14.15-node` 起支持 `get_qzone_msg_list` / `send_qzone_msg` /
  `delete_qzone_msg`；本版仅暴露 superuser 的列举、文字/图片发送与删除技能，
  发送默认仅自己可见，写操作失败不重试。其他协议端未实测前不得声称可用。

## 权限级别与管理员动作类能力（service_ctrl / docker_* / proc_kill / run_build_script）

服务器操作类技能（运维查询、工作区、动作类、ssh、db）**只对 `SUPERUSERS` 开放**：
普通用户的工具 schema 里根本没有这些技能，幻觉调用也只会得到「unknown skill」——
不存在「权限不足」提示去确认能力存在。公共技能（搜索/网页/计算/天气/提醒/点歌等）
不受此约束。级别只调节**管理员**的能力上限：

```env
AGENT_PERMISSION_LEVEL=medium   # low / medium / high，缺省 medium，改后重启生效
```

| 级别 | 管理员可用能力 |
|---|---|
| **low** | 纯只读：ops 查询（proc/disk/port/service_status/log_tail）、`docker_ps/logs/stats`、`fs_list/read`、`run_command` **只读子集**（curl 拒绝）、`ssh_run`、`system_status` |
| **medium**（缺省） | low 全部 + `fs_write/mkdir/delete`（删除保留聊天确认码）+ `run_command` 全白名单 + `service_ctrl`/`docker_ctrl`（restart/start/stop）+ `proc_kill`（两段确认）+ `run_build_script` + `npm_update`（登记表制全局包更新，见下）+ `db_query` |
| **high** | medium 全部 + `run_shell`（`bash -c` 任意命令，见下） |

动作类细节（medium+）：

| 能力 | 行为 |
|---|---|
| `service_ctrl` | `restart/start/stop` 任意 systemd 服务，执行后回报 `is-active` 状态；**自保护**：拒绝 bot 自身的 unit（从 `/proc/self/cgroup` 识别；裸 nohup/容器部署识别不到则无此保护） |
| `docker_ctrl` | `restart/start/stop` 任意容器；**自保护**：拒绝 `PG_CONTAINER`（bot 的数据库容器）与 bot 自身容器（id / ≥12 位前缀 / docker ps 映射的**名字**三种形态都认——REVIEW-de09478..workdir M6） |
| `docker_ps` / `docker_logs` / `docker_stats` | 容器列表 / 容器日志尾部（最多 200 行）/ 容器资源用量快照（CPU%/内存/网络/磁盘 IO，`--no-stream` 一次性快照非实时曲线），low+ 即可用，命令与参数由代码写死 |
| `proc_kill` | **两段确认**杀进程：首次调用只返回确认码与目标 pid 清单，带确认码二次调用才发信号；拒绝 pid 1 与机器人自身；一次最多 10 个进程；确认码 `AGENT_KILL_CONFIRM_TTL` 秒内有效（默认 120） |
| `run_build_script` | 执行工作区 `scripts/<name>.sh` 下**你预先写好的**脚本；参数禁 shell 元字符、路径限工作区内；超时 `AGENT_BUILD_TIMEOUT` 秒（默认 300）；输出过围栏。**内容权边界**（REVIEW-de09478..workdir M1）：同档 `fs_write` 可写 `scripts/`，因此脚本内容对 LLM 并非完全封锁——但 `fs.write` 的 0600 原子写会剥掉执行位，解压产物也一律 0600（extract 技能，2026-10-18 起），LLM 侧不存在「内容→可执行文件」的转化通路；真实防线是 medium 档起步 + superuser 双层闸 + 围栏。需要完整构建环境故继承进程环境变量（与 `run_command` 的最小环境不同） |
| `npm_update` | 更新**登记在册**的 npm 全局包（`AGENT_NPM_GLOBAL_PACKAGES`，逗号分隔；**空 = 技能不注册**）。包名只能精确选、不能拼（含 GitHub shorthand 如 `deepseek-ai/dsh`）；执行 `npm update -g <包>`，`dry_run=true` 只预演。**真实 HOME**（尊重 `~/.npmrc` 的 prefix/registry——与 `run_command` 的沙箱 HOME 相反：沙箱化会让 npm 回落默认 `/usr/local`，装错位置或 EACCES）且**不强制 `--ignore-scripts`**（登记即信任上游账号；全局 CLI 常靠 postinstall 装平台二进制）；90s 超时杀整个进程组、输出过围栏、最小 env（不泄漏 LLM key）。写入全局 prefix **不保留旧版本，不可回退** |

- **为什么从「目标白名单」改成级别制**（2026-10 管理员决策）：目标白名单在单人
  自用部署里维护成本高、收益低；级别制 + 自保护（bot 自身/DB 容器不可被硬停）
  + 管理员专属（普通用户不可见）覆盖了原 fail-closed 的真实意图。原
  `AGENT_SYSTEMCTL_UNITS` / `AGENT_DOCKER_CONTAINERS` / `AGENT_KILL_PATTERNS` /
  `AGENT_BUILD_SCRIPTS` 四键已移除
- **机器人自身的重启仍走 `/reboot`**（三次校验 + 退路 + 完成回执），`service_ctrl`
  对自身 unit 直接拒绝
- 输出/日志均按不可信数据过 `safety.py` 围栏后才进 prompt（服务输出与构建日志是
  间接注入载体）；`run_build_script` 为让构建拿到完整环境**继承**进程环境变量
  （脚本内容可信 + 参数受控，两者叠加后不引入新的 LLM 可控风险面）

## npm 全局包更新（npm_update，登记表制）

```env
AGENT_NPM_GLOBAL_PACKAGES=deepseek-ai/dsh   # 逗号分隔；空 = 整个技能不注册
```

模型可调用 `npm_update(package, dry_run)`：把登记在册的 npm 全局包更新到最新
（`npm update -g <包>`；`dry_run=true` 只预演）。典型场景：更新自己装的 CLI 工具。

- **登记即授权**：包名只能从 `.env` 登记表精确选，LLM 不能拼——与 `ssh_run` 的
  host 白名单同信任模型。GitHub shorthand（`user/repo`）同样支持，但它**不走
  registry**：供应链信任 = 上游 GitHub 账号，且版本不被 lockfile 钉死
- **刻意与 `run_command` 相反的两个取舍**：① **真实 HOME**——`~/.npmrc` 里的
  prefix（如 `~/.npm-global`）、registry、auth token 必须被尊重，沙箱化 HOME 会
  让 npm 回落默认 `/usr/local`（装错位置 / 非 root EACCES）；② **不强制
  `--ignore-scripts`**——登记动作即信任该包及其上游账号，且全局 CLI 常靠
  postinstall 装平台二进制，强制忽略会把它搞坏。对应地，项目级 `.npmrc` 注入面
  不存在（global 安装不读 cwd 的项目配置）
- **不可回退**：写入 npm 全局 prefix 且不保留旧版本；要回退得自己记住版本号重装
- **其余底线**：90s 超时（到点杀整个进程组）、输出 4000 字符截断 + 过围栏、
  最小 env（PATH/HOME/locale，不泄漏 LLM key）、审计日志带 uid 与命令全文
- **分工**：项目内依赖更新走 `run_build_script`（管理员预写脚本）；任意 npm 操作
  仍只在 high 档 `run_shell`

## run_shell（high 级专属）

`AGENT_PERMISSION_LEVEL=high` 时注册 `run_shell`：用 `bash -c` 执行任意命令行
（仅管理员）。这是「沙箱无任意命令」不变量的**唯一显式例外**，底线只剩三道：
120s 超时（到点杀整个进程组）、输出截断（8KB/4000 字符）、审计日志（uid + 命令
全文）。**最小环境执行**——不继承 bot 进程的完整环境，`echo $LLM_API_KEY` 拿不到
密钥（需要完整环境的构建场景走 `run_build_script`）。管道/重定向由 bash 解释，
白名单与路径遏制不适用——误操作不可回退，只建议可信管理员在 high 档使用。
工作区目录（`WORKSPACE_DIR`，缺省 `data/workspace`）不存在时会按需创建——它是
命令的 cwd，全新部署漏建目录不再让每次执行都 spawn 失败。

## 只读数据库查询（db_query）

在 `.env` 的 `DATABASE_URL` 指向的 PostgreSQL 上执行**一条只读** SELECT/WITH 查询并
返回结果表格（仅管理员）。单条 SELECT/WITH + 只读事务（`SET TRANSACTION READ ONLY`
级别的最终闸）、危险函数黑名单纵深、行数与输出长度上限、结果按不可信数据过围栏；
`AGENT_DB_CONNECT_TIMEOUT`/`AGENT_DB_TIMEOUT_MS`/`AGENT_DB_MAX_ROWS` 可调，
未配置 `DATABASE_URL` 时功能关闭（绝不连接默认库）。

## 自定义工具型技能（data/skills/*.py）

除 prompt 型（`*.yaml`，见「工具集」表，`/skills` 管理）外，还支持**代码型**用户
技能：在 `AGENT_SKILLS_DIR`（默认 `data/skills`）放 `*.py`，暴露模块级
`register_skills(registry)` 即生效——用来接自己的 API（典型：Home Assistant
控制、自建站管理后台）。**管理界面就是文件系统**（`skillinstall` 不管 `.py`），
**改文件重启生效**（无热重载，与 `.env` 心智一致）。启动结束日志一行汇总
`local skills: N loaded (…), M skipped (…)`——「技能没生效」的第一诊断入口
（同名冲突另有冲突点 WARNING，直接给出被拒的技能名）。

```python
# data/skills/ha_light.py
import json
import os
import urllib.request

HA_URL = os.environ.get("HA_URL", "http://homeassistant.local:8123")
HA_TOKEN = os.environ.get("HA_TOKEN", "")  # 凭据只走 .env（已 gitignore）


def register_skills(registry):
    @registry.register(
        "ha_light",
        "开关指定灯。entity_id 形如 light.living_room；on=true 开、false 关。",
        {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string", "description": "如 light.living_room"},
                "on": {"type": "boolean", "description": "true=开，false=关"},
            },
            "required": ["entity_id", "on"],
        },
        permission="public",
        read_only=False,
    )
    async def ha_light(args):
        if not HA_TOKEN:
            return "未配置 HA_TOKEN（.env），功能关闭。"
        body = json.dumps({"entity_id": args["entity_id"]}).encode()
        req = urllib.request.Request(
            f"{HA_URL}/api/services/light/turn_{'on' if args['on'] else 'off'}",
            data=body,
            headers={
                "Authorization": f"Bearer {HA_TOKEN}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return f"HA 响应 {resp.status}"
```

**凭据纪律（与内置技能同一套规矩）**：API key / 令牌只经 `os.environ.get` 从
`.env` 读——技能文件在 git 里，tool call 参数全量落 `agent.log`，两者都不是
key 该待的地方（未配置时像 `search_web` 那样返回友好文案，别抛栈）。固定 base
URL 不是凭据，写文件无妨；内网设备（HA / 自建后台多在 `192.168.x.x`）**不能**
走 `fetch_url`（内网地址一律拒绝），必须像上面这样在自有 skill 里直连。控制类
技能照 `ssh_run` 先例：`permission="superuser"` + handler 内 `is_superuser`
复查；外部 API 返回值进 prompt 前过 `safety.fence_untrusted` 围栏。

**安全边界**（实现 `agentcore/skills/local.py`）：① 拒绝覆盖已占用技能名——
内置或先加载的自定义技能同名即拒，**冲突点直接 WARNING 明示技能名**（加载器
再报所在文件；防本地 `ssh_run.py` 静默顶掉内置提权），两个自定义文件同名则
字典序先者生效；② 技能目录（解析符号链接后）落在 fs 可写工作区
（`WORKSPACE_DIR`）内 → 拒绝加载全部 `.py`——否则聊天内容可经 `fs_write` 预埋
代码，下次启动即执行；③ 坏文件（import 失败 / 缺 `register_skills` / 注册抛异常）
WARNING 跳过，不阻断启动；④ 默认 `read_only=False`（引擎据此决定一步内多工具
调用能否并行，副作用类绝不能并行），真无副作用者模块内显式
`registry.mark_read_only("名字")`。

> **信任模型**：`data/skills/*.py` 与「改本仓库源码 / 装 NoneBot 插件」同信任级，
> 由部署者完全自担——加载器**不做沙箱、不管依赖**（import 失败即跳过）。
> 想分享给别人的「能力」可以跟踪入库（opt-in 形态与内置技能一致），
> 自家设备表 / 后台 action 表这类**数据**留在本地 `.py` + `.env`。


## 聊天内配置（超管私聊）

除下面的确定性命令外，超管也可以直接用自然语言让 bot 管理 **prompt 型**技能：说“帮我建一个每日总结技能，提示词是……”，模型会调用 `skill_config_create`；修改/删除同理。落盘位置仍是 `AGENT_SKILLS_DIR` 下的 `*.yaml`（0600），提交后立即热加载。

安全边界：

- 只允许 `type=prompt`，不接受聊天内容写 `data/skills/*.py`（那等于任意代码执行）。
- `permission` 只允许 `public` / `superuser`；`guest=true` 只能用于 `public`。
- 名字按 `RE_NAME` 校验，描述 ≤500 字、提示词 ≤20000 字；不能覆盖代码注册的内置工具。
- 聊天内自然语言配置不下载远端文件；第三方链接安装只走下方确定性的 `/skill <URL>` 命令，不能由模型自行发起。

## 第三方 SKILL.md 一键安装（超管私聊）

超管私聊发送单个 `SKILL.md` 的公网地址即可安装。机器人只解析 YAML frontmatter 中的
`name` / `description`，把 Markdown 正文转成项目自己的 prompt 型技能；**不执行
scripts/、不安装依赖、不解压目录**。来源文件里的 `permission` / `guest` 声明会被忽略，
实际范围只由安装命令决定。

```text
/skill https://example.com/SKILL.md                          # 默认 private，仅私聊
/skill https://example.com/SKILL.md --public                 # 所有用户私聊可用
/skill https://example.com/SKILL.md --public --group         # 并群聊可用
/skill <名称>                                                # 只查看当前范围
/skill <名称> --public --group                               # 修改生效范围
/skill rm <名称>                                             # 卸载
```

- 安装、卸载、改范围都只允许**超级管理员私聊**；群聊里的超管同样拒绝。
- `--private` = 仅超级管理员私聊；`--public` = 所有用户私聊。`--group` 必须显式指定，
  不会随 `--public` 自动放开群聊。
- 修改范围时不带权限参数只显示现状，不修改任何配置。
- 名称统一为小写，连字符转下划线（最长 64）；描述 ≤500 字、正文 ≤20,000 字、
  文件 ≤256KB。安装失败不留下半个文件，热加载失败会回滚。
- 下载复用文档下载器的逐跳 SSRF 校验与 DNS pinning；临时文件自动清理，落盘 YAML 为 0600。
- 信任模型：安装者默认已人工评审内容。但安装器仍不信任文件自封权限，也不把远端内容
  当可执行代码；链接本身必须指向公网地址。

## 技能管理命令

| 命令 | 权限 | 说明 |
|---|---|---|
| `/skills` | 白名单用户 | 模型当前可见的工具；非 superuser 只列自己可用的名字（隐藏技能名不枚举） |
| `/skill catalog` | 白名单用户 | 可安装目录（固定内置预设，当前 4 个 prompt 型） |
| `/skill install <name>` | superuser | 从目录安装 prompt 型技能（tool 型拒绝：工具必须由代码注册） |
| `/skill list` | superuser | **已安装清单**：按介质分两组——prompt 型（`*.yaml`，含名称/描述，即时生效）与代码型（`*.py`，仅文件名，重启后生效） |
| `/skill uninstall <name>` | superuser | 卸载 prompt 型技能（`.py` 请直接删文件 + 重启） |
| `/skill info <name>` | superuser | 已安装 prompt 型技能的详情（含权限串） |
| `/skill <URL> [--public\|--private] [--group]` | superuser 私聊 | 一键安装第三方 SKILL.md，默认 private、仅私聊 |
| `/skill <名称> [--public\|--private] [--group]` | superuser 私聊 | 不带参数查看范围；带参数修改生效范围 |
| `/skill rm <名称>` | superuser 私聊 | 卸载已安装的 prompt 型技能 |

第三方链接安装只接受上节的单个 `SKILL.md` 地址，并由超管在私聊主动发出确定性命令；
不允许 `.py` 链接、目录包或自动依赖安装。远端 prompt 会进入 system prompt，因此
安装者必须先评审内容。既有 `/skill catalog/install/list/uninstall/info` 子命令继续可用，
`/skill <URL>` 与 `/skill rm <名称>` 为新增入口。
