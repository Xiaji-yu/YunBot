# TTS 语音合成：云 MVP 实施记录与后续方案

> 状态：**云 MVP 已实现，待生产 canary 与真机播放验收**。日期：2026-12-10。
> 分支：`feat/tts`（从 `main` 切出）；本轮不自动 commit/push。
> 来源：生产沙箱备忘录 `data/workspace/memorandum.md` 事件 2「给云崽添加 TTS 文字转语音」。
> 表情包事项不在本任务范围内。

## 1. 当前交付范围

本期实现一条** provider 无关的云端 TTS 链路**：

```text
LLM 调用 text_to_speech(text)
  → 正文校验/归一
  → 跨进程字符配额与冷却预留
  → OpenAI 兼容 POST /v1/audio/speech（mp3）
  → 临时文件（0600，finally 清理）
  → 复用 ffmpeg + pysilk → SILK_V3
  → OneBot record 段 base64:// → 群聊或私聊
```

明确不做：

- 自动朗读不是非开即关：可按 0–100 概率把普通聊天回复改为语音；显式 `text_to_speech` skill 仍保留。
- 不做 ASR、变声、声音克隆、音色管理 Web UI。
- 不在 bot 进程内加载本地模型；本地模型只能作为独立 sidecar。
- 不允许 cron/unattended 调用，trusted cron 也不豁免。
- 不跟随 provider 重定向，不自动重试合成请求。
- 发送结果 `uncertain` 时绝不重发，也不静默降级成文字/文件。

## 2. 生产 provider  spike（verified）

使用生产现有 StepFun 凭据实测：

| 项目 | 结果 |
|---|---|
| `stepaudio-2.5-tts` | 可用；约 5 秒语音产出 79 KB mp3，接口约 1.52s |
| mp3 → SILK_V3 | 复用现有 `encode_to_silk`，约 0.16s，产出约 12 KB silk |
| `step-tts-2` / `step-tts-mini` / `stepaudio-3-tts` | 同一 key 下均 404 |
| ASCII `()` | StepFun 会把括号内内容当指令而不朗读；正文统一转全角 `（）` |
| 风格指令 | 不进用户正文；本期不开放 instruction 参数 |

因此默认模型固定为 `stepaudio-2.5-tts`，默认音色为 `wenrounvsheng`；代码仍只依赖 OpenAI 兼容协议，不包含供应商预设分支。

## 3. 模块与接线

| 位置 | 职责 |
|---|---|
| `agentcore/tts/config.py` | 读取 `AGENT_TTS_*`；独立 endpoint 与 key 成对选择（只改 endpoint 时必须显式配 key，绝不继承 LLM 凭据），否则复用 active OpenAI provider，再回落 `LLM_BASE_URL`/`LLM_API_KEY`；模型不沿用聊天模型 |
| `agentcore/tts/text.py` | 去首尾空白、归一空白、拒绝控制字符、Unicode 码点计数、ASCII 括号转全角、SHA-256 摘要 |
| `agentcore/tts/client.py` | OpenAI 兼容合成；禁重定向；流式限大小；校验 Content-Type 与 MP3 魔数；不自动重试 |
| `agentcore/tts/limits.py` | `data/state/tts-usage.json` 用量账本；fcntl 跨进程锁 + 进程内 RLock；0600 原子写；损坏 fail-closed |
| `agentcore/tts/service.py` | 并发闸门、整体 deadline、配额预留、临时音频、SILK 编码、群/私聊发送、固定状态返回 |
| `agentcore/outbound_errors.py` | 全仓唯一 `is_uncertain_send_error`；`file_sender.py` 兼容 re-export，music sender 直接复用，消除延迟 import `agentcore.skills` 的冲突 |
| `agentcore/music/sender.py` | 泛化群/私聊语音发送；旧 `send_group_voice` 签名与行为保持；新增 `send_private_voice` |
| `plugins/qq_agent_adapter/tts_route.py` | 条件注册、schema、独立群白名单、私聊 superuser、cron 拒绝；按概率把普通回复改为语音，显式 skill 本轮去重 |
| `plugins/qq_agent_adapter/tts_cmd.py` | superuser `/tts on|off|N|温度 N`；两键原子持久化、运行态同步、动态注册/注销与失败回滚 |
| `agentcore/tts/turn.py` | 聊天轮次 ContextVar；显式 TTS 后抑制本轮自动语音 |
| `plugins/qq_agent_adapter/__init__.py` | 惰性导入、群授权合并、在本地自定义技能之后注册以查重；常驻加载 `/tts` |
| `agentcore/loop/engine.py` | TTS 入参整体脱敏（不信任参数形状/键名）；重复调用签名只存摘要；unattended 隐藏且执行层硬拒；uncertain 后本轮禁止再次执行 |

`agentcore/tts` 不 import nonebot；QQ 适配只在插件层。

## 4. skill 契约

名称：`text_to_speech`

```json
{
  "type": "object",
  "properties": {
    "text": {
      "type": "string",
      "description": "需要朗读的纯文本正文；不要包含模型/音色/速度指令"
    }
  },
  "required": ["text"],
  "additionalProperties": false
}
```

- `permission="restricted"`，显式 `sessions="all"`，否则群白名单成员看不到 schema。
- 不暴露 model / voice / speed / instruction。
- 工具结果只返回固定状态与短文案：`ok` / `failed` / `uncertain` / `rejected`。
- 不返回音频、base64、provider 原始错误或正文。
- skill 描述要求模型成功后只确认「已发送」，不复述正文，避免用户收到两遍内容。

## 5. 配置（16 个 `AGENT_TTS_*` 键）

| 配置 | 默认 | Web 写面 | 说明 |
|---|---:|---|---|
| `AGENT_TTS_ENABLED` | `0` | 可写，重启生效 | 总开关；关闭时不注册 skill |
| `AGENT_TTS_VOICE_PROBABILITY` | `0` | 可写，热生效 | 普通聊天回复自动改为语音的百分比；0=关闭，100=每轮；`/tts` 命令即时修改 |
| `AGENT_TTS_MODEL` | `stepaudio-2.5-tts` | 可写，热生效 | provider 必须支持 |
| `AGENT_TTS_VOICE` | `wenrounvsheng` | 可写，热生效 | provider 必须支持 |
| `AGENT_TTS_BASE_URL` | 空 | 可写、secret（只写不回显） | 留空复用 active OpenAI provider；显式覆盖时必须同时配 `AGENT_TTS_API_KEY` |
| `AGENT_TTS_API_KEY` | 空 | 可写、secret（只写不回显） | 与 URL 均留空时复用 active provider 凭据；只覆盖 key 时沿用默认端点 |
| `AGENT_TTS_ALLOWED_GROUPS` | 空 | 可写（危险键，CSV 须 ASCII 数字） | 独立群白名单；空=全部拒绝，不继承 `ALLOWED_GROUPS` |
| `AGENT_TTS_MAX_CHARS` | `300` | 可写，热生效 | Unicode 码点上限 |
| `AGENT_TTS_ACCOUNT_COOLDOWN` | `10` | 可写，热生效 | 账号级冷却秒数；0=关闭 |
| `AGENT_TTS_USER_COOLDOWN` | `30` | 可写，热生效 | 每用户冷却秒数；0=关闭 |
| `AGENT_TTS_GROUP_DAILY_CHARS` | `3000` | 可写，热生效 | 每群每日字符配额；0=不限 |
| `AGENT_TTS_GLOBAL_DAILY_CHARS` | `10000` | 可写，热生效 | 全局每日字符配额；0=不限 |
| `AGENT_TTS_PROVIDER_TIMEOUT` | `30` | 可写，热生效 | provider HTTP 超时秒数 |
| `AGENT_TTS_DEADLINE` | `60` | 可写，热生效 | 单次总截止时间秒数 |
| `AGENT_TTS_MAX_AUDIO_MB` | `5` | 可写，热生效 | provider 音频响应上限 |
| `AGENT_TTS_USAGE_FILE` | `data/state/tts-usage.json` | 可写（结构路径，须绝对路径） | 跨进程用量账本路径 |

设置簇「语音合成」已加入 `settings_spec.py`，Web 簇总数 19 → 20；`/agent-web` 另有独立「语音」标签，展示安全状态摘要并复用同源配置与两段确认写入，设置簇只留跳转。2026-12-11 起 URL、key、ACL、结构路径也在写面内（凭据只写不回显，危险键保存前提示影响）。

QQ 命令（仅 superuser，常驻加载）：

- `/tts`：查看开关与概率；
- `/tts on`：开启并设为 100%；
- `/tts off` 或 `/tts 0`：关闭并设为 0%；
- `/tts N`：设置 0–100 概率，N>0 同时开启；
- `/tts 温度 N` / `/tts temp N`：同上。

命令把 `AGENT_TTS_ENABLED` 与 `AGENT_TTS_VOICE_PROBABILITY` 一起原子写入 `.env` 并同步运行态；启用前预检依赖与同名技能，失败恢复文件、环境、技能和群授权。自动语音命中后只发语音；`failed`/`rejected` 回落原文字，`uncertain` 绝不补发。显式 `text_to_speech` 已执行的轮次不再自动朗读确认文字。

## 6. 配额、失败与发送语义

- 每次调用先原子预留字符数并记录账号/用户冷却，再请求 provider。
- 只有明确未被服务端接受的 4xx（400/401/403/404/405/413/415/422/429）回滚字符与本次冷却。
- 408、5xx、超时、断连、坏响应均按结果不确定，保留配额与冷却。
- 合成已成功但转码失败：保留配额，返回 `failed`。
- 发送 `failed`：不重发；发送 `uncertain` 或未知状态：返回 `uncertain`，绝不重发。
- 临时 mp3 使用 `O_EXCL` + `O_NOFOLLOW` + 0600，位于系统临时目录，`TemporaryDirectory` 最终清理。
- 日志只含状态、字符数、摘要、音频字节数、会话键；不含正文、key、label、响应正文。发送结果不确定时以 WARNING 显式记录 `TTS_SEND_UNCERTAIN 语音发送失败：结果不确定，未补发、未重发`；确定失败记录 `TTS_SEND_FAILED`。
- 历史与工具日志中的 TTS **整个入参**替换为 `<tts text N chars sha256=...>`；无论模型使用 `text`、其它键、数组还是裸字符串，都不保留原文。重复调用熔断只存参数摘要，告警日志不记录 TTS 原参。
- TTS 返回 `uncertain` 后，本轮立即停用该 skill 并硬拒绝后续调用（含同一步多个调用），不依赖冷却或模型自觉。

## 7. 权限矩阵

| 场景 | 结果 |
|---|---|
| 默认关闭 | 不注册 skill |
| ffmpeg/pysilk/OneBot HTTP/provider 配置缺失 | 不注册 skill，启动日志说明原因 |
| 本地自定义技能已占用 `text_to_speech` | 不覆盖，保留自定义实现；内置 TTS 未注册成功时不授予 TTS 群白名单；`/tts off` 也不撤销同名自定义技能已有的群授权 |
| 群在 `AGENT_TTS_ALLOWED_GROUPS` | 可用 |
| 群不在独立白名单（含 superuser） | handler 拒绝 |
| 私聊 superuser | 可用 |
| 私聊非 superuser | registry 与 handler 双层拒绝 |
| `cron:` 伪用户 / trusted cron | handler 拒绝，权限身份不改变数据身份 |
| 通用 `unattended=True` | schema 隐藏 + engine 执行层硬拒，handler 收不到调用 |

## 8. 测试与已验证结果

新增/扩展：

- `tests/test_tts.py`：配置、正文、provider、配额、服务编排、临时文件、真实 ffmpeg/pysilk 可选集成。
- `tests/test_tts_route.py`：条件注册、查重、schema、群白名单、私聊 ACL、cron、插件接线。
- `tests/test_mcp_engine.py`：TTS 整个入参历史/日志脱敏、重复调用日志、uncertain 连调/同一步熔断、unattended 硬拒。
- `tests/test_music.py`：私聊发送、严格 ASCII ID、三态与共享判据（发送层子任务）。
- `tests/test_web_settings.py` / `tests/test_web_settings_write.py`：TTS 设置簇与 env/schema 一致性、独立语音页状态块/接线/JS 委托。
- `tests/test_tts_cmd.py`：`/tts` 解析、权限、两键持久化、回滚、审计、动态注册/注销与预检。
- `tests/test_matcher.py`：自动语音 ok/uncertain/failed/rejected 的投递语义。

本轮已实际运行（verified）：

```text
pytest tests/test_tts.py tests/test_tts_route.py tests/test_mcp_engine.py \
       tests/test_music.py tests/test_file_sender.py tests/test_music_route.py -q
354 passed, 17 warnings

pytest tests/test_web_settings.py tests/test_web_settings_write.py -k 'schema_covers_env_example_and_invariants or TestClusters' -q
9 passed, 235 deselected

scripts/check_review_docs.py --write-stats（内部执行全量 pytest）
127 个测试文件，5013 收集：4923 passed + 90 skipped

ruff check / ruff format --check（全仓）
通过

pyright agentcore
0 errors, 0 warnings
```

变异复核（改坏 → 相关用例失败 → 精确还原）已覆盖：

1. 去掉群白名单判断 → 2 条 ACL 用例失败。
2. 去掉私聊 superuser 判断 → handler 纵深用例失败。
3. 去掉字符上限 → 边界用例失败。
4. 把发送 uncertain 改成 ok → uncertain 用例失败。
5. 去掉注册查重 → 自定义技能覆盖用例失败。
6. 禁止 4xx 配额回滚 → 回滚用例失败。
7. 独立 endpoint 继承 provider key → 凭据隔离用例失败。
8. TTS 脱敏退化为只处理 dict 的 text 键 → 4 条任意形状用例失败。
9. 不锁 uncertain 状态 → 连调与同一步用例失败。
10. 移除 unattended 执行层硬闸 → 无人值守用例失败。
11. 同名自定义技能仍合并 TTS 群授权 → 授权隔离用例失败。
12. 移除 Web 数值上限 → 设置 schema 用例失败。
13. 概率边界放宽 → 配置边界/非法值用例失败。
14. 自动语音跳过 ACL → 群白名单与私聊权限用例失败。
15. 不确定结果仍回落文字 → matcher 投递语义用例失败。
16. 显式 TTS 后仍自动朗读 → 轮次去重用例失败。
17. `/tts` 去掉 superuser 检查 → 命令权限用例失败。
18. 同名自定义技能被启用命令采纳 → 预检用例失败。
19. `/tts off` 无条件撤销同名技能群授权 → 自定义技能授权保留用例失败。

## 9. 上线步骤（待执行）

1. 保持 `AGENT_TTS_ENABLED=0`，确认部署已包含 ffmpeg 与 silk-python。
2. 确认 active OpenAI provider 的 endpoint/key 可用于 `stepaudio-2.5-tts`；必要时配置独立 `AGENT_TTS_BASE_URL`/`AGENT_TTS_API_KEY`。
3. 仅配置一个 canary 群到 `AGENT_TTS_ALLOWED_GROUPS`，开启 `AGENT_TTS_ENABLED=1` 并重启；自动语音先用 `/tts 10` 低概率试运行，稳定后再调高。
4. 在该群发送：「云崽，把下面这段话读出来：……」；确认 QQ 端实际播放 SILK_V3。
5. 超管私聊复测；非超管私聊、非白名单群、cron 均应拒绝。
6. 观察 provider 延迟、silk 字节数、用量账本、错误状态与日志脱敏。
7. 稳定后再逐步扩大群白名单；默认音色与首批群号仍需管理员确认。

回滚：`AGENT_TTS_ENABLED=0` 并重启；handler 也会实时拒绝已注册实例的调用。

## 10. 本地模型备选（未实施）

统一策略：本地服务作为 sidecar 暴露 OpenAI 兼容 `/v1/audio/speech`，bot 只改 `AGENT_TTS_BASE_URL`，输出仍走现有 SILK 链路。

| 方案 | GTX 1060 6GB 结论 |
|---|---|
| Kokoro-82M | 最稳默认；CPU 可跑，Apache-2.0，中文音色需实测 |
| Piper / sherpa-onnx | CPU/ARM 友好，音色偏机械，适合兜底 |
| GPT-SoVITS | 需要声音克隆时选；1060 6GB 推理可行，训练不建议 |
| Qwen3-TTS 0.6B | 可实验；Pascal 无 Tensor Core，BF16/FlashAttention 兼容性需固定环境实测 |
| CosyVoice2 0.5B | 可实验；6GB 较紧，建议 FP16 短句单并发 |
| IndexTTS2 0.8B | 6GB 紧张，许可需核对 |
| Qwen3-TTS 1.7B / CosyVoice3 / Fish Speech S2 | 不建议在该显卡稳定部署（显存与/或许可限制） |

主音色仍建议保持 StepFun `stepaudio-2.5-tts`；本地默认 Kokoro，本地克隆用 GPT-SoVITS。
