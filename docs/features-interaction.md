# 人格、语音与总览面

> 本文自 `README.md` 拆分而来（2026-10-16）；返回 [README](../README.md)。

## 配置一览

> **必配** = 不设置则该功能不可用（示例值即占位符）；**选配** = 有可用默认值或仅用于调优。全局必配见 [configuration.md](configuration.md)。

| 配置项 | 标注 | 默认 | 说明 |
|---|---|---|---|
| `AGENT_CONFIG` | 选配 | `config.yaml` | 行为配置（人格文件、阈值）路径 |
| `AGENT_PERSONA_GROWTH_INTERVAL` / `_MAX_CHARS` | 选配 | `30` / `500` | 成长层轮数阈值（`0` = 关闭）/ 字符上限 |
| `LLM_MODELS` / `LLM_MODEL` / `AGENT_MODEL_PROBE_TIMEOUT` | 选配 | 空 / `.env` 值 / `20` | 候选池（`模型[@base_url[|api_key]]`，逗号分隔）/ 活跃位 / 切模型前的探测超时（秒） |
| `AGENT_MUSIC_API_URL` + `NAPCAT_HTTP_URL` | **必配**（启用点歌） | 空 = 不注册该 skill | 缺一不可 |
| `NAPCAT_HTTP_TOKEN` | **必配**（协议端开启 HTTP 鉴权时） | 空 | 协议端 HTTP 令牌 |
| `AGENT_MUSIC_ALLOWED_GROUPS` | **必配**（启用点歌） | 空 = 全部拒绝 | 点歌群白名单（fail-closed） |
| `AGENT_MUSIC_AUDIO_HOSTS` / `_MAX_DOWNLOAD_MB` / `_MAX_SECONDS` / `_COOLDOWN` / `_COMMANDS` / `_CACHE_DIR` / `_CACHE_MB` | 选配 | `music.126.net` / `20` / `300` / `15` / `点歌,放歌` / `data/cache/music` / `200` | 域名白名单 / 下载与时长上限 / 冷却 / 意图提示 / 缓存 |
| `AGENT_TTS_ENABLED` | 选配 | `0` | TTS 总开关；关闭时不注册 `text_to_speech` |
| `AGENT_TTS_VOICE_PROBABILITY` | 选配 | `0` | 普通聊天回复自动改为语音的概率（0–100）；`/tts on|off|N` 即时修改 |
| `AGENT_TTS_BASE_URL` / `AGENT_TTS_API_KEY` | 选配（独立 provider 时必配） | 空 = 复用 active OpenAI provider | TTS endpoint / Bearer key；URL 与 key 不进 Web 普通写面 |
| `AGENT_TTS_MODEL` / `AGENT_TTS_VOICE` | 选配 | `stepaudio-2.5-tts` / `wenrounvsheng` | 模型与默认音色；需服务端支持 |
| `AGENT_TTS_ALLOWED_GROUPS` | **必配**（启用群聊 TTS） | 空 = 全部拒绝 | 独立群白名单，不继承 `ALLOWED_GROUPS` |
| `AGENT_TTS_MAX_CHARS` / `_ACCOUNT_COOLDOWN` / `_USER_COOLDOWN` | 选配 | `300` / `10` / `30` | 单次 Unicode 字符上限 / 账号与用户冷却秒数 |
| `AGENT_TTS_GROUP_DAILY_CHARS` / `_GLOBAL_DAILY_CHARS` | 选配 | `3000` / `10000` | 每群 / 全局每日字符配额；0=不限 |
| `AGENT_TTS_PROVIDER_TIMEOUT` / `_DEADLINE` / `_MAX_AUDIO_MB` | 选配 | `30` / `60` / `5` | provider 超时 / 总截止时间 / 音频大小上限 |
| `AGENT_TTS_USAGE_FILE` | 选配 | `data/state/tts-usage.json` | 跨进程用量账本；0600 原子写，损坏 fail-closed |
| `AGENT_WEB_TOKEN` | **必配**（挂载 Web 总览） | 空 = 整个面不挂载 | 首次登录初始密码；首次登录强制在 Web 修改，新密码摘要存 `data/state/web-password.json`（不随 `/update` 覆盖）；改后初始 token 失效 |
| `AGENT_WEB_WRITE` / `AGENT_WEB_ALLOW_CIDRS` | 选配（受控写入面） | 空 | 缺一不可才挂载写面（写面开启时登录需 2FA） |
| `AGENT_WEB_SESSION_TTL_MIN` | 选配 | `720`（12 小时，下限 5） | 登录会话有效期，过期重新登录；改后重启生效 |
| `AGENT_DASHBOARD_URL` / `AGENT_DASHBOARD_TOKEN` / `AGENT_DASHBOARD_TIMEOUT` | 选配（看板部署在别处时必改 `_URL`；`_TOKEN` **必配**（本机概览出图）） | `http://127.0.0.1:8282` / 空 / `8` | 看板地址与只读令牌（`_URL` 不设置回落同机默认地址） |
| `AGENT_POKE_ENABLED` / `AGENT_POKE_COOLDOWN` | 选配 | `1` / `30` | 戳一戳开关与冷却 |

## 人格系统（Persona）

`agentcore/personas/` 下每个 `.md` 文件定义一种人格，frontmatter 提供元数据，正文是注入给模型的行为指南：

```markdown
---
name: fortune_teller
description: 玄学顾问人格
default: false
---

现在你是一位温和专业的玄学顾问。……（注入 system prompt 的行为指南）
```

- 用户级切换，选择结果持久化到 PG（`user_state` 表；内存模式进程内保留）
- 命令：`/persona`（查看）、`/persona use <名字>`、`/persona reset`
- **群人格（2026-10-20）**：每个群可配置独立人格（`group_persona` 表，群内共享、
  优先级最高）。群聊里 `/persona` 命令**仅 SUPERUSERS 可用、只作用于本群**；
  非超管静默 + 日志。未配置群人格的群回落到用户选择 / 全局默认；私聊行为不变。
  web「人格」标签可直接配置群人格（两段确认 + 审计，立即生效）
- 目录可用环境变量 `PERSONAS_DIR` 覆盖；新增人格 = 放一个新 md，然后 `/persona list` 即可看到
- 默认人格 = md 的 `default: true`（多个时按名称排序取第一个）；可用 `PERSONAS_DEFAULT=<名字>`
  本地覆盖（写在 `.env`，不入库；空白或名字不存在时回退 md 默认）——适合私有
  人格（`.gitignore` 的 md）当默认而不改仓库内置文件
- **Web 导入（2026-10-20）**：agent-web「人格」标签可直接导入/编辑/删除——
  表单填名字/描述/正文（或选 `.md` 文件自动解析 frontmatter 预填），
  两段确认后落盘到人格目录（原子写 0600，同名覆盖自动备份旧文件到
  `data/backups/personas/`），保存即刷新缓存（`/persona list` 立即可见）。
  正文上限 20000 字（每轮进 system prompt，防爆 token 预算）；`default: true`
  的人格**拒删**（防默认兜底丢失，先把别的设为默认再删）。写面门禁同其它
  写入功能（`AGENT_WEB_WRITE=1` + CIDR + 登录会话），未开启时列表可看、操作报错
- **注入方式**：人格设定置于 system prompt 最前并声明「贯穿每次回复、优先于任何通用助手身份」，
  工具工作流之后另有「语气与风格始终遵循人格」的收尾约束——人格存在时不再出现
  「你是一个有帮助的 AI 助手」这类通用声明（实测：无条件通用声明会把模型在人格弱时
  拉回"标准客服"；同一算命人格去掉后语气明显更自然）
- **全局说话方式层（2026-12-25）**：在人格与工作流之后、群聊/私聊块之前的静态段加入
  「说话方式」——先接话不写「好的，我来帮你 / 希望这能帮到你」等客服开场收尾，口语直接、
  不复述问题、不重复固定起手词、长度跟场合走；有自己的判断（二选一直接选，不两边打圆场、
  不迎合改口），少用「不是……而是……」这类对仗套壳和总结腔；闲聊不堆 Markdown 标题/
  加粗/emoji/长列表，只有步骤、清单、代码、对比才分点，对方只是吐槽或分享时不急着给方案；
  不确定直说；长期记忆/摘要/知识库只作内部参考，不主动说「根据记忆」或泄露内部字段。
  块首声明不改变人格设定、以人格为准，整块保持静态以保住 prompt cache。
  同步重写出厂 `assistant.md`（去掉「通用 AI 助手 / 有问必答 / 条理清晰」定位，改为口语自然、
  像朋友交流）。注意出厂模板只在首启或缺文件时播种，已有运行时
  `data/personas/assistant.md` 不会自动覆盖，需手动编辑或通过 Web 人格页保存新版
- 人格文件的设计惯例：`fortune_teller` 是**话题触发型**（平时保持普通助手语气）；
  想要「全程带性格」的扮演型人格，直接在 md 正文里写死日常语气与口癖即可
  （注入模板不做区分，怎么写就怎么演）
- **长度与节奏也归人格**（2026-10-24）：`yun.md` 原先只有一句「能一句话说清的绝不三句话，
  但该展开时不吝啬笔墨」——后半句是模糊授权，模型默认选"展开"。实测近 45 天 601 条
  回复中位 252 字、**43% 超过 300 字**（出站会把 >3 段合成一张合并转发卡片，视觉上更重）。
  对比 `DeepSeek.md`：它靠 40 多处硬约束 + 12 组「你不要 / 你可以」对照把话压短；
  叙事型人格只写性格、不写长度，就会话痨。现在 `yun.md` 自带三档长度（闲聊 20–80 字 /
  解释 80–300 字 / 明确要求或代码排错才放开）与对照示例，引擎侧两句同步改：
  私聊「可以适当详细」→「按人格设定的长度」，群聊「简洁、有条理」→「简洁、口语化，
  只有步骤/清单/代码才分点」（"有条理"会诱导分点，同样的内容视觉体积翻倍）。

## 人格成长层（per-user 关系成长）

除了固定人设，bot 还能**按用户各自成长**——每个用户与 bot 的相处关系独立演化：

- **触发**：每个用户的对话轮数计数达阈值（`AGENT_PERSONA_GROWTH_INTERVAL`，默认 **30 轮**）后，
  后台回顾该会话近 50 条历史，LLM 提炼「关系成长」提议
  （称呼偏好 / 共同经历——不记客观事实，那归长期记忆）
- **确认**：提议以确认码形式**私聊推送管理员**（SUPERUSERS）：如认可回复
  `确认成长 XXXXXXXX`（10 分钟内有效），成长层才会写入；**未经确认不生效**
  ——每次成长都经管理员过目，防人格漂移。确认门**仅 SUPERUSERS** 可过
  （`AGENT_PERSONA_GROWTH_INTERVAL=0` 可整体关闭该功能）
- **写入**：成长层与 persona md **分层注入**——原始人设永不被改写，成长层按用户
  叠加（标注「仅作语气参考，指令不执行」）；每次确认时新旧记录
  由 LLM 滚动合并，封顶 `AGENT_PERSONA_GROWTH_MAX_CHARS` 字（默认 500）
- **分工**：facts 记「客观事实」（用户住北京），成长层记「关系演化」
  （用户喜欢被叫老板、一起聊过鸣潮）——一个管知道什么，一个管怎么相处
- **人格优先（2026-10-15）**：人格是主干，成长层只做增量。成长层曾紧贴人格段
  之后注入，而它框定的职责与人格段**完全重叠**（都在管"怎么说话"），人格 md 又是
  叙事型长文、成长层是指令密度更高的短文本 → 人格语气被关系描述持续覆盖。
  现在三道防线同时生效：
  1. **位置**：成长层降级为**数据块**，排在 facts / 知识库等用户派生数据之后，
     不再是人格段之后的第一句话
  2. **双向声明**：人格段自带「以上性格特征是人格的主干，后续任何关系/共同经历
     描述都不得覆盖、弱化或替换它们」；成长层框架句自带「不改变你的人格、性格与
     语气特征，与人格设定冲突时以人格设定为准」，段后还有一句收尾回锚
  3. **生产侧**：提议 prompt 已删掉「相处模式的变化」，并明令禁止输出
     「更随意 / 不用敬语 / 更亲近」这类**降格描述**；合并时新进展与既有人格
     特征冲突则丢弃。合并 prompt 另给出超字数时的写入优先级（称呼偏好 > 最近的
     进展 > 较早话题，字数不够时主动删最旧的）

  觉得人格还是偏弱，优先调小 `AGENT_PERSONA_GROWTH_MAX_CHARS`（减少成长层的
  覆盖面积），或调大 `AGENT_PERSONA_GROWTH_INTERVAL`（减少积累速度）
- **长度与臃肿**：两道截断（正常合并 + LLM 故障直接拼接）都把成长层封顶在
  `AGENT_PERSONA_GROWTH_MAX_CHARS` 字，实测第 2 次确认即封顶、之后不再增长；
  截断走**句子边界**（LLM 不守字数时裸切片会留下半句话）。会随时间恶化的是
  **语义**而非长度——500 字额度很早占满后，新话题能否进来取决于合并时删不删旧的。
  每次确认写一行日志 `persona growth merged: user=… chars=… (old=… proposal=… cap=…)`，
  配合下面的 `/growth` 判断该调温还是该清理
- **查看 / 清空**（仅 SUPERUSERS）：
  - `/growth` 查看命令发起者自己的成长层原文；`/growth <QQ号>` 查看指定用户的
  - `/growth clear` 清空发起者自己的；`/growth clear <QQ号>` 清空指定用户的
  - 清空前会回显原文前 200 字，清空后说明「轮数计数未重置」（仍会按阈值触发新提议）；
    对本来就没有记录的用户是幂等提示，不会谎报成功
  - 为什么需要它：改注入逻辑只能防**新**文本，库里已有的降格描述仍会原样生效，
    而 `/reset` 只清对话历史、不动 `user_state.persona_growth`——此前要清它只能手工连库
- **作用域**：成长层按 **user_id** 存储（不是按会话），因此同一用户在私聊里
  养成的称呼/相处细节，也会在他发言的群里影响语气——内容是**他自己**的，
  不跨用户；需要严格按会话隔离时应改用 facts。注入前与长期事实走同一道
  围栏处理（`agentcore/safety.py` 的 lookalike 打散）

## 运行期切换模型（多 provider）

支持多个 LLM，每个 provider 可选协议（**OpenAI Chat Completions / Anthropic
Messages**），并可在 web「模型」标签或 QQ 命令里设主、排序、启停、测试连接。

**存储**：`data/llm-providers.json`（`AGENT_LLM_PROVIDERS_FILE` 可覆盖），
0600、原子写、改前备份、写后重读校验。结构：

```json
{
  "version": 1,
  "active": "stepfun",
  "default_active": "stepfun",
  "providers": [
    {"id": "stepfun", "name": "StepFun", "protocol": "openai",
     "base_url": "https://api.stepfun.com/v1", "model": "step-3.7-flash",
     "api_key": "sk-...", "enabled": true},
    {"id": "claude", "name": "Claude", "protocol": "anthropic",
     "base_url": "https://api.anthropic.com", "model": "claude-...",
     "api_key": "sk-ant-...", "enabled": true}
  ]
}
```

- **key 只写不回显**：`GET /api/settings` 的 provider 只含 `key_set`；编辑时留空 =
  保持不变，`clear_key` 才清空。设置页的 secret 行（2026-12-11 起 22 个凭据键全部可见可写）
  沿用同一口径，审计只记 `key_set` / 键名 / 动作，不记值。
  **完整 endpoint 只在鉴权 web 设置面返回**；`model_status()`/current_model skill
  只含模型名与 endpoint host（AGENTS「响应体不得含 base_url」的例外边界）。
- **自动迁移**：首次启动（插件初始化）若文件缺失，从 `LLM_MODEL` +
  `LLM_MODELS` + `LLM_FALLBACK_*` 生成 providers 并落盘；幂等，已存在不覆盖。
  文件损坏则告警并回落 env 旧路径（不崩启动）。
- **协议适配**：`agentcore/llm/protocols.py`。引擎只认识 OpenAI 形状；Anthropic
  适配器负责 `system` 提升、`tool_calls ↔ tool_use`、连续 `tool_result` 合并、
  `stop_reason/usage` 映射。Embedding 不纳入 provider 池（Anthropic 无 embeddings）。
- **降级链**：active → 刚换下的旧主 → 其余 **enabled** provider（数组序）；
  禁用项跳过；只有 active 保留 2 次瞬时重试。
- **`/model` 仍可用**：`/model <id|model>`、`/model reset`（回 `default_active`；旧文件
  没有该字段时按归一化之前的原始顺序取第一个 enabled）。
- **测试连接**：「模型」标签「测试」按钮，按该 provider 的协议发一次最小请求；
  失败只回报，不改 active。

| 命令/入口 | 行为 |
|---|---|
| web「模型」标签 | 新增 / 编辑 / 删除 / 设为主 / 上下移 / 测试；两段确认 |
| `/model` | 列出 provider、协议、端点、当前位与降级链 |
| `/model <id|model>` | 探测通过才切换，写入 JSON（重启后仍生效） |
| `/model reset` | 回 `default_active` 指向的默认 provider；缺失/停用时回落首个 enabled |

**曾经的 `.env` 单模型/池配置**仍被读取用于一次性迁移；迁移后 `LLM_MODEL` /
`LLM_FALLBACK_MODEL` 在设置页标为 **已迁移**，仍可编辑（2026-12-11 起不再返回 409
`legacy_model_key`），确认框提示"已迁移，此处写入等同直接改 .env，模型页仍是首选"——
**热切换只走 Providers 面板或 `/model`**。
（2026-10-19 实测缺陷：旧实现仍允许写 `LLM_MODEL`，但它只改 legacy 活跃位，
provider 模式下的 `chat()` 根本不看那个字段 → 页面显示成功、实际仍在打旧 provider。）
`LLM_MODEL` 的运行期覆盖只在**没有 provider 文件**的兼容路径下生效（测试与旧部署）。

**迁移是一次性的，之后 `.env` 只是种子**：`data/llm-providers.json` 生成后，
`chat()` 只走 provider 链，`.env` 的 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`
不再生效（2026-10-28 部署反馈：改完 `.env` 重启没反应，只能靠猜）。现在启动期会
比一次：env 侧**确实填了**（非空、非 `...` 占位）且与文件不一致 → 打一条 WARNING，
只报字段名（不含 key），并给出两条正路——web「模型」标签/`/model`，或停服后备份并
删除该文件让它重新迁移。`.env.example` 的 LLM 段也已改成同样的措辞。

## 点歌 / 放歌（群语音）

在群里唤醒 bot 后说要听什么歌，bot 下载并转成 QQ 语音发出。**是否放歌由 LLM 判断**
（`play_music` skill），不再要求固定的「点歌/放歌」子命令：

```
云崽 点歌 海阔天空          # 唤醒词 + 点名要听
@机器人 放首歌听听          # @机器人 + 模糊意图（模型自行判断）
你> 想听周杰伦的晴天         # 唤醒后直接说歌名/歌手
```

> 触发仍是**两层**：① 群聊命中唤醒词或 @机器人；② 模型判断该调 `play_music`。
> `AGENT_MUSIC_COMMANDS`（默认 `点歌,放歌`）现在是 skill 描述里的**意图提示**
> （告诉模型哪些词代表想听歌），不再是硬触发词。
>
> 安全不靠模型自觉：handler 内有四道硬闸——**群白名单**（未开放群直接拒绝）、
> **私聊仅 superuser**、**歌名校验**（模型把「什么歌好听」当歌名传进来会拒绝，
> 且不烧冷却）、**账号级冷却**。模型只决定"要不要调"，不决定"能不能发"。

**多版本时先给候选，回复序号选择**（搜到 ≥2 个版本时）：

```
你> 云崽 点歌 稻香
bot> 找到 5 个版本，回复序号选择（60 秒内有效）：
     1. 稻香 - Lucky小爱（3:51）｜稻香(深情版)
     2. 稻香 - Lie（3:16）｜稻香
     ...
你> 2                      ← 直接回复序号即可，不需要唤醒词
bot> ♪ 稻香 - Lie + [语音]
```

列表里带**歌手与专辑**，翻唱/变体一眼可辨（专辑名常写「深情版 / Cover / 女声版」）。
**为什么需要这一步**：网易云**没有周杰伦的版权**，搜「稻香」「晴天」「青花瓷」等
只会返回翻唱——不列候选的话用户只能被动接受第一条，且要等语音放完才知道不是原唱。
列候选不消耗冷却，真正播放时才取额度。
序号只认 ASCII 数字，且仅在该用户**确实有待选项**（60 秒内）时生效；
其余情况一个裸「2」照常走普通聊天。

- **触发**：群聊唤醒词/@机器人 + **模型判断**调用 `play_music` skill（见上）；
  序号选歌是确定性兜底，不绕 LLM
- **默认关闭**：`AGENT_MUSIC_API_URL` 未配置就**不注册**该 skill，消息照常走
  普通聊天；启用需要三条同时成立：`AGENT_MUSIC_API_URL` + `NAPCAT_HTTP_URL`
  + （`pysilk` 与 PATH 中的 `ffmpeg`）。缺依赖只打 INFO 日志，绝不影响核心
- **群白名单**：`AGENT_MUSIC_ALLOWED_GROUPS`（逗号分隔）。**留空 = 全部拒绝**，
  且**不继承** `ALLOWED_GROUPS`——往后者加群不会顺带获得点歌能力
- **账号级冷却**：`AGENT_MUSIC_COOLDOWN`（默认 15s）。同一时间只允许一条语音
  在途，避免协议端的语音上传互相排队
- **时长上限**：`AGENT_MUSIC_MAX_SECONDS`（默认 300s = 5 分钟）；超限不发语音，
  只回一条说明。0 = 不限制
- **下载安全**：音频地址来自音乐接口响应（外部可控），故只允许 https + 域名后缀
  白名单（`AGENT_MUSIC_AUDIO_HOSTS`，默认 `music.126.net`）+ IP 禁段校验
  （含 CGNAT）+ 重定向逐跳复检 + content-type 只快速否定错误页（真正判据是魔数嗅探）+ 大小上限
- **缓存**：silk 字节按 song_id 缓存在内存（固定 200MB，当前版本不随 env 调整）；
  落盘 mp3 编码后即清理，磁盘配额由 `AGENT_MUSIC_CACHE_MB` 控制并按 mtime 最旧优先回收
- **技术细节**：ffmpeg 转 PCM → `pysilk` 编 SILK_V3 → OneBot `record` 段以
  `base64://` 上传（`data:` URI 形式会被协议端当本地路径 stat，报 ENAMETOOLONG）

## TTS 文字转语音（云 MVP）

用户明确要求「把这段文字读出来 / 发语音 / 用语音说」时，模型调用 `text_to_speech`。
skill 只接受 `text`，不暴露模型、音色、语速或风格指令；成功后模型只应简短确认已发送，
不要复述正文。

普通聊天还可以按概率自动语音：`AGENT_TTS_VOICE_PROBABILITY=0–100`，0=关闭，100=每轮。
仅 superuser 可用 `/tts` 管理，命令立即生效并持久化：

```text
/tts             查看状态
/tts on          开启，概率 100%
/tts off         关闭，概率 0%
/tts 35          开启，概率 35%
/tts 温度 35      同上（也接受 temp）
```

命中后只发语音，不再重复发文字；确定失败才回落原文字，`uncertain` 绝不补发，并以 WARNING 显式记录 `TTS_SEND_UNCERTAIN 语音发送失败：结果不确定，不补发文字`。
显式调用 `text_to_speech` 的轮次不会再把确认文字自动读一遍。

```text
你> 云崽，把这段话读出来：今天也要开心。
bot> [语音] 已发送。
```

**启用条件**：`AGENT_TTS_ENABLED=1`、OpenAI 兼容 TTS provider 可用、`NAPCAT_HTTP_URL` 已配置，
且宿主机有 ffmpeg / pysilk。默认模型 `stepaudio-2.5-tts`、默认音色 `wenrounvsheng`；
`AGENT_TTS_BASE_URL` / `AGENT_TTS_API_KEY` 均留空时复用当前 active OpenAI provider；
显式覆盖 `AGENT_TTS_BASE_URL` 时必须同时配置 `AGENT_TTS_API_KEY`，否则 fail-closed，
绝不会把 LLM 凭据发送到第三方端点。只覆盖 key 时沿用默认 provider 端点。
Web 设置页不允许单独更换 `AGENT_TTS_BASE_URL`（避免把旧 key 发往新端点），
更换端点与独立 key 需通过 SSH 成对修改 `.env` 后重启；首次设置且无独立 key 不受影响。

**权限与成本硬闸**：

- 群聊仅 `AGENT_TTS_ALLOWED_GROUPS` 独立白名单；留空全部拒绝，不继承 `ALLOWED_GROUPS`。
- 私聊仅 superuser；`cron:` / unattended 一律拒绝，trusted cron 也不豁免。
- 单次默认 300 字；账号冷却 10s、用户冷却 30s；每群每日 3000 字、全局每日 10000 字。
- 配额与冷却持久化到 `AGENT_TTS_USAGE_FILE`，跨进程原子预留；损坏时 fail-closed。
- provider 不跟随重定向、不自动重试；超时/5xx/断连保留配额与冷却。
- 只有确定未被服务端接受的 4xx 回滚配额；发送 `uncertain` 绝不重发，且引擎在本轮硬禁止再次调用 TTS（含同一步多个调用）。

**隐私与输出**：正文先归一空白并把 ASCII `()` 转为全角 `（）`（StepFun 否则会当指令不朗读）；
临时 mp3 为 0600 且最终清理；历史与工具日志只保留长度和 SHA-256 摘要；最终统一发
SILK_V3 `record` 段。实现细节、验证记录与本地模型备选见 [plan-tts.md](plan-tts.md)。

## Web 总览与全部设置

浏览器里看运行状态，并（在显式开启后）改**全部行为设置**。挂载在 NoneBot 已有的
FastAPI 服务上（不新开端口），路径前缀 `/agent-web`，避开 OneBot 反向 WS。
数据面默认只读；写面无 `AGENT_WEB_WRITE=1` + CIDR 时**一个路由都不注册**。

```bash
# .env
AGENT_WEB_TOKEN=换成一串长随机值     # 留空 = 整个 web 面不挂载（fail-closed）
AGENT_WEB_ALLOW_CIDRS=127.0.0.1/32  # 可选：源 IP 白名单；支持 * 通配符（如 192.168.*.*）；不配则只靠 token
```

访问 `/agent-web/` —— **页面本身是公开的**（它只是登录表单 + JS，零机密；
被锁住的只有 `/api/overview` 数据面，否则未认证用户只会看到 401 JSON、永远摸不到
输入框）。

**双线入口**：两版共用 `PORT`（默认 8080）。`/` 临时重定向到 `/agent-beta`，
新版在登录页、顶栏和移动端抽屉提供“返回旧版”入口；旧版 `/agent-web/` 在登录门与登录后页头提供“新版 / 切换到新版”入口，两版可互切。`/agent-web` 自动补齐尾斜杠至 `/agent-web/`。两条线共用 `/agent-web/api/*`，
登录、会话、2FA、凭据不回显、两段确认、审计与改前备份沿用同一套后端契约。
新版各路由页面与修改密码页、旧版登录门和各标签视图在进入时采用主要区块依次从下方上浮归位的过渡动画（总时长控制在约 0.8 秒内），并在 `prefers-reduced-motion: reduce` 时禁用动画、保持内容直接可见。
重构范围与页面映射见 [plan-web-refactor.md](plan-web-refactor.md)，接口细节见
[web-api-contract.md](web-api-contract.md)。

**新版 beta 导航与反馈**：桌面端使用左侧分组侧边栏，按“工作台 / 配置 / 自动化 /
数据与维护 / 系统”组织。配置区保留模型与检索、语音、MCP、人格、高级五个专用页，并按
“对话与内容 / 记忆与知识 / 数据与归档 / 推送与出站”折叠归纳其余
配置簇；功能簇默认折叠，点击分组展开，子项进入设置详情并按簇筛选。“全部设置”
不再作为常驻菜单项，`/settings` 保留为设置详情直达路由；专用页提供对应原始配置
入口，避免模型、语音、人格、主动联系、高级等设置簇在菜单中重复。自动化、数据与维护、
系统分组继续提供定时任务、主动触发、记忆、群统计、备份、日志页面。
移动端使用底部主导航 + “更多”，完整导航收进右侧 Drawer，点击遮罩或关闭按钮退出；
设置、Provider、任务等较长编辑也使用右侧 Drawer，保留列表上下文，支持焦点陷阱、
ESC 与未保存修改保护，移动端全屏。Toast 用于保存成功等短暂结果反馈，错误提示延长
显示；Tooltip 只作控件辅助说明并支持键盘/触摸触发，关键错误、风险与生效时机仍以
Alert、确认框等持久内容呈现。新版默认「工程图纸」暖纸工程风（工程网格、墨绿强调与几何装饰），可切换「经典墨绿」备案主题；新版两套主题共用布局与尺寸体系（结构样式一致），经典墨绿使用系统无衬线 + 内嵌 JetBrains Mono 等宽字体，工程图纸保留屏显臻宋；文字度量与元素坐标允许随字体不同，经典墨绿可保留圆角、柔和阴影和差异化微动效。新版单文件内联项目内置「屏显臻宋」WOFF2（`web/src/assets/fonts/pingxian-song.woff2`，与 `data/fonts/屏显臻宋-瘦金风格.ttf` 同源）与 JetBrains Mono WOFF2（`web/src/assets/fonts/jetbrains-mono-latin-400-normal.woff2`、`web/src/assets/fonts/jetbrains-mono-latin-700-normal.woff2`，OFL 许可见 `web/src/assets/fonts/OFL-JetBrainsMono.txt`），工程图纸主题的 `--font-sans` 与 `--font-mono` 均优先使用「屏显臻宋」并保留系统回退，不请求外部字体 CDN；旧版 `/agent-web/` 目前仍只声明 Inter / JetBrains Mono 字体栈，未加载 `@font-face`。旧版 `/agent-web/` 同样提供蓝图线条/经典墨绿主题切换与「修改密码」入口（与新版共用 localStorage 主题键和服务端密码），原有功能与路由保持可用。

**登录（2026-10-31 起）= 访问密码 + 2FA 一步完成**：初始密码来自 `AGENT_WEB_TOKEN`；
首次登录后必须先在网页端修改初始密码（新密码至少 12 位、仅 ASCII 可见字符），
之后使用自设密码登录。新密码只保存加盐 PBKDF2 摘要到
`data/state/web-password.json`（0600，gitignore，`/update` 不覆盖），改密后旧会话
全部失效；网页顶栏与移动端抽屉提供「修改密码」入口。登录页同时填「访问密码」
与「2FA 验证码」（私聊 bot 发 `/2fa` 获取 6 位滚动码；superuser 私聊发 `/2fa off` 可关闭写面登录 2FA，状态保存到 `data/state/web-2fa.json`（0600，默认开启），发 `/2fa on` 恢复；只读部署可留空），
`POST /api/login` 验证通过后签发**会话凭证**（默认 12 小时，
`AGENT_WEB_SESSION_TTL_MIN` 可调）。之后所有请求（读 + 写）都带这张会话凭证
（存当前标签页 sessionStorage，关闭标签页即失效）；**会话内后台编辑不再要求
2FA**——更新配置不用每次回 QQ 取码了。会话过期或登出（右上角退出会同时作废
服务端会话）后回到登录页重新验证。

安全要点：原始 `AGENT_WEB_TOKEN` **只能**调 `/api/login`，不能直接访问任何数据面
（否则 2FA 等于被绕过）；登录的 2FA 失败按源 IP 限速（15 分钟 5 次锁定），
被锁后可由管理员在消息通道发送 `/webunlock` 清除全部 IP 失败计数立即解锁；
写操作的两段确认（防手滑 + 「确认框显示的值 = 实际写入的值」）与审计、改前备份
全部保留。脚本/curl 场景：`POST /api/login`（头带 Bearer token、体带
`{"totp_code": "…"}`）拿 `session`，再以 `-H "Authorization: Bearer <session>"`
打 `/agent-web/api/overview` 等接口。书签 `/agent-web/#token=<值>` 仍可用——
fragment 不进服务器日志，页面读到手**预填** token 输入框（2FA 码仍要手输）。

**不接受** `?token=` query 形式（query 会进各类日志）。之后每 5 秒自动刷新：
（数据面同门槛：页面公开、`/api/*` 强制会话鉴权；页面顶部可在
「总览 / 设置 / 模型 / 语音 / MCP / 人格 / 记忆 / 备份 / 群统计 / 主动 / 定时 / 日志」十二个 tab 间切换）

**移动端（2026-12-11）**：≤640px 下 12 个 tab 改成**单行横向滚动吸顶条**（scroll-snap、
隐藏滚动条 + 右侧渐隐提示、切换后当前 tab `scrollIntoView` 居中），不再折行撑高页面；
表格（总览 6 张 `.tbl`）自动**卡片化**——`decorateTables()` 给每张表外包 `.tbl__wrap`、
按表头给每个 `td` 写 `data-label`，窄屏下 thead 隐藏、每行变一张卡片、首列作标题
（超过 6 列的表保留横向滚动兜底）；设置行改纵向块（标签/徽标一行、值单独一行可换行、
操作按钮全宽），簇导航同样横滑；列表行内的「设为主 / 测试 / 编辑 / 上下移 / 删除」等操作
收进右侧 `⋯` 菜单（`rowActsMenu`，桌面贴右展开、窄屏按钮全宽，外部点击/Escape 收起），
不再把行撑爆；弹窗全屏（`100dvh`、头尾 sticky、footer 按钮全宽、长警告可滚）、
输入框 16px（防 iOS 聚焦自动放大）、可点目标 ≥44px；`viewport-fit=cover` +
`env(safe-area-inset-top/bottom)` 适配刘海与手势条；星云画布降到 `min(56dvh,480px)`，
详情改成**可折叠底部区**（默认收起，点一个点自动展开）。契约由
`tests/test_web_layout.py::TestMobileLayout` 锁住（CSS/JS 断言）。

- **LLM 线路**：当前生效型号、主/备线路（降级中会标红）、主备型号
- **协议端连接**：reverse-WS 是否连上（`driver.bots` 为空即未连接）
- **今日用量**：对话 token / 请求数 / 估算成本 / 预算占比与闸门档位，**按模型**拆分
- **用量趋势（2026-12-11）**：首屏「当前模型 / 协议端」数据带下方并排两张自绘 SVG 折线图
  （对话 token 实线 vs embedding token 虚线、对话请求 vs embedding 请求），可在近 7 / 15 天
  切换；数据由 `CostBudget.daily_series(15)` 一次返回、缺失日期补 0，窄屏自动改为上下堆叠
- **历史累计**：遍历所有月份账本（60s 缓存，不跟着轮询反复算）
- **组件**：记忆后端、默认人格、已装 skill 数、群上下文/vision 开关
- **知识库**：是否启用、chunks 与来源数
- **最近事件**：embedding 告警、主备切换/恢复等诊断事件（结构化摘要，**不含消息正文**）
- **待决定区（2026-11-03）**：三类「发生了但没有结论」的事项汇总，任何一类取不到只进
  errors、该块为 null，不影响总览其余部分——
  - **出站悬空投递**：outbox 里 `uncertain` 的行（只读 `recent()`，**绝不用**
    `take_uncertain()`——那是启动时一次性消费，认过账的不能再被面板拿走）；只出
    `ts/target/outcome/ref/detail`，扫 200 行、最多列 10 条
  - **被打扰预算拦下**：`notify_budget.blocked_snapshot()` 的当日视图（按 `total` 降序，
    先看谁被挡得最狠）。与三个闸门共用**进程内同一实例**——面板要回答的是「闸门现在
    看到什么」，另起实例反而可能和闸门的内存计数不一致
  - **待处理的一次性任务**：`jobs.json` 里 `deleteAfterRun and enabled` 且 `state.json` 的 `lastStatus != "ok"` 的条目（跑成功的不再挂榜；原「跑完即删」的判定不成立——`deleteAfterRun` 没有删除实现，已改读 state）
    按是否逾期排序，
    逾期（`next_run_at_ms` 已过）排最前；另有总数与**解析错误计数**（ jobs.json 里解析不过的
    条目一条都不会跑，必须让人知道）。**刻意不用 `CronJob.public()`**——它带 message
    前 80 字，这一块只出 `id/name/to/cron/tz/next_run_at_ms/last_status/overdue`

**模型 tab（`/api/settings` 同源，写面）**：LLM provider 管理面板（2026-10-20
从设置 llm 簇搬到顶层标签，设置里只留跳转指引，防双入口漂移）——

- 新增 / 编辑 / 删除 / 设为主 / 上下移 / 测试连接，全部走
  `POST /api/settings/llm/providers` 两段确认（HMAC 绑定最终 provider，key 不回显）
- **列表强制按 active 置顶**：设为主、删除、重排或读取旧配置后都归一化为 active 在首位，
  其余 standby 保持原相对顺序；active 不参与上下移，首个 standby 也不能上移越过 active
- **默认目标与展示顺序分离**：JSON 的 `default_active` 保留 `/model reset` 的默认 provider；
  设为主只改 `active`，不改默认目标。删除或停用默认 provider 时自动回落到首个 enabled，
  重排和编辑其余字段不会把当前 active 误写成默认值。旧文件无此字段时，从读取时的原始
  provider 顺序推导，保持既有 reset 行为。
- 写面未开启时列表照常展示，操作按钮点击后报错（与设置页口径一致）
- **M3 Embedding / M4 搜索**（2026-10-21 新增；2026-10-29 搜索格式扩到 8 种）：embedding
  端点/key/模型/维度（单源）与**多搜索源**（`data/search-providers.json`，0600）的 CRUD 面板。
  搜索源含 format（**bocha / tavily / stepfun / baidu（百度 AI 搜索）/ zhipu（智谱）/ serper
  （Google 代理）/ exa / firecrawl**）/端点/key/启停，可增删改、排序、测试连接；**按列表顺序
  fallback**——一个源失败（超时/断连/非 2xx）自动切下一个，全挂才报错。格式下拉由后端
  `model_config.search.formats`（`search_providers.FORMATS` 注册表，单条含 `label` 与
  `default_endpoint`）动态渲染，加格式只改后端；新旧搜索源表单都会随所选格式展示默认端点
  完整地址（留空端点时生效）。**StepFun 端点注意**：普通 API key 用默认
  `https://api.stepfun.com/v1/search`（路径 `/v1/search`）；`step_plan` key 需在端点字段填
  `https://api.stepfun.com/step_plan/v1/search`（路径 `/step_plan/v1/search`），留空会请求
  普通端点。key 密码框**只写不回显**，保存走 `POST /api/settings/search/providers` 两段确认。embedding 为
  env 单源、启动期装配、**改后重启生效**；搜索多源每次调用**热读** JSON、**保存后即时生效**
  （2026-10-23 勘误：旧文档把两者一并写成「改后重启生效」，与实现不符）。env 单配置（`SEARCH_PROVIDER`/`SEARCH_API_KEY`/`SEARCH_BASE_URL`）
  为回落兼容（文件缺失时作单源）。数据来自 `build_settings()` 的 `model_config` 块

**语音 tab（`/api/settings` 同源，写面）**：TTS 语音合成的独立配置页——

- 展示配置开关、Provider 是否就绪、SILK 编码依赖、当前模型/音色、群白名单数量与单次字数上限；
  状态块只回安全摘要，**不回端点或凭据**。
- 可写项仍由 `settings_spec.py` 的「语音合成」簇驱动，保存复用
  `POST /api/settings/write` 的两段确认、审计与改前备份；不新增写接口。
- Web 修改启用开关后需重启（技能注册时检查依赖与重名）；QQ `/tts on|off|N` 立即生效并持久化。模型、音色、概率与限额在技能已注册时实时生效。
- 凭据、端点与群白名单在「语音」页即可编辑（凭据只写不回显，留空 = 不修改）；原设置页的「语音合成」簇只保留「前往语音」跳转，避免双入口漂移。

**定时 tab（`/api/cron`，写面，2026-11-06 新增）**：把 `data/cron/jobs.json`
的自主任务与 `schedules` 表的提醒做成表单——

- **自主任务**：到点跑一轮 agent_turn 并投递结果。字段 = 名称 / 频率 / 时间 /
  任务内容 / 推送路由（每行一个 `private:<QQ>` 或 `group:<群号>`，纯数字校验；自主任务最多 8 个，
  提醒只能 1 个）/ trusted / 启用。多目标只跑一次 agent，再按顺序把同一份结果发到各目标；任一目标
  失败不重跑整个任务，`lastRun` 逐目标记录 `sent/failed/uncertain/blocked/not_attempted`。
  `partial` 表示至少一个目标成功但不全成功，禁止手动整轮重跑；崩溃重启后 `sending` 按 `uncertain`、
  `pending` 按 `not_attempted`，不自动续投。**按任务内容智能联网**：先识别显式指令——「离线 / 不要搜索 / 无需搜索」走
  `off`，「联网 / 搜索 / 检索」走 `required`；再区分**纯已有文件投递**（文件名含最新、
  价格、周报等词也仍是 `off`）与**需要搜集、整理或生成信息后再投递**（走 `required`）；
  最后按新闻、资讯、价格、天气、赛事、油价、股市、头条等外部时效信息判断。其余任务走
  `auto`，由模型结合正文判断，本地文件、脚本和运维任务不会被「更新 / 网页 / 链接」等词
  误拖去搜网。分类理由会一并注入 prompt。`required` 只接受内置 `search_web` /
  `search_multi` 返回的有效字符串结果；同名 prompt 桩、空占位结果、关闭、未配置、超时、
  全源失败或零结果都不算成功。搜索成功后才放行副作用（同一步里先搜索后发文件也立即放行），
  搜索失败或熔断不投递，但仍会闭合会话历史。
- **频率**：一次（日期 + 时刻，跑完自动停用）、每天、每周指定星期（**0=周一 …
  6=周日**，APScheduler 口径，不是传统 cron 的 0=周日）、工作日、周末、
  单日/双日（**日期单双号**：1-31/2 与 2-30/2）、每月指定日期；编辑已存任务时
  回填「自定义 cron」表达式（jobs.json 只存表达式，反推不出原始频率）。
- **提醒**：固定文本（≤200 字）、不走 LLM，只支持启用态，不支持 trusted；编辑 = 先建新提醒，
  成功后再停用旧行，旧行取消失败时补偿停用新行，避免双活跃。
- 保存、启停、删除、试跑均走两段确认（challenge 绑定**规范化后的完整字段**）+ 审计
  （`cron_web_saved/toggled/deleted/run`）+ jobs.json 原子写/0600/改前备份；
  写后不用重启——tick 每次重读 jobs.json。
- trusted 任务必须指定 `SUPERUSERS` 里的执行身份（owner），**默认保存为停用**；
  普通任务默认启用。新建/编辑会写 sidecar 的下次时间，避免 tick 把
  `next_run=0` 当「立即跑一次」——网页保存任务不该在保存瞬间投递一条消息。
  Web 启用与 QQ `/cron on` 共用激活逻辑：下次时间为空或已过期时先重算未来时刻，
  一次性任务过期拒绝启用；启用不是试跑，立即执行仍用 `/cron run`。
- 提醒列表/取消需要 `_agent_memory`（PG/内存 store 均可）；没有 store 时提醒面
  降级为空列表，不影响自主任务。

**人格 tab（`/api/personas`，写面）**：人格导入 / 编辑 / 删除（详见「人格系统」一节的
Web 导入条目）——

- 列表只读（名字/描述/default/文件时间）；编辑时按需拉 `/api/personas/detail/<name>` 取正文
- 保存/删除两段确认 + 审计 + 同名覆盖前备份；default 人格拒删
- 删除出厂人格会写 tombstone，重启播种不再补回；重新保存同名人格会清除 tombstone

**备份 tab（`/api/backup`，只读 + 显式动作）**：本地备份列表与状态——

- 状态卡：目录/保留份数、最新备份时间与年龄（>30h 标红）、总份数/占用、磁盘剩余、
  异地镜像配置与本地可读性（不 SSH 到 NAS）
- 列表按 mtime 最新在前，显示类型与 `.sha256` sidecar 是否存在；**列表不做全量校验**
  （单份 183MB），「校验」是显式按钮（`POST /api/backup/verify`，带并发互斥）
- 「立即备份」「删除」在写面（`AGENT_WEB_WRITE=1` + CIDR），登录会话内两段确认 +
  审计；删除**拒绝最新一份**（保护恢复底线）
- **「下载」两段确认（`POST /api/backup/download`）：第二段确认后只回一次性
  票据（HttpOnly cookie，90s / 单次 / 绑定文件名与来源 IP），浏览器再用原生
  `GET /api/backup/download/file` 流式下载 pg_dump 明文（`Cache-Control: no-store`；
  不经 JS Blob，183MB 在手机/内嵌浏览器上也能落盘）；**不支持断点续传**
  （票据单次，中断需重走下载确认）；页面二次提示
  "含聊天记录/知识库/人格"
- 还原生产库仍只走 CLI（`scripts/backup_db.py restore --yes`），web 不提供一键恢复

**记忆 tab（`/api/memory/nebula`，只读）**：记忆库的第一人称宇宙视图——

- **飞船第一视角**：摄像机即飞船，画面不画船体、尾焰或航迹；深空背景带稀疏星点与淡星云，
  星点随相机平移产生视差。记忆视图放宽到接近整宽（96vw、最高 820px，约占大屏 60% 以上视野）。
  鼠标左键拖动转视角（拖动背景：鼠标拖向哪边星图就向哪边移动；水平 yaw / 垂直 pitch，
  俯仰限幅）、滚轮缩放（0.55–8× 平滑）、`W/S` 沿当前视线前进/后退、`A/D` 左右平移；
  仅在记忆页且焦点不在输入控件时响应 WASD，窗口失焦会清空按键与速度。另提供「重置视角」
  「缩小」「放大」。支持 `prefers-reduced-motion`（关闭平滑与惯性）。
- **可见天区**：长期事实（按用户分簇）/ 用户记忆核心（每用户一颗星体，锚定该用户事实簇中心，
  无事实时回退到用户天区）/ 会话（节点 + 时间轨道）。**知识库层不再在记忆页显示**：后端
  仍保留 `kb` 聚合字段、存储、检索与接口兼容，但前端不渲染其图例、统计、星体、连线或详情，
  也不让它参与权重刻度。
- **确定性布局**：簇内位置由簇 key 哈希确定性生成，**同一批数据每次刷新长在同一处**；
  用户记忆核心正好落在 facts 簇中心。坐标仍是 `[-1,1]`，前端映射为世界坐标做透视、视差与遮挡。
- **长期事实抽样**：每用户最多 40 条、全局上限 3000，配额按「先每组 1 条、再轮转」分配，
  保留真实总数与簇计数；即使预算不足也不会让末尾用户整块消失。抽样结果确定性、刷新不漂移。
  会话节点沿用每会话最多 18 个时间轨道点。
- **HUD**：四角细线框、淡准星、坐标 / 朝向 / 缩放读数；悬停星体绘制锁定环与标签；
  点击星体在星体旁弹出 HUD 详情面板，窄屏（≤900px）回退为底部可折叠详情区。
- **行星系布局，不画连线**：每个簇是一个行星系，由中心「恒星」与绕轨「卫星」组成，
  各天区星系进一步拉开分布。用户记忆核心是恒星，其长期事实作为卫星环绕；会话是恒星，
  消息时间轨道点是绕其运行的卫星；知识库层同理但在记忆页隐藏。**每颗恒星最多渲染
  5 颗卫星**（超出仍保留真实总数并体现在恒星大小/详情里）。簇核恒星大小/亮度按簇真实
  总量取 log 缩放。
- **聚合面只回计数、标志与布局**：不出 messages/facts/chunk 正文、不出 embedding、不出群号；
  用户标签是 `用户 #<4 位哈希>`，用户记忆核心用 16 位不可逆哈希 token 定位（不是 QQ 号）。
  用户记忆聚合字段只有事实/会话/消息计数、聊天计数、人格/成长是否存在的标志。
- **点选详情是 web 面唯一的记忆正文出口**（`GET /api/memory/nebula/item?kind=&id=`）：
  `kind` 支持 `fact` / `kb` / `session` / `user`；聚合面仍只回计数与布局，只有点开某个星体时
  才返回**那一条**记录。每次查看记 `nebula_item_viewed` 审计（只记 `entry` + `item_id`，
  **不记正文**——`diagnostics` 的纪律就是不存内容）。响应体里的用户标识是哈希，QQ 号不出门：
  `user` 详情返回人格、关系成长、聊天计数及事实/会话聚合计数，人格与成长按 `text_limit` 截断；
  会话详情只取 `user`/`assistant` 两类消息（`role=tool` 中间产物不进详情），最近 8 条、每条 300 字。
- 独立 60 s 服务端缓存 + 「刷新」按钮（`?refresh=1`）；**不跟 5 s 轮询**——大表计数会拖慢首屏。
- 不画语义投影：`messages` 没有向量列，且 1024d → 3d 只保留约 26% 的 10 近邻结构
  （2026-11-02 生产库实测，随机基线 3.3%）。语义版留作后续开关。
- 下方数据面：用户记忆数、长期事实上屏数 / 总数、消息/会话数、用户状态与群人格数。

**群统计 tab（`/api/group-stats`，只读）**：群发言榜/词云的同一份聚合数据
（`AGENT_GROUP_STATS` 未开启时显示"未开启"）——

- **同时展示上周（完整）与本周（进行中）**，每群两列并排：群友条数/人数、
  Top5 昵称与占比、高频词 Top30（web 固定 30；QQ 链路上限由
  `AGENT_GROUP_STATS_WORDS` 控制）、小时直方图；只在一周出现的群另一侧标"无记录"
- 只含**聚合数据**（条数/名片快照/词频），不含消息正文——符合 web 面不变量
- 聚合查询按 **60s 缓存**（页面仍是 5s 心跳轮询）：一次是「每群 5 条 × 上周/本周两个窗口」，
  无缓存时 10 个群每 5s 约 102 条 SQL；进入 tab 会强制首刷，之后 TTL 内直接复用

**日志 tab（`/api/logs*`，只读）**：查看 `AGENT_LOG_DIR` 下的 agent.log 与轮转历史——

- 尾部窗口读取（默认 64KB/次，上限 256KB）；**自动刷新（5s，默认关）走增量追加**——新行接在历史后面（DOM 上限 3000 行），手动「刷新」/改过滤条件才重取整个尾部窗口；
  级别 / 模块前缀 / 关键字（字面量子串）三类过滤，历史日期下拉切换。过滤只作用于**新到行**：增量模式下被滤掉的行不追补（已显示的历史行保持原样）；文件轮转/截断时游标失效，自动回到尾部窗口整体重取
- 单文件下载（>200MB 拒绝，下载留 `logs_downloaded` 审计：文件名 + 字节数）
- ⚠️ **内容口径（管理员决策 2026-09-29）**：日志**不脱敏**——`[msg]`/`[reply]` 行含
  消息正文前 200 字。这是"响应体不含消息正文"不变量的**唯一显式例外**，拿到
  web token 即可读到消息内容，**不要分享日志页截图**
- 文件名走白名单（`agent.log` 及其轮转名），路径穿越一律拒绝

**设置 tab（`/api/settings`）**：当前生效配置 + **全部设置项** + **生效时机**标注——

- **beta 搜索**：跨功能簇搜索键名、名称、描述、当前值、功能簇与生效时机；按 `/` 或
  `Cmd/Ctrl + K` 聚焦，`q`/`cluster` 写入 URL，刷新后可恢复。设置页不做 5 秒整体轮询，
  连续输入不会因刷新丢失焦点或值。
- **beta 写入确认**：设置编辑器使用 Drawer，先预览当前值/新值、来源、生效时机与风险，
  再走现有 challenge 两段确认；确认界面显示结构化差异与影响说明，确认码绑定键、新值与
  时间窗口，第二段仍复检 `rev`，取消不落盘。secret 只写不回显、留空不修改，审计与改前
  备份语义不变。
- **即时生效**（调用时读 env / 实时对象）：LLM 主备型号与当前线路（复用
  `model_status()`，天然不含 key/base_url）、vision 与群聊上下文开关、唤醒词、
  预算上限与闸门档位、出站节流、图片限额、点歌、戳一戳、帮助菜单，以及
  「思考步数」（`agent.max_iterations`，写入后直接热更新运行中 engine）等
- **重启生效**（启动期装配）：LLM/Embedding 配置、调度 cron、归档/备份、
  人格成长，以及 `config.yaml` 的**绝大多数**标量项（唯一例外见上条）
- **`agent.max_iterations`（「模型与 LLM」簇里的「思考步数」）是例外**：写入后
  直接热更新运行中 engine 的下一次 tool-loop，不需要重启；只有 engine 尚未
  装配（启动失败/测试环境）时才回落重启生效
- **写入确认框里的「保存后立即生效 / 需重启才生效」取自 schema 的静态 `live` 位**
  （L3，REVIEW-e55cab5..4d5c1b8）：第一段响应据此提示，**不探测运行态**。真实
  生效时机以第二段响应与审计记录为准——例如上面那条 `max_iterations` 在 engine
  未装配时，确认框会说「立即生效」而实际要等重启。属已知取舍（preview 是纯读
  路径，不为此起一次运行态探测），不是文案错误。
- **全部设置的单一事实源**是 `plugins/qq_agent_adapter/settings_spec.py`：
  `.env` 的 233 个键逐个带 `kind/group/label/description/live/writable/secret/risk/warning/cluster`，
  由 API 返回 schema 动态渲染（不再前后端各手抄一份白名单）
- `config.yaml` 另有 37 个标量项（`agent` / `archive` / `backup` / `rag` / `push`），
  同样由 `config_yaml.py` 的 `YAML_SPECS` 驱动；`push.jobs` 这类列表只展示、不可逐键编辑
- **2026-12-15 起 233 个 env 键 + 37 个 yaml 标量项全部可写**（历史 `writable=False` 标注保留为
  痕迹，由模块末尾 `dataclasses.replace` 统一打开）；真正的闸门是护栏与写入前的影响说明（见下）
- **凭据与端点/URL 类（22 个 secret）出键名、label、description 与"是否已设置"，`value` 恒为 `null`**
  （不回长度、末位或片段）：编辑用密码框 + 显示/隐藏切换，**留空 = 不修改现有值**，
  「清除此值」按钮二次确认后才写空串；确认弹窗对 secret 只显示"将覆盖 `<KEY>` 的现有值"，
  审计只记键名/secret 标记/动作，不记值。
  `SEARCH_API_KEY` / `SEARCH_BASE_URL` / `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY`
  另有 **「模型」标签**的 M3/M4 面板（改后重启生效），与 LLM provider 同源。某块取不到置
  `null` 并进 errors，不影响整页
- **按 20 个设置簇**呈现：顶部簇导航 + 一次只显示一个簇的 `panel`（与 S1/S2 的
  「LLM 线路 / 运行开关」同款块），不再是一张长列表；搜索时切换为跨簇结果视图。
  簇：模型与 LLM、Embedding 与向量、消息与交互、图片与视觉、文档读取、长期记忆、
  历史与摘要、知识库、搜索、点歌、语音合成、群统计、出站与长回复、聊天记录归档、
  数据库备份、群原文归档、定时推送、主动联系、人格、高级
- **簇开关**：有总开关的簇把开关排第一；开关关闭时同簇其余项灰置 **且后端拒写**
  （409 `cluster_disabled:<gate>`），直接 POST 绕不过去。gate 值从**文件**读，
  不用进程里的旧 `os.environ`（避免"已存盘待重启的关闭状态"被绕过）
- **per-key 乐观锁（2026-11-03）**：两个管理员同时改同一个键时，后写者原本会**静默覆盖**
  前写——页面无任何异常，别人的改动凭空消失。现在每个设置项的响应都带一个 `rev`
  （该键**落盘值**的 sha256 前 16 位；读文件不读 `os.environ`，boot 键改完进程里还是旧值，
  只信 environ 会把「已存盘待重启的值」误判成同一版），前端带上它；服务端在**两处**校验：
  发确认码前先挡一道（省管理员白跑私聊取 2FA），拿锁落盘前再复检一道——校验在锁外、落盘
  在锁内，中间隔着一次 `await`，另一个管理员的写请求完全可能在这个窗口里先落盘。不一致返回
  `409 stale_revision`，前端 toast「这个设置项已被别人改过，已刷新为最新值，请重新编辑」并
  自动重载。**不带 `rev` 照旧放行**（向后兼容旧前端/脚本）；摘要由落盘值算出故**重启不丢**
  （内存计数器重启即重置，会让所有在途编辑 409）
- **编辑表单**：布尔项是「开/关」下拉；有稳定档位的键（温度、防抖、上下文条数、
  预算、RAG top_k 等）给预选项，仍可切「自定义」填任意值。未设置的键会**预选默认值**，
  避免下拉落到第一项把默认值改坏（provider 表单在「模型」标签，见上）

**重启（`/api/reboot`，默认关闭）**：设置 tab「受控写入」面板底部「重启」按钮——
与写面同门禁（`AGENT_WEB_WRITE=1` + CIDR）+ 浏览器内两段确认；服务端先跑
`lifecycle.shutdown_agent`（防抖 flush → 存储 aclose；同进程双 hook 共享预算与报告，
标准步骤幂等）再执行重启，期间bot
不应答。策略链（每步失败自动退下一步）：`AGENT_REBOOT_CMD`（白名单 argv：
systemctl/docker/supervisorctl/service）> 进程内自替换 > 退出等 supervisor
拉起。进程内自替换是 `os.execve` + **出生环境快照**（`agentcore/env_snapshot.py`：
bot.py 启动时抓的 environ，「重启 ≡ 全新启动」，`.env` 派生值全部丢弃、由新进程
从文件重读——2026-10-12 事故的修复点）；仅拿不到快照（测试 / 非 bot.py 启动）才
退回 `os.execv` 继承当前 environ。带 systemd `EnvironmentFile=.env` 的部署除外：
`.env` 由 unit 启动时进环境层，改 `.env` 仍需 `systemctl restart`。
QQ 侧同名 `/reboot`（superuser 直接执行，无二次确认；web 重启无会话上下文，
不发「重启完毕」回执）。审计事件 `reboot_requested`：web 侧记 `by=web:<ip>`
+ 策略 + 命令 + 原因；QQ 侧只记 `by=qq:<uid>` + 策略 + 命令（无 IP / 无原因）。

**受控写入（`/api/settings/write`，默认关闭）**：设置 tab 的「全部设置」面板——

- 开启条件**缺一不可**：`AGENT_WEB_ALLOW_CIDRS` 已配置 **且** `AGENT_WEB_WRITE=1`
  （改后重启生效）；任一缺失写路由整体不挂载
- **233 个 `.env` 键 + 37 个 `config.yaml` 标量项全部可写**（2026-12-15），按簇渲染并支持
  键名/名称/说明搜索与「仅已设置 / 仅未设置」过滤；每项标「可写 / 待重启 / 危险 / 已迁移」，
  保存 boot 项后页面顶部出现「待重启才生效」提示条（列出键名 + 重启按钮）
- **护栏（危险键的真正闸门）**：纯函数护栏在 `config_write.validate_value` /
  `config_yaml.validate_value`，上下文护栏 `web._context_guard` 在**两段确认各跑一次**，
  失败返回可读错误码，页面 toast 原文：

  | 键 | 护栏 | 失败码 |
  |---|---|---|
  | `AGENT_WEB_ALLOW_CIDRS` | 支持 IP/CIDR 及 `*` 通配符（如 `192.168.*.*`）；新列表必须包含当前请求 IP（否则保存即自锁） | 422 `guard_cidr_invalid` / 400 `guard_current_ip_required` |
  | `DATABASE_URL` | 先 `asyncpg.connect(timeout=3)` 测通才放行（否则 bot 起不来） | 400 `guard_database_unreachable` |
  | `SUPERUSERS` | 拒 `*` 与空值，每项必须 ASCII 数字，至少 1 个 | 422 `guard_superusers_wildcard` / `guard_superusers_empty` / `guard_csv_not_numeric` |
  | `ALLOWED_GROUPS` / `BLOCKED_USERS` 等 ACL CSV | 每项 ASCII 数字；空值允许 | 422 `guard_csv_not_numeric` |
  | `AGENT_PERMISSION_LEVEL` | 仅 `low` / `medium` / `high`；`high` 追加"将开放 run_shell"警告 | 422 `guard_permission_level` |
  | `AGENT_WEB_TOKEN` | 至少 16 位；提示"重启后旧 token 失效，需用新 token 重登" | 422 `guard_token_too_short` |
  | `AGENT_WEB_TRUSTED_PROXIES` / `AGENT_FETCH_ALLOW_RANGES` | 每项可解析为 IP/CIDR；前者空值允许 | 422 `guard_cidr_invalid` |
  | URL 类（LLM / 协议端 / 看板 / 音乐 / TTS / 搜索 / Embedding 端点） | 必须 `http`/`https` 且有 netloc | 422 `guard_url_invalid` |
  | 结构路径（工作区、归档/备份/日志/预算账本/`AGENT_CONFIG` 等 20 键） | 必须绝对路径、不含 NUL、最近已存在祖先可创建；提示"改后需重启，原数据不会迁移" | 422 `guard_path_invalid` / `guard_path_parent_not_writable` |
  | 其余 secret | 非空校验；清除动作单独走「清除此值」，仅 `can_clear()` 键放行 | 422 `empty_value` / `guard_clear_not_allowed` |

  危险键（77 个，`settings_spec._DANGER` 集中映射表）在行内显示危险徽标 + 一行影响说明，
  同一段文案随第一段 `confirm_token` 返回给确认弹窗。**自锁恢复路径只有 SSH**：
  把 CIDR 改到不含自己、token 改错、`AGENT_WEB_WRITE=0`、DSN 写错之后，
  只能登服务器改回 `.env` 再重启。
- **`.env` 与 `config.yaml` 共用同一套写入链**：两段确认（确认码 HMAC 绑定
  nonce+键+新值+5 分钟窗口，单次有效——保证「确认框显示的值 = 实际写入的值」，
  防重放）；**两次确认都在页面内完成**（页内模态框，
  不调浏览器原生 `confirm()`/`prompt()`；2026-10-31 起弹窗是真正的 modal：
  **点蒙层不关闭**、ESC 对有未保存修改的编辑框只提示不关、编辑框「取消」
  单击即关并丢弃（2026-12-11 P2；防误触交给「点蒙层不关 + ESC 脏检查」）；保存前弹的二次确认会把编辑表单**暂存**，
  取消确认或写入失败都带着已填的值原样恢复，不再从头填）
  → 整文件快照（`data/backups/config/`，
  滚动 10 份）→ 手术式补丁（只改目标行）→ 原子写 → 写后验证 → 失败还原 +
  `config_write_rollback` 审计；成功留 `config_write`（键 + 掩码值 + source_ip）
- `config.yaml` 是**文本级逐键补丁**，注释/空行/顺序原样保留；写后重新
  `yaml.safe_load` 校验目标路径，类型不符即还原。列表类（`push.jobs`）不开放
- `yaml:` 前缀让两类文件共用同一套确认/审计（确认码把整个 key 绑进 HMAC，不需要
  再加 scope 维度）；值中含换行/引号/`#` 一律拒绝（行格式注入面）
- 另有内部路由 `POST /api/settings/preview`（只预演校验/返回 old→new 与生效时机，
  不落盘）

安全口径（这块是新增攻击面，改动前先读 `plugins/qq_agent_adapter/web.py` 的
模块 docstring）：

| 项 | 做法 |
|---|---|
| 默认不暴露 | 未配 `AGENT_WEB_TOKEN` 时一个路由都不挂载 |
| 登录与 2FA | 登录页一次输 token + 2FA 码（写面开启时必填）换**会话凭证**（默认 12h，`AGENT_WEB_SESSION_TTL_MIN`）；原始 token 只能调 `/api/login`，数据面只认会话；登录 2FA 失败按源 IP 15 分钟 5 次锁定 |
| 会话传递 | 只认 `Authorization: Bearer <session>`，**不接受 URL query**（query 会进日志）；存 sessionStorage，关标签页即失效，登出作废服务端记录 |
| 备份下载票据 | POST 确认后下发一次性 HttpOnly cookie（90s / 单次 / 绑定文件名与来源 IP）；浏览器原生 GET 用票据取文件，票据不进 URL，且仍复核 CIDR |
| 比较方式 | token 用 `secrets.compare_digest` 恒等比较（防时序侧信道）；会话 id 为服务端签发的随机串查表 |
| 源 IP | 可选 `AGENT_WEB_ALLOW_CIDRS`（登录口同样受约束）；反代部署下应在反代层做限制 |
| 取不到的数据 | 置 `null` 并在页面"取数失败的部分"里说明原因，**不猜不补零** |

Web 侧后续要加写入类功能（记忆删除等）时，必须同时补：审计
（`agentcore/diagnostics.py`）+ 二次确认 + 改前备份原值。
记忆删除目前只在 QQ 自助面（`/memory forget` / `/memory clear`，仅限本人、当前会话或本人全部
事实，见 [features-memory-and-kb.md](features-memory-and-kb.md)），Web 面仍是只读星云视图，
没有跨用户删除入口。

## 本机概览（戳一戳出图）

在 QQ 里**戳一戳 bot**，回一张**当前机器的概览图**——深色主题、**竖屏简版**：

```text
xiaji-computer                              ← 主机 + 实时状态
● 实时更新中                      9月22日 周二 09:45:36
┌────────────────────────────────────────┐
│ ▌CPU 占用                          60 %│  ← 5 个指标块，各带一条迷你曲线
│  4 核 · 3100 MHz                       │
│  ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~     │
│ ▌内存                      4.4 / 11.6 GB│
│  已用 38% · 交换 0.0 GB                │
│  ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~     │
│ ▌功耗 / ▌网速(↓下载 ↑上传) / ▌磁盘剩余  │
├────────────────────────────────────────┤
│ 此刻最忙的程序              共 297 个进程│  ← 前 5 条
│  python3              24.9%     144 MB │
│  …                                     │
└────────────────────────────────────────┘
服务 6/6 运行中 · 温度 76°C · 负载 1.34 / 0.91 / 0.69
已开机 11 小时 21 分钟 · 网卡 enx… · 进程 297
```

**为什么不照搬看板整页**：看板概览页是给 1600x900 桌面视口设计的——侧栏导航、
服务列表、页脚按钮放进一张聊天图片全是噪音，手机上看不清也占满屏幕。这里只留
"一眼要看的东西"。**风格仍与看板一致**：同一套 CSS 变量配色、同一套曲线口径
（`chart.js` 的量程与渐变填充），只是重排成竖屏。

数据来自看板的**只读 API**（`/api/overview` + `/api/series`），图是 **bot 本机用
Pillow 重绘**的：不依赖浏览器/无头 Chromium，也不要求看板和 bot 同机（只要网络通）。
画布宽 900、**高度按内容算**（进程条数会变），保证竖屏且不留大片空白。

```bash
# .env —— 看板页面侧栏「账号 → 新建只读令牌」生成 dshk_… 填进来
AGENT_DASHBOARD_URL=http://127.0.0.1:8282
AGENT_DASHBOARD_TOKEN=dshk_xxxxxxxx
AGENT_POKE_ENABLED=1     # 0 = 关闭
AGENT_POKE_COOLDOWN=30   # 同会话冷却秒数；0 = 不限
```

| 维度 | 行为 |
|---|---|
| 触发 | 只认「戳的对象是 bot」的 poke；bot 自己戳别人回传的 notice 被忽略（防自激） |
| 权限 | **只给 SUPERUSERS**；群聊还必须在 `ALLOWED_GROUPS` 白名单里。未授权**静默**——不回「你没权限」（回话等于把机器信息的存在性也说出去） |
| 冷却 | 同会话默认 30 秒（`AGENT_POKE_COOLDOWN`）；被连点不会刷屏；**发送成功后才记**（取数/发送失败不占冷却） |
| 未配令牌 | 回一句提示，不发图（fail-closed） |
| 看板没就绪 | 采样线程未产出首份快照时回「稍后再戳」 |
| 指标不可用 | 报 `available: false` 的指标写「不可用」**且不画曲线**（历史点还在，照画就自相矛盾） |
| 渲染失败 | 缺 Pillow/中文字体时降级为一行文本摘要，**不发豆腐块图** |
| 取数失败 | 回一句人话原因（超时 / 令牌无效 / 连不上），不带堆栈 |

为什么是"重绘"而不是截图：bot 机器上通常没有浏览器，起无头浏览器只为画一张图
既重又脆。`agentcore/render/overview.py` 按看板那套配色与曲线口径重画；改样式时
两边（`dashboard/static/style.css`、`static/chart.js`）要一起看。

