"""NoneBot 薄插件：消息层 ↔ agentcore 适配层"""

import asyncio
import logging
import os
from pathlib import Path

# 进程内诊断事件（web 总览「最近事件」面板的数据源）；纯标量摘要，不带用户内容
from agentcore.boolenv import env_bool

logger = logging.getLogger(__name__)

matcher = None
admin = None
music_route = None
tts_route = None
poke_route = None
reboot_route = None
stats_route = None
memory_route = None
export_route = None
update_route = None
mcp_route = None


async def _mcp_sampling_chat(llm, messages, max_tokens):
    """MCP sampling 与主聊天共用账号级并发预算预占（M6/M12）。"""
    from agentcore.budget import get_budget

    budget = get_budget()
    reserve = getattr(budget, "reserve_chat", None)
    if reserve is None:
        # 兼容只实现 chat_blocked 的测试替身；manager 入口仍做硬闸检查。
        return await llm.chat(messages, max_tokens=max_tokens)
    ok, handle = reserve()
    if not ok:
        _blocked, reason = budget.chat_blocked()
        raise RuntimeError(reason or "MCP sampling budget exhausted")
    try:
        return await llm.chat(messages, max_tokens=max_tokens)
    finally:
        budget.release_chat(handle)


def _get_driver():
    from nonebot import get_driver

    return get_driver()


def _superuser_ids() -> list[int]:
    """SUPERUSERS 里可用的 QQ 号（ASCII 数字），已排序去重。

    L3（REVIEW-6ec3f7c..a36ea1d）：原用 ``uid.isdigit()``——全角 ``"１２３"`` 也能
    通过并 ``int()`` 成 123，于是含用户内容的告警/成长提议会被发到**另一个** QQ 号。
    AGENTS.md §5 明确要求 QQ 号用 ``isascii() and isdigit()``。
    """
    from agentcore.workspace.utils import load_superusers

    out: list[int] = []
    for uid in sorted(load_superusers()):
        s = str(uid).strip()
        if s.isascii() and s.isdigit():
            out.append(int(s))
        elif s:
            logger.warning("SUPERUSERS 中 %r 不是 ASCII 数字，已跳过（防发错人）", s)
    return out


async def _notify_superusers(bot, text: str) -> None:
    """私聊推送全部 superuser（embedding 告警与人格成长提议共用）。

    L5：单条发送失败不影响其余 superuser——避免"某个号被封/拉黑"导致整批告警丢失。
    """
    for uid in _superuser_ids():
        try:
            await bot.send_private_msg(user_id=uid, message=text)
        except Exception:
            logger.warning("推送 superuser %s 失败", uid, exc_info=True)


def _embedding_hint_for(exc: BaseException) -> str:
    """按异常类型给**对症**的排障指引（M16）。

    旧文案无论何种失败都写「Ollama 未启动 / CPU 太慢、调大 EMBEDDING_TIMEOUT」——
    对 404（模型名错）或 URL 写反是**错误指引**，会把运维引到错方向。
    """
    import httpx

    text = f"{exc!r}"
    if "404" in text or "not found" in text.lower() or "model" in text.lower():
        return "常见原因：EMBEDDING_MODEL 与服务商实际模型名不一致（或模型未部署）。"
    if isinstance(exc, httpx.UnsupportedProtocol) or "protocol" in text.lower():
        return (
            "常见原因：EMBEDDING_BASE_URL 少了 http:// 或 https://，"
            "或误把 /embeddings 路径也写了进去（客户端会自行拼接）。"
        )
    if "401" in text or "403" in text or "unauthorized" in text.lower():
        return "常见原因：EMBEDDING_API_KEY 无效或已过期。"
    return (
        "常见原因：Ollama 未启动，或本地 CPU 推理太慢导致请求超时"
        "（可调大 EMBEDDING_TIMEOUT、调小 EMBEDDING_BATCH）。"
    )


def _growth_max_chars_env() -> int:
    """`AGENT_PERSONA_GROWTH_MAX_CHARS` 解析：成长层注入 prompt 的字符上限。

    成长层与人格段在 prompt 里争的是同一件事（"怎么说话"）：人格 md 是叙事型
    长文，成长层是指令密度更高的短文本。这个旋钮是唯一的调温手段——调小直接
    降低成长层对人格的覆盖面积。脏值告警后回退默认 500；GrowthManager 构造里
    另有 max(50, ...) 兜底，故这里允许任意脏值而不炸启动。
    """
    raw = (os.getenv("AGENT_PERSONA_GROWTH_MAX_CHARS") or "").strip()
    if not raw:
        return 500
    try:
        return int(raw)
    except ValueError:
        logger.warning("AGENT_PERSONA_GROWTH_MAX_CHARS=%r 不是整数，回退 500", raw)
        return 500


def _growth_enabled_env() -> bool:
    """``AGENT_PERSONA_GROWTH_ENABLED``：0/false/no/off 关闭（默认开）。"""
    return env_bool("AGENT_PERSONA_GROWTH_ENABLED", True)


def _growth_active() -> bool:
    """是否构建成长层：显式开关为开 **且** interval > 0。

    抽成纯函数是为了能单测"关掉"这条分支——构造点埋在 ``_init_agent`` 里，
    直接测不到（2026-10-19 变异复核：删掉开关判断时全量套件仍绿）。
    """
    return _growth_enabled_env() and _growth_interval_env() > 0


def _growth_interval_env() -> int:
    """`AGENT_PERSONA_GROWTH_INTERVAL` 解析：>0 为轮数阈值，0/负值表示**关闭**（L5）。

    脏值告警后回退默认 30（而不是静默变成 1 = 最激进档）。
    """
    raw = (os.getenv("AGENT_PERSONA_GROWTH_INTERVAL") or "").strip()
    if not raw:
        return 30
    try:
        return int(raw)
    except ValueError:
        logger.warning("AGENT_PERSONA_GROWTH_INTERVAL=%r 不是整数，回退 30", raw)
        return 30


def _wire_growth_notify(growth, notify) -> None:
    """把「提议 → 私聊管理员」回调挂到成长层；growth 为 None（功能已关闭）时跳过。

    必须是 None 守卫而非裸赋值：startup 期 AttributeError 会冒泡出 ASGI
    lifespan 且 NoneBot 的 Lifespan 对 startup 函数无容错——`interval=0`
    （README 明文的关闭开关）曾因此让整个 bot 起不来。
    """
    if growth is not None:
        growth.on_proposal = notify


def _int_or(raw, default: int, *, label: str) -> int:
    """整数配置统一解析（env > config.yaml > 内置默认）：脏值/类型错误告警后
    回退 default，启动路径零抛异常——与 agentcore 侧 `_env_clamped_int` 同款
    纪律，一个 `AGENT_XXX_KEEP=7天` 之类的笔误不再炸掉整个 bot。"""
    try:
        return int(raw)
    except (TypeError, ValueError):
        logger.warning("%s=%r 不是整数，回退 %s", label, raw, default)
        return default


def _probe_timeout_seconds() -> float:
    """启动期 embedding 探测的墙钟上限（秒）。默认 10s，0 或脏值回退默认。

    M2（REVIEW-6ec3f7c..a36ea1d）：probe 曾是 on_startup 里唯一无上限的 await，
    embedding 不可达时把启动挂 ~15 分钟（与 probe_dim docstring 的"不阻塞启动"相反）。
    """
    raw = (os.getenv("EMBEDDING_PROBE_TIMEOUT") or "").strip()
    if not raw:
        return 10.0
    try:
        value = float(raw)
    except ValueError:
        logger.warning("EMBEDDING_PROBE_TIMEOUT=%r 不是数字，回退 10s", raw)
        return 10.0
    if value <= 0:
        logger.warning("EMBEDDING_PROBE_TIMEOUT=%r 非法（须 > 0），回退 10s", raw)
        return 10.0
    return value


def _music_env_ready() -> bool:
    """点歌的 env 前置闸门（依赖探测由 music_route 模块自身完成）。

    这里只查最便宜的两项 env，避免为没配功能的部署白 import 整个音乐模块
    （那会连带 import pysilk）。真正的 pysilk / ffmpeg 探测在
    ``music_route._missing_deps()`` 里，缺了只打日志、不注册 skill。
    """
    return bool(
        (os.getenv("AGENT_MUSIC_API_URL") or "").strip()
        and (os.getenv("NAPCAT_HTTP_URL") or "").strip()
    )


def _merge_music_group_grants(group_skills: dict) -> dict:
    """把点歌群白名单合并进 skill 的 group 授权表（见 ``_init_agent`` 调用处）。

    ``play_music`` 用**非 public** 权限串注册：未授权用户连 schema 都看不到，
    点歌白名单群（AGENT_MUSIC_ALLOWED_GROUPS）在这里显式拿到 ``play_music``
    授权。真正拦人的还有 handler 内的群白名单硬闸（两层都要）。
    """
    merged = {k: set(v) for k, v in (group_skills or {}).items()}
    try:
        from agentcore.music.gate import allowed_groups
    except Exception:  # pragma: no cover - agentcore.music 依赖异常时不影响启动
        logger.warning("点歌白名单合并失败（skill 授权可能不完整）", exc_info=True)
        return merged
    for g in allowed_groups():
        merged.setdefault(g, set()).add("play_music")
    return merged


def _tts_env_ready() -> bool:
    """TTS 是默认关闭的增量功能；未开启或未配 OneBot HTTP 时不导入。"""
    return env_bool("AGENT_TTS_ENABLED", False) and bool(
        (os.getenv("NAPCAT_HTTP_URL") or "").strip()
    )


def _merge_tts_group_grants(group_skills: dict) -> dict:
    """把 TTS 独立群白名单合并进 skill 授权表；空名单不授予任何群。"""
    merged = {k: set(v) for k, v in (group_skills or {}).items()}
    try:
        from agentcore.tts import load_config

        config = load_config()
        if not config.enabled:
            return merged
        for group_id in config.allowed_groups:
            merged.setdefault(group_id, set()).add("text_to_speech")
    except Exception:  # pragma: no cover - 配置损坏不能拖垮启动
        logger.warning("TTS 白名单合并失败（skill 授权可能不完整）", exc_info=True)
    return merged


def _register_tts_with_group_grants(skill_registry, checker) -> bool:
    """只有内置 TTS 真正注册成功时，才把独立群白名单授予该技能。"""
    if tts_route is None:
        return False
    registered = tts_route.register_tts_skill(skill_registry)
    if registered:
        checker.group_skills = _merge_tts_group_grants(checker.group_skills)
    return bool(registered)


def _revoke_tts_group_grants(checker) -> None:
    merged = {key: set(value) for key, value in checker.group_skills.items()}
    for skills in merged.values():
        skills.discard("text_to_speech")
    checker.group_skills = merged


def _load_plugin_modules():
    global matcher, admin, music_route, tts_route, poke_route, reboot_route, stats_route
    global memory_route, export_route, update_route, outbox_notice, mcp_route
    if matcher is None:
        import importlib

        _matcher = importlib.import_module(".matcher", __name__)
        _admin = importlib.import_module(".admin", __name__)
        # MCP 自然语言确认/取消与 elicitation：模块级 on_message 只在 import 时注册。
        try:
            mcp_route = importlib.import_module(".mcp_route", __name__)
        except Exception:
            logger.exception("MCP 交互模块加载失败，MCP 技能将不可用")
        # /cron 定时任务管理与 /openclaw 导入（均 superuser 私聊/白名单群），同口径隔离装载
        importlib.import_module(".cron_cmd", __name__)
        try:
            importlib.import_module(".tts_cmd", __name__)
        except Exception:
            logger.exception("TTS 命令模块加载失败，/tts 不可用（聊天不受影响）")
        matcher = _matcher
        admin = _admin
        # 群发言榜/词云命令（/发言榜、/词云）：与 reboot 同口径隔离装载——
        # 模块级 on_command 只在被 import 时注册；装载失败只降级该功能
        # （matcher 内的统计采集挂点随 matcher 装载，不受影响）。
        try:
            stats_route = importlib.import_module(".stats_route", __name__)
        except Exception:
            logger.exception("群统计命令模块加载失败，/发言榜 与 /词云 不可用")
        # /memory 长期记忆自助管理（M4-1）：与 stats_route 同口径隔离装载，
        # 装载失败只降级该命令，不影响普通聊天。
        try:
            memory_route = importlib.import_module(".memory_route", __name__)
        except Exception:
            logger.exception("记忆管理命令模块加载失败，/memory 不可用")
        # /export 当前会话导出：与 memory_route 同口径隔离装载。
        try:
            export_route = importlib.import_module(".export_route", __name__)
        except Exception:
            logger.exception("会话导出命令模块加载失败，/export 不可用")
        # 戳一戳 → 本机概览图（纯增量：不配看板令牌就只是不响应，见 poke 模块 docstring）。
        # 单独 try：依赖都是硬依赖，但"新功能装载失败"不该拖垮整个 bot 启动。
        try:
            poke_route = importlib.import_module(".poke", __name__)
        except Exception:
            logger.exception("戳一戳模块加载失败，该功能不可用（其余功能不受影响）")
        # /reboot 命令：模块级 on_command 只在被 import 时注册。2026-09-30 遗漏在此
        # 接线（reboot.py 提交时只加了 web 面的懒 import），线上表现为私聊 /reboot
        # 落给普通聊天、LLM 作答而不是重启。与 poke 同口径隔离：重启命令装载失败
        # 只降级该功能（web /api/reboot 的 handler 内懒 import 仍可用），不拖垮聊天。
        try:
            reboot_route = importlib.import_module(".reboot", __name__)
        except Exception:
            logger.exception(
                "重启命令模块加载失败，/reboot 不可用（聊天与 web 重启不受影响）"
            )
        # /update 在线更新：同口径隔离装载——模块级 on_command 只在被 import 时
        # 注册；装载失败只降级该命令，不影响聊天与其他命令。
        try:
            update_route = importlib.import_module(".update_cmd", __name__)
        except Exception:
            logger.exception("更新命令模块加载失败，/update 不可用")
        # 出站投递认账（P2）：模块导入时注册 on_bot_connect，启动后把上次
        # 停机前 uncertain 的主动投递通知主人。与 reboot 同口径隔离装载——
        # 装载失败只丢「悬空投递」通知，聊天/提醒/推送本身不受影响
        # （journal 记账在 Sink 侧，与这个通知模块是否装载无关）。
        try:
            outbox_notice = importlib.import_module(".outbox_notice", __name__)
        except Exception:
            logger.exception(
                "出站投递认账模块加载失败，悬空投递不会在启动时通知（记账仍正常）"
            )
    # 点歌是纯增量功能：没配 API / OneBot HTTP 就不导入，于是没有 skill、
    # 消息落给普通聊天。核心（agentcore/skills、matcher、outbound）不受影响。
    if music_route is None and _music_env_ready():
        try:
            import importlib

            music_route = importlib.import_module(".music_route", __name__)
        except Exception:
            # 与上面的 poke 同口径：纯增量模块 import 期坏了不能拖垮整个插件
            logger.exception("点歌模块加载失败，该功能不可用（其余功能不受影响）")

    if tts_route is None and _tts_env_ready():
        try:
            import importlib

            tts_route = importlib.import_module(".tts_route", __name__)
        except Exception:
            logger.exception("TTS 模块加载失败，该功能不可用（其余功能不受影响）")


def _reminder_tick_seconds() -> int:
    """解析 AGENT_REMINDER_TICK（提醒轮询间隔秒数）。

    L11：非整数值（如 "10s"）warning 并回退 30，不再让启动崩溃；
    结果钳制最小 5 秒（0/负数只会让轮询空转刷日志；scheduler 侧另有
    同值钳制，这里收敛解析源头）。
    """
    raw = (os.getenv("AGENT_REMINDER_TICK") or "").strip()
    default = 30
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("AGENT_REMINDER_TICK=%r 不是整数，回退为 %d 秒", raw, default)
        value = default
    return max(5, value)


async def _init_memory(db_url: str, dim: int, *, dim_verified: bool = False):
    """初始化存储：**迁移/版本错误 fail-closed**，其余 PG 故障回退内存。

    schema 版本高于代码、checksum 不符或有破坏性迁移待执行时，继续跑（无论连 PG
    还是降级内存）都会静默丢数据或写坏结构——这类错误必须让启动失败并留下日志。
    迁移/修复执行期的任何失败（含语法、权限、SQL 运行期错误）同样归入
    ``MigrationError`` 并 fail-closed；只有建池阶段（进入迁移之前）的故障
    仍降级为内存，保证聊天可用。

    评审 M3（REVIEW-46c85d1..6ec3f7c）：回退前必须 aclose 失败的 PgMemoryStore
    ——init 中途失败时连接池可能已建成，直接丢弃会让泄漏连接伴随进程终生
    （PgMemoryStore.aclose 对 pool=None 幂等，调用安全）。
    """
    from agentcore.memory.migrate import MigrationError
    from agentcore.memory.store import InMemoryMemoryStore, PgMemoryStore

    if not db_url:
        return InMemoryMemoryStore()
    memory = PgMemoryStore(db_url, dim=dim, dim_verified=dim_verified)
    try:
        await memory.init()
    except MigrationError as exc:
        logger.critical(
            "数据库 schema 迁移失败，拒绝继续启动：%s（修复后重启；"
            "破坏性迁移见 scripts/migrate.py up --allow-destructive --yes）",
            exc,
            exc_info=True,
        )
        try:
            await memory.aclose()
        except Exception:
            logger.warning("关闭迁移失败的 PG 存储时出错", exc_info=True)
        raise
    except Exception as exc:
        logger.error(
            "PG 初始化失败（%s），降级为内存存储；请检查 DATABASE_URL 与网络；"
            "长期记忆/归档/备份将仅在进程内保留，重启丢失",
            exc,
            exc_info=True,
        )
        try:
            await memory.aclose()
        except Exception:
            logger.warning("关闭初始化失败的 PG 存储时出错", exc_info=True)
        fallback = InMemoryMemoryStore()
        # M6：保留“曾配置 DB”的事实，健康心跳才能区分未配置与降级。
        fallback.db_url = db_url
        fallback.db_mode = "memory-fallback"
        return fallback
    return memory


# 在飞后台任务强引用（L1，REVIEW-a0a6bb4..6745556）：asyncio 只持弱引用，
# 无引用的任务可能在完成前被 GC 回收——与 growth._spawn/debounce._spawn 同纪律。
_BACKGROUND_TASKS: set[asyncio.Task] = set()


async def _init_group_stats(db_url: str):
    """初始化群发言统计：PG 优先，PG 失败降级内存（增益功能不阻塞启动）。

    与 _init_memory 同款降级哲学，但更宽松：统计挂了只丢"发言榜/词云"，
    聊天/记忆/备份全不受影响。返回 (store, collector)，关闭时两者皆 None。
    """
    from agentcore import groupstats

    if not groupstats.enabled():
        logger.info("群聊发言统计未开启（AGENT_GROUP_STATS=0）")
        return None, None
    try:
        store = await groupstats.open_store(db_url)
    except Exception:
        logger.exception(
            "群统计 PG 存储初始化失败，降级为内存（重启丢失统计历史）；"
            "请检查 DATABASE_URL；聊天与其他功能不受影响"
        )
        try:
            store = await groupstats.open_store("")
        except Exception:
            logger.exception("群统计内存存储初始化也失败，本功能关闭")
            return None, None
    collector = groupstats.configure(store)
    if collector is None:
        await store.aclose()
        return None, None
    # M2（REVIEW-1e0f5ae..a0a6bb4）：jieba 词典加载（~0.8s）不能撞在采集
    # 热路径上——后台线程预热，首条群消息到达前通常已完成。
    # L1（REVIEW-a0a6bb4..6745556）：强引用在飞任务——asyncio 只持弱引用，
    # 无引用的任务可能在完成前被 GC 回收（照抄 growth._spawn/debounce 纪律），
    # 否则预热静默失效、首条群消息退回事件循环内同步加载词典。
    from agentcore.groupstats import tokenize as _tokenize

    _prewarm_task = asyncio.create_task(asyncio.to_thread(_tokenize.prewarm))
    _BACKGROUND_TASKS.add(_prewarm_task)
    _prewarm_task.add_done_callback(_BACKGROUND_TASKS.discard)
    return store, collector


async def _init_group_archive(db_url: str):
    """初始化群消息原文归档：**仅 PG**，失败/无库 = 功能不可用（不降级）。

    与聚合统计不同：原文归档的意义就是持久化底账，降级成内存等于没有这个
    功能、还会给人"存了"的错觉——所以无 DATABASE_URL 或 init 失败都只告警。
    返回 (store, buffer)，不可用时两者皆 None。
    """
    from agentcore import groupstats
    from agentcore.groupstats.raw import RawArchiveStore

    if not groupstats.archive_enabled():
        return None, None
    if not db_url:
        logger.warning(
            "群消息原文归档已开启（AGENT_GROUP_ARCHIVE=1）但未配 DATABASE_URL："
            "原文归档需要 PG，本功能不可用（聚合统计/榜单/点评不受影响）"
        )
        return None, None
    store = RawArchiveStore(db_url)
    try:
        await store.init()
    except Exception:
        logger.exception(
            "群消息原文归档 PG 初始化失败，本功能不可用；请检查 DATABASE_URL"
        )
        try:
            await store.aclose()
        except Exception:
            logger.warning("关闭初始化失败的原文归档存储时出错", exc_info=True)
        return None, None
    buffer = groupstats.configure_archive(store)
    if buffer is None:
        await store.aclose()
        return None, None
    return store, buffer


def _build_skill_registry(CONFIG: dict):
    """装配技能注册表（权限/内置/点歌/本地/安装型），返回真实实例。"""
    from agentcore.skills.access import env_allowed_groups
    from agentcore.skills.builtin import register_builtin_skills
    from agentcore.skills.installer import SkillInstaller
    from agentcore.skills.local import load_local_skills
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry
    from agentcore.workspace.utils import load_superusers

    skills_cfg = CONFIG.get("skills", {}) or {}
    skill_default = skills_cfg.get("default_permission", "public")
    # 超管/群白名单统一并集：QQ SUPERUSERS/ALLOWED_GROUPS + 规范化飞书身份。
    nb_superusers = set(load_superusers())
    # skill 的 superuser 门唯一来源：.env SUPERUSERS（经 NoneBot config）。
    # 旧 config.yaml skills.permissions 段已移除：其 " * " 通配会把
    # PermissionChecker 变成对所有人放行，registry 层的 superuser 门
    # （ops/log_tail/db_query 等）形同虚设——handler 层二次校验是当时的
    # 唯一屏障，而那三类 skill 恰恰没有。P0 复现见 review/FIX-*.md。
    checker = PermissionChecker(
        superusers=nb_superusers,
        group_skills=_merge_music_group_grants({}),
        user_skills={},
        default_permission=skill_default,
        # 与入口 ACL 共用统一群白名单；不新增用户白名单。
        allowed_groups=set(env_allowed_groups()),
    )

    skill_registry = SkillRegistry(permission_checker=checker)
    try:
        from .agent_management import register_management_skills

        register_management_skills(skill_registry)
    except ImportError:
        # 管理能力模块尚未装配时不影响聊天；缺失必须显式留痕。
        logger.warning("管理技能注册函数不可用，管理能力降级", exc_info=True)
    register_builtin_skills(skill_registry)

    # 文字卡片图片：渲染在 agentcore（纯绘制），发送需要平台能力，故在适配层注册
    from .text_image import register_text_image_skill

    register_text_image_skill(skill_registry)

    # 数据透视表图片：同为纯绘制 + 平台发送，与文字卡片共用渲染闸门/投递层
    from .pivot_image import register_pivot_image_skill

    register_pivot_image_skill(skill_registry)

    skills_dir = os.getenv("AGENT_SKILLS_DIR", "data/skills")
    installer = SkillInstaller(skills_dir=Path(skills_dir))
    for manifest in installer.list_manifests():
        try:
            skill_registry.install(manifest)
        except ValueError as e:
            # 历史落盘的坏 manifest（如旧版 catalog 产出的 tool 型空桩）
            # 不让它在每次启动反复炸掉 wiring：跳过并告警，等管理员清理
            logger.warning("跳过无法安装的 skill %s：%s", manifest.name, e)

    # 聊天内 prompt skill 管理（超管私聊）：只操作安装器目录，不碰代码型技能。
    from agentcore.skills.admin_skills import register_skill_admin_skills

    register_skill_admin_skills(skill_registry, installer)

    # 本地自定义工具型技能（data/skills/*.py，部署者代码，opt-in）：在 prompt
    # 型 manifest 之后加载，两种介质同名都按「先到先得」处理（后者被拒+WARNING）。
    # 信任模型=部署者自担；安全边界（拒同名覆盖 / 目录不落 fs 可写工作区 /
    # 坏文件跳过不阻断启动）见 agentcore/skills/local.py 模块 docstring。
    load_local_skills(Path(skills_dir), skill_registry)

    # 让模块级/包级 `registry` 单例也指向真实实例（供外部 import 消费）。
    # 注意：`agentcore/skills/__init__.py` 用 `from .registry import registry`
    # 遮蔽了子模块名，`import agentcore.skills.registry as X` 会得到实例而非
    # 模块，所以这里用 importlib 取真正的模块对象来赋值（修复原空操作）。
    import importlib

    import agentcore.skills as _skills_pkg

    _skill_mod = importlib.import_module("agentcore.skills.registry")
    _skill_mod.registry = skill_registry
    _skills_pkg.registry = skill_registry

    # 点歌 skill（LLM 判断是否放歌）：music_route 已由 _load_plugin_modules
    # 条件导入——env 未配/依赖缺失时它是 None 或内部自行不注册，这里自然
    # 跳过，skill 不出现，消息照常走普通聊天，对核心零影响。
    if music_route is not None:
        music_route.register_music_skill(skill_registry)
    _register_tts_with_group_grants(skill_registry, checker)
    return skill_registry


def _build_growth(memory, llm):
    """人格成长层：关闭时返回 None；通知走 on_proposal 回调注入。"""
    # 人格成长层（成长型人格）：per-user 对话计数达阈值 → LLM 回顾提议 →
    # 私聊推送管理员确认（确认码）→ 滚动合并写入。通知走 on_proposal 回调
    # （agentcore 不认识 bot，与 embedding.on_error 同一注入模式）。
    #
    # L5（REVIEW-6ec3f7c..a36ea1d）：`AGENT_PERSONA_GROWTH_INTERVAL=0` 表示
    # **关闭该功能**（与仓库惯例一致：AGENT_HELP_IMAGE=0 / *_TIMEOUT=0）。
    # 旧实现用 max(1, ...) 把 0 变成 1 —— 语义反转成"每轮都触发回顾 + 私聊
    # 管理员"，且全仓无任何 env 能关掉它。
    from agentcore.personas.growth import GrowthManager

    growth = None
    if not _growth_active():
        logger.info(
            "人格成长层已关闭（ENABLED=%s, INTERVAL=%s）",
            os.getenv("AGENT_PERSONA_GROWTH_ENABLED", "1"),
            _growth_interval_env(),
        )
    else:
        growth = GrowthManager(
            memory,
            llm,
            interval=_growth_interval_env(),
            # 成长层字符上限：与人格段争"怎么说话"的唯一调温旋钮（2026-10-15）
            max_growth_chars=_growth_max_chars_env(),
        )

    async def _growth_proposal_notify(user_id: str, proposal: str, code: str) -> None:
        try:
            if not _driver.bots:
                return
            bot = next(iter(_driver.bots.values()))
            text = (
                f"🌱 人格成长提议（用户 {user_id}）：\n{proposal}\n\n"
                f"如认可请回复：确认成长 {code}（10 分钟内有效）"
            )
            await _notify_superusers(bot, text)
        except Exception:
            logger.warning("growth proposal notify failed", exc_info=True)

    # interval=0 时 growth 为 None（功能关闭）；挂接走带守卫的助手
    _wire_growth_notify(growth, _growth_proposal_notify)
    return growth


def _wire_archive(memory, CONFIG):
    """聊天记录 JSONL 归档（opt-in）：返回（可能被包装的）store 与归档器。"""
    # 记录保全：聊天记录 JSONL 归档（DB 之外，7 天滚动）+ 每日数据库备份。
    # 归档包在 store 外层，因此所有写入路径（对话/重置/工具结果）都会留痕。
    from agentcore.backup import ArchivingStore, MessageArchive

    archive_cfg = CONFIG.get("archive", {}) or {}
    archive = None
    if os.getenv("AGENT_ARCHIVE_ENABLED", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }:
        archive = MessageArchive(
            os.getenv("AGENT_ARCHIVE_DIR", archive_cfg.get("dir", "data/archive")),
            keep_days=_int_or(
                os.getenv("AGENT_ARCHIVE_KEEP_DAYS") or archive_cfg.get("keep_days", 7),
                7,
                label="AGENT_ARCHIVE_KEEP_DAYS/archive.keep_days",
            ),
        )
        memory = ArchivingStore(memory, archive)
    return memory, archive


def _register_doc_maintenance(scheduler):
    """每小时清理过期文档，不能只依赖下一次上传触发 TTL 淘汰。"""
    from agentcore.docs.store import maintenance

    async def _tick():
        await asyncio.to_thread(maintenance)

    scheduler.add_interval("docs_ttl", 3600, _tick, name="文档 TTL 清理")


def _register_reminder_jobs(scheduler, skill_registry, memory):
    """定时提醒：注册 LLM 工具 + 轮询投递，返回共享 Sink。"""
    # 定时提醒：注册 LLM 工具 + 每 30 秒检查一次到点提醒
    from agentcore.scheduler.reminder import ReminderService
    from agentcore.skills.reminder_skills import register_reminder_skills

    from .sink import Sink

    sink = Sink()
    # 超管集合唯一定义在 PermissionChecker（来自 .env SUPERUSERS）；提醒工具
    # 需要它来放行「跨用户取消」。取不到就按空集（fail-closed，普通用户语义）。
    checker = getattr(skill_registry, "permission_checker", None)
    superusers = set(getattr(checker, "superusers", None) or ())
    register_reminder_skills(skill_registry, memory, sink, superusers=superusers)
    reminders = ReminderService(memory, sink)
    # 轮询间隔：30 秒意味着提醒最多晚 30 秒送达；想更准时可调小
    # （AGENT_REMINDER_TICK，最小 5 秒；非法值自动回退 30，见 L11）
    tick = _reminder_tick_seconds()
    scheduler.add_interval("reminders", tick, reminders.tick, name="定时提醒投递")
    return sink


def _register_groupstats_jobs(scheduler, stats_collector, stats_route, archive_buffer):
    """群统计聚合/周报与群消息归档的调度任务（各自独立开关）。"""
    # 群发言统计：聚合落库（interval）+ 周报（cron）。flush 也决定榜单/
    # 词云的数据滞后上限；周报 cron 为空串 = 只保留群命令不自动推送。
    if stats_collector is not None:
        from agentcore import groupstats

        scheduler.add_interval(
            "group_stats_flush",
            groupstats.flush_seconds(),
            stats_collector.flush,
            name="群统计聚合落库",
        )
        weekly_cron = groupstats.cron()
        if weekly_cron and stats_route is not None:
            scheduler.add_cron(
                "group_stats_weekly",
                weekly_cron,
                stats_route.weekly_report,
                name="群发言榜/词云周报",
            )
    # 群消息原文归档：独立 flush interval（自己的周期与保留期）。
    # 不并进 group_stats_flush——两个功能可独立开关、独立周期。
    if archive_buffer is not None:
        from agentcore import groupstats

        scheduler.add_interval(
            "group_archive_flush",
            groupstats.archive_flush_seconds(),
            archive_buffer.flush,
            name="群消息原文归档落库",
        )


async def _build_push(
    memory, sink, llm, scheduler, CONFIG, *, driver=None, notify=None
):
    """定时内容推送：关闭/登记失败返回 None（响亮报错但不阻塞启动）。"""
    # 定时内容推送（M7）：与提醒共用 schedules 表与 Sink，但正文由 LLM 按
    # 配置的 prompt 生成（LLM 不可用/预算熔断时回退模板），详见
    # agentcore/scheduler/push.py。AGENT_PUSH_ENABLED=0 整体关闭。
    from agentcore.scheduler.push import PushService, load_push_config

    push_cfg = load_push_config(CONFIG)
    if not push_cfg.enabled:
        logger.info("定时内容推送已关闭（AGENT_PUSH_ENABLED=0）")
        push = None
    else:
        # 群目标 ACL 与主聊天路径同一套白名单（acl.ALLOWED_GROUPS），
        # 不在名单里的群直接停用任务并告警，不会把消息发出去。
        from .acl import ALLOWED_GROUPS

        async def _push_alert(text: str) -> None:
            try:
                if notify is not None:
                    await notify(text)
                    return
                drv = driver or _driver
                if drv is None or not getattr(drv, "bots", None):
                    return
                bot = next(iter(drv.bots.values()))
                await _notify_superusers(bot, text)
            except Exception:
                logger.warning("push alert notify failed", exc_info=True)

        push = PushService(
            memory,
            sink,
            llm,
            config=push_cfg,
            allowed_groups=ALLOWED_GROUPS,
            on_alert=_push_alert,
            # 每日每目标上限跨重启持久化（纯内存记账重启即清零=上限失效）
            state_file="data/push-state.json",
        )
        try:
            await push.register_jobs()
        except Exception:
            # 落库失败（DB 抖动等）不能让整个 bot 起不来：推送是增益功能，
            # 但必须响亮报错——静默丢任务比启动失败更难排查。
            logger.exception("定时内容推送任务登记失败，本次启动不注册 push job")
            push = None
        else:
            if push_cfg.jobs:
                scheduler.add_interval(
                    "push", push_cfg.tick, push.tick, name="定时内容推送"
                )
    return push


async def _build_nudge(
    memory, sink, engine, scheduler, CONFIG, *, driver=None, notify=None
):
    """主动联系：未配目标/登记失败返回 None；关闭状态也注册轮询。"""
    # 主动联系（nudge）：沉默检测器，bot 在私聊里主动开口。与 push 的分界：
    # push 是配置驱动的"公告"，nudge 要带人格/记忆/历史并且把发出的话写回
    # 对话历史（否则用户一回复就接不上）。配置在 data/nudge.json（每 tick
    # 热读），详见 agentcore/scheduler/nudge.py。
    from agentcore.scheduler.nudge import NudgeService, load_nudge_config

    nudge_cfg = load_nudge_config(config=CONFIG)
    nudge = None
    if not nudge_cfg.targets:
        logger.info(
            "主动联系未配置目标（%s 的 targets 为空），不注册；"
            "配好 targets 后需要重启一次才会注册服务（Web 上的首次保存也一样）",
            os.getenv("AGENT_NUDGE_CONFIG", "").strip() or "data/nudge.json",
        )
    else:

        async def _nudge_alert(text: str) -> None:
            try:
                if notify is not None:
                    await notify(text)
                    return
                drv = driver or _driver
                if drv is None or not getattr(drv, "bots", None):
                    return
                bot = next(iter(drv.bots.values()))
                await _notify_superusers(bot, text)
            except Exception:
                logger.warning("nudge alert notify failed", exc_info=True)

        nudge = NudgeService(
            memory,
            sink,
            engine,
            config=nudge_cfg,
            on_alert=_nudge_alert,
            # config.yaml 的 nudge 段要一直传给热读：文件缺失/损坏时它是
            # 回落值，否则同一个坏文件在启动时用 seed、首个 tick 掉回默认
            seed=CONFIG,
            scheduler=scheduler,
        )
        try:
            await nudge.register_targets()
        except Exception:
            # 与 push 同口径：登记失败不阻止启动，但要响亮报错
            logger.exception("主动联系目标登记失败，本次启动不注册 nudge job")
            nudge = None
        else:
            # 关闭状态也注册轮询：tick() 自己会拒绝动作（见 NudgeService.tick），
            # 这样 `/nudge on` 写完配置后下一个 tick 就生效，不必重启
            scheduler.add_interval(
                "nudge", nudge_cfg.tick_seconds, nudge.tick, name="主动联系"
            )
            if not nudge_cfg.enabled:
                logger.info(
                    "主动联系已注册但处于关闭状态（/nudge on 或改配置 enabled 生效）"
                )
    return nudge


def _build_cron_jobs(engine, sink, scheduler):
    """jobs.json 定时任务（OpenClaw 兼容）：到点让 agent 跑一轮并投递到指定会话。

    落点 ``data/cron/jobs.json``（出沙箱，AC-group-guest-mode D2；compose 已挂
    data/cron）。group_allowed 注入 acl 的群准入（M1 投递白名单）。只接管 ``payload.kind == "agent_turn"``——
    kb_digest / db_backup / 群统计 / 提醒轮询仍是系统运维任务，继续走 env
    （用 agent_turn 间接表达它们只会更脆：多一层 LLM 依赖，失败时连备份都不做）。

    **无文件/无 job 也注册轮询**：jobs.json 是手改即生效的配置，首次部署往往还没建；
    注册一个 60s 的空转 tick，用户事后放文件进去下一个周期就自动跑，无需重启。
    坏文件只告警不阻塞启动（定时任务是增益功能，不是关键路径）。
    """
    from agentcore.scheduler.agent_turn import AgentTurnRunner
    from agentcore.scheduler.cron_admin import set_runner_ref

    from .acl import group_allowed

    runner = AgentTurnRunner(
        engine, sink, scheduler=scheduler, group_allowed=group_allowed
    )
    if not runner.register():
        return None
    set_runner_ref(runner)  # /cron run 复用真实 engine/sink 试跑
    jobs, errors = _cron_jobs_snapshot()
    if errors:
        logger.warning(
            "jobs.json 存在配置错误（已跳过对应条目）：%s", "；".join(errors)
        )
    enabled = sum(1 for j in jobs if j.enabled)
    logger.info(
        "jobs.json 定时任务已注册：%d 条（%d 启用），目录 %s",
        len(jobs),
        enabled,
        _cron_jobs_dir(),
    )
    return runner


def _cron_jobs_snapshot():
    """读一次 jobs.json 用于启动日志；(jobs, errors)，坏文件返回 ([], [原因])。"""
    try:
        from agentcore.scheduler import jobs as jobs_mod

        return jobs_mod.load()
    except jobs_mod.JobsError as e:
        logger.warning("jobs.json 读取失败：%s", e)
        return [], [str(e)]


def _cron_jobs_dir() -> str:
    try:
        from agentcore.scheduler.jobs import cron_dir

        return str(cron_dir())
    except Exception:  # pragma: no cover - 导入失败不该影响启动
        return "data/cron"


def _register_backup_jobs(scheduler, archive, backup_cfg):
    """每日数据库备份 + 归档轮转（备份关闭时只保留归档清理）。"""
    # 每日数据库备份（连 facts/人格/知识库一起保），并把归档滚动清理接到同一调度
    backup_enabled = env_bool("AGENT_BACKUP_ENABLED", True)
    if backup_enabled:
        from agentcore.backup import backup_database

        backup_dir = os.getenv(
            "AGENT_BACKUP_DIR", backup_cfg.get("dir", "data/backups")
        )
        backup_mirror = (
            os.getenv("AGENT_BACKUP_MIRROR_DIR", backup_cfg.get("mirror_dir", ""))
            or None
        )
        backup_keep = _int_or(
            os.getenv("AGENT_BACKUP_KEEP") or backup_cfg.get("keep", 7),
            7,
            label="AGENT_BACKUP_KEEP/backup.keep",
        )
        backup_cron = os.getenv(
            "AGENT_BACKUP_CRON", backup_cfg.get("cron", "30 3 * * *")
        )
        db_url = os.getenv("DATABASE_URL", "")

        async def _daily_backup():
            if not db_url:
                logger.info("backup: 未配置 DATABASE_URL（内存模式），跳过数据库备份")
            else:
                await backup_database(
                    db_url, backup_dir, keep=backup_keep, mirror_dir=backup_mirror
                )
            if archive is not None:
                await archive.prune_async()

        scheduler.add_cron(
            "db_backup",
            backup_cron,
            _daily_backup,
            name="每日数据库备份 + 归档轮转",
        )
    elif archive is not None:
        scheduler.add_cron(
            "archive_prune", "20 3 * * *", archive.prune_async, name="归档滚动清理"
        )


try:
    _driver = _get_driver()
except Exception:
    # P1-5：区分「NoneBot 未初始化（测试/脚本环境，静默跳过）」与真实错误。
    from nonebot import get_driver as _gd

    try:
        _gd()
    except Exception:
        _driver = None
    else:
        logger.exception("qq_agent_adapter 加载失败（NoneBot 已初始化）")
        raise
else:

    @_driver.on_startup
    async def _init_agent():
        from plugins.agent_runtime.runtime import ensure_runtime

        runtime = await ensure_runtime(_driver)
        if matcher is not None:
            matcher.engine = runtime.engine

    @_driver.on_shutdown
    async def _shutdown_agent():
        runtime = getattr(_driver, "_agent_runtime", None)
        if runtime is not None:
            from plugins.agent_runtime.runtime import shutdown_runtime

            await shutdown_runtime(_driver)
            return
        # 兼容 runtime 尚未构建（启动失败/旧测试直接调钩子）的旧收尾路径。
        health = getattr(_driver, "_agent_health", None)
        if health is not None:
            await health.stop()
        from .lifecycle import shutdown_agent

        deb = None
        if matcher is not None:
            try:
                deb = matcher.get_debouncer()
            except Exception:
                logger.exception("get debouncer for shutdown failed")
        emb = getattr(_driver, "_agent_embedding", None)
        closers = [emb.aclose] if hasattr(emb, "aclose") else []
        from .media import aclose_shared_client as _media_aclose

        closers.append(_media_aclose)
        growth = getattr(getattr(_driver, "_agent_engine", None), "growth", None)
        growth_closer = getattr(growth, "aclose", None)
        stats_col = getattr(_driver, "_agent_group_stats", None)
        archive_buf = getattr(_driver, "_agent_group_archive", None)
        await shutdown_agent(
            debouncer=deb,
            memory=getattr(_driver, "_agent_memory", None),
            scheduler=getattr(_driver, "_agent_scheduler", None),
            stats_flush=stats_col.flush if stats_col is not None else None,
            archive_flush=archive_buf.flush if archive_buf is not None else None,
            growth_aclose=growth_closer,
            mcp_aclose=getattr(_driver, "_agent_mcp_aclose", None),
            extra_closers=closers,
        )


# ---------------------------------------------------------------------------
# 共享运行时扩展：QQ 平台专属能力
# ---------------------------------------------------------------------------
def _qq_debouncer_for_shutdown():
    if matcher is None:
        return None
    try:
        return matcher.get_debouncer()
    except Exception:
        logger.exception("get debouncer for shutdown failed")
        return None


def _build_persona_manager():
    from agentcore.personas import load_manager

    persona_manager = load_manager()
    return persona_manager


def _build_scheduler():
    from agentcore import tz
    from agentcore.scheduler import AgentScheduler

    return AgentScheduler(timezone=str(tz.zoneinfo()))


def _qq_prepare(runtime) -> None:
    async def _notify(text: str) -> None:
        bots = getattr(runtime.driver, "bots", None) or {}
        if not bots:
            return
        bot = next(iter(bots.values()))
        await _notify_superusers(bot, text)

    runtime.register_notifier("qq", _notify)
    runtime.register_debouncer("qq", _qq_debouncer_for_shutdown)
    _load_plugin_modules()
    runtime.services.update(
        {
            "admin": admin,
            "mcp_route": mcp_route,
            "stats_route": stats_route,
            "music_route": music_route,
            "tts_route": tts_route,
            "build_persona_manager": _build_persona_manager,
            "build_scheduler": _build_scheduler,
        }
    )


def _qq_mount_web() -> bool:
    from . import web as _web

    return bool(_web.mount_web())


def _qq_register_skills(runtime) -> None:
    registry = runtime.skill_registry
    checker = getattr(registry, "permission_checker", None)
    if checker is not None:
        checker.group_skills = _merge_music_group_grants(checker.group_skills)
    try:
        from .agent_management import register_management_skills

        register_management_skills(registry)
    except ImportError:
        logger.warning("管理技能注册函数不可用，管理能力降级", exc_info=True)

    try:
        from .text_image import register_text_image_skill

        register_text_image_skill(registry)
        from .pivot_image import register_pivot_image_skill

        register_pivot_image_skill(registry)
    except Exception:
        logger.exception("图片技能注册失败，图片能力降级")

    if music_route is not None:
        music_route.register_music_skill(registry)
    _register_tts_with_group_grants(registry, checker)

    if runtime.stats_store is not None and stats_route is not None:
        from agentcore import groupstats

        from .acl import ALLOWED_GROUPS as _ACL_GROUPS

        stats_route.register_group_review_skill(
            registry, runtime.stats_store, runtime.llm
        )
        weekly = groupstats.weekly_groups()
        bad = weekly - _ACL_GROUPS if _ACL_GROUPS else weekly
        if bad:
            logger.warning(
                "群统计周报白名单含不在 ALLOWED_GROUPS 的群：%s——这些群不会"
                "收到周报（推送白名单是 ALLOWED_GROUPS 的子集才有效）",
                sorted(bad),
            )


async def _qq_register_jobs(runtime) -> None:
    scheduler = runtime.scheduler
    memory = runtime.memory
    sink = _register_reminder_jobs(scheduler, runtime.skill_registry, memory)
    runtime.sink = sink
    _register_groupstats_jobs(
        scheduler, runtime.stats_collector, stats_route, runtime.group_archive_buffer
    )
    runtime.push = await _build_push(
        memory,
        sink,
        runtime.llm,
        scheduler,
        runtime.config,
        driver=runtime.driver,
        notify=runtime.notify_superusers,
    )
    runtime.nudge = await _build_nudge(
        memory,
        sink,
        runtime.engine,
        scheduler,
        runtime.config,
        driver=runtime.driver,
        notify=runtime.notify_superusers,
    )
    _build_cron_jobs(runtime.engine, sink, scheduler)
    backup_cfg = runtime.config.get("backup", {}) or {}
    _register_backup_jobs(scheduler, runtime.archive, backup_cfg)
    if matcher is not None:
        matcher.engine = runtime.engine


def _qq_embedding_progress(done: int, total: int) -> None:
    if admin is not None:
        admin.note_embedding_progress(done, total)


def _register_qq_extension() -> None:
    from plugins.agent_runtime.extensions import PlatformExtension, register_extension

    register_extension(
        PlatformExtension(
            name="qq",
            order=10,
            prepare=_qq_prepare,
            register_skills=_qq_register_skills,
            register_jobs=_qq_register_jobs,
            mount_web=_qq_mount_web,
            embedding_progress=_qq_embedding_progress,
        )
    )


_register_qq_extension()
