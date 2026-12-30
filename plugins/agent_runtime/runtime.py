"""QQ / 飞书共享的进程内 Agent 运行时。

同一进程内两个平台共享 engine / memory / persona / KB / 技能注册表 /
scheduler / LLM / Web / 健康检查；平台差异通过 ``PlatformExtension`` 钩子
注入（通知、平台专属技能与 jobs、停机 quiesce / debounce / closer）。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from agentcore import tz
from agentcore.boolenv import env_bool
from agentcore.diagnostics import record as _diag_record
from agentcore.platform_ids import load_feishu_allowed_groups, load_feishu_superusers
from agentcore.skills.access import env_allowed_groups
from agentcore.workspace.utils import load_superusers
from plugins.agent_runtime.acl_common import DENY_MESSAGE  # re-export for tests
from plugins.agent_runtime.extensions import PlatformExtension, get_extensions
from plugins.agent_runtime.lifecycle import shutdown_agent as _lifecycle_shutdown

logger = logging.getLogger(__name__)


def _env_int_or(raw: Any, default: int, *, label: str) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        logger.warning("%s=%r 不是整数，回退 %s", label, raw, default)
        return default


# ---------------------------------------------------------------------------
# 共享配置解析辅助
# ---------------------------------------------------------------------------
def embedding_hint_for(exc: BaseException) -> str:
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


def growth_max_chars_env() -> int:
    raw = (os.getenv("AGENT_PERSONA_GROWTH_MAX_CHARS") or "").strip()
    if not raw:
        return 500
    try:
        return int(raw)
    except ValueError:
        logger.warning("AGENT_PERSONA_GROWTH_MAX_CHARS=%r 不是整数，回退 500", raw)
        return 500


def growth_enabled_env() -> bool:
    return env_bool("AGENT_PERSONA_GROWTH_ENABLED", True)


def growth_interval_env() -> int:
    raw = (os.getenv("AGENT_PERSONA_GROWTH_INTERVAL") or "").strip()
    if not raw:
        return 30
    try:
        return int(raw)
    except ValueError:
        logger.warning("AGENT_PERSONA_GROWTH_INTERVAL=%r 不是整数，回退 30", raw)
        return 30


def growth_active() -> bool:
    return growth_enabled_env() and growth_interval_env() > 0


def probe_timeout_seconds() -> float:
    raw = (os.getenv("EMBEDDING_PROBE_TIMEOUT") or "").strip()
    if not raw:
        return 10.0
    try:
        value = float(raw)
    except ValueError:
        logger.warning("EMBEDDING_PROBE_TIMEOUT=%r 不是数字，回退 10s", raw)
        return 10.0
    if value <= 0 or not math.isfinite(value):
        logger.warning("EMBEDDING_PROBE_TIMEOUT=%r 非法（须 > 0），回退 10s", raw)
        return 10.0
    return value


def reminder_tick_seconds() -> int:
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


async def init_memory(db_url: str, dim: int, *, dim_verified: bool = False):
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
        fallback.db_url = db_url
        fallback.db_mode = "memory-fallback"
        return fallback
    return memory


_BACKGROUND_TASKS: set[asyncio.Task] = set()


async def init_group_stats(db_url: str):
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
    from agentcore.groupstats import tokenize as _tokenize

    task = asyncio.create_task(asyncio.to_thread(_tokenize.prewarm))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return store, collector


async def init_group_archive(db_url: str):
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


def wire_archive(memory, config: dict):
    from agentcore.backup import ArchivingStore, MessageArchive

    archive_cfg = config.get("archive", {}) or {}
    archive = None
    if os.getenv("AGENT_ARCHIVE_ENABLED", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }:
        archive = MessageArchive(
            os.getenv("AGENT_ARCHIVE_DIR", archive_cfg.get("dir", "data/archive")),
            keep_days=_env_int_or(
                os.getenv("AGENT_ARCHIVE_KEEP_DAYS") or archive_cfg.get("keep_days", 7),
                7,
                label="AGENT_ARCHIVE_KEEP_DAYS/archive.keep_days",
            ),
        )
        memory = ArchivingStore(memory, archive)
    return memory, archive


def register_doc_maintenance(scheduler) -> None:
    from agentcore.docs.store import maintenance

    async def _tick():
        await asyncio.to_thread(maintenance)

    scheduler.add_interval("docs_ttl", 3600, _tick, name="文档 TTL 清理")


def wire_growth_notify(growth, notify) -> None:
    if growth is not None:
        growth.on_proposal = notify


def build_growth(memory, llm, notify):
    from agentcore.personas.growth import GrowthManager

    growth = None
    if not growth_active():
        logger.info(
            "人格成长层已关闭（ENABLED=%s, INTERVAL=%s）",
            os.getenv("AGENT_PERSONA_GROWTH_ENABLED", "1"),
            growth_interval_env(),
        )
    else:
        growth = GrowthManager(
            memory,
            llm,
            interval=growth_interval_env(),
            max_growth_chars=growth_max_chars_env(),
        )

    async def _growth_proposal_notify(user_id: str, proposal: str, code: str) -> None:
        try:
            text = (
                f"🌱 人格成长提议（用户 {user_id}）：\n{proposal}\n\n"
                f"如认可请回复：确认成长 {code}（10 分钟内有效）"
            )
            await notify(text)
        except Exception:
            logger.warning("growth proposal notify failed", exc_info=True)

    wire_growth_notify(growth, _growth_proposal_notify)
    return growth


async def _mcp_sampling_chat(llm, messages, max_tokens):
    """MCP sampling 与主聊天共用账号级并发预算预占。"""
    from agentcore.budget import get_budget

    budget = get_budget()
    reserve = getattr(budget, "reserve_chat", None)
    if reserve is None:
        return await llm.chat(messages, max_tokens=max_tokens)
    ok, handle = reserve()
    if not ok:
        _blocked, reason = budget.chat_blocked()
        raise RuntimeError(reason or "MCP sampling budget exhausted")
    try:
        return await llm.chat(messages, max_tokens=max_tokens)
    finally:
        budget.release_chat(handle)


# ---------------------------------------------------------------------------
# 共享运行时
# ---------------------------------------------------------------------------
class AgentRuntime:
    def __init__(self, driver: Any):
        self.driver = driver
        self.config: dict = {}
        self.embedding = None
        self.memory = None
        self.archive = None
        self.stats_store = None
        self.stats_collector = None
        self.group_archive_store = None
        self.group_archive_buffer = None
        self.skill_registry = None
        self.llm = None
        self.mcp_manager = None
        self.mcp_aclose = None
        self.persona_manager = None
        self.growth = None
        self.kb = None
        self.engine = None
        self.scheduler = None
        self.sink = None
        self.push = None
        self.nudge = None
        self.health = None
        self.web_mounted: bool | None = None
        self.services: dict[str, Any] = {}
        self.started = False
        self.shutdown_complete = False
        self._shutdown_task: asyncio.Task[None] | None = None
        self._notifiers: dict[str, Callable[[str], Awaitable[None]]] = {}
        self._quiescers: dict[str, Callable[[], Awaitable[None]]] = {}
        self._debouncers: dict[str, Callable[[], Any]] = {}
        self._extra_closers: dict[str, Callable[[], Awaitable[None]]] = {}

    # ---- 平台扩展动态登记 ----
    def register_notifier(
        self, name: str, notifier: Callable[[str], Awaitable[None]]
    ) -> None:
        self._notifiers[name] = notifier

    def register_quiesce(
        self, name: str, callback: Callable[[], Awaitable[None]]
    ) -> None:
        self._quiescers[name] = callback

    def register_debouncer(self, name: str, getter: Callable[[], Any]) -> None:
        self._debouncers[name] = getter

    def register_extra_closer(
        self, name: str, callback: Callable[[], Awaitable[None]]
    ) -> None:
        self._extra_closers[name] = callback

    async def notify_superusers(self, text: str) -> None:
        """向各平台注册的超管通知通道广播；单平台失败隔离。"""
        for name, notifier in list(self._notifiers.items()):
            try:
                await notifier(text)
            except Exception:
                logger.warning("notifier %s failed", name, exc_info=True)

    def _extension_progress(self, done: int, total: int) -> None:
        for ext in get_extensions():
            cb = ext.embedding_progress
            if cb is None:
                continue
            try:
                cb(done, total)
            except Exception:
                logger.warning(
                    "extension %s embedding_progress failed", ext.name, exc_info=True
                )

    async def _call_extension_hook(self, ext: PlatformExtension, hook_name: str):
        hook = getattr(ext, hook_name, None)
        if hook is None:
            return
        try:
            result = hook(self)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception(
                "platform extension %s hook %s failed", ext.name, hook_name
            )

    # ---- 构建核心 ----
    async def start(self) -> AgentRuntime:
        if self.started:
            return self
        extensions = get_extensions()
        for ext in extensions:
            await self._call_extension_hook(ext, "prepare")

        await self._build_core(extensions)
        self.started = True
        return self

    async def _build_core(self, extensions: list[PlatformExtension]) -> None:
        import yaml

        from agentcore.embedding import dim_is_verified, load_embedding_client_from_env
        from agentcore.loop.engine import AgentEngine
        from agentcore.rag import KnowledgeBase
        from agentcore.scheduler import AgentScheduler
        from agentcore.skills.registry import get_shared_llm_client

        cfg_path = os.getenv("AGENT_CONFIG", "config.yaml")
        with open(cfg_path, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
        self.config = config

        embedding = load_embedding_client_from_env()

        async def _embedding_error_notify(exc: Exception) -> None:
            try:
                text = (
                    f"⚠️ 向量服务调用失败（{type(exc).__name__}）：{exc!r}\n"
                    + embedding_hint_for(exc)
                    + "\n本次调用已失败：本轮召回/事实抽取跳过（不会写入垃圾向量）。"
                    "交互路径的重试受 EMBEDDING_INTERACTIVE_BUDGET 约束。"
                )
                await self.notify_superusers(text)
            except Exception:
                logger.warning("embedding notify push failed", exc_info=True)
            _diag_record(
                "embedding_error",
                error=type(exc).__name__,
                hint=embedding_hint_for(exc)[:40],
            )

        embedding.on_error = _embedding_error_notify
        embedding.on_progress = self._extension_progress
        try:
            embedding_dim = await asyncio.wait_for(
                embedding.probe_dim(), timeout=probe_timeout_seconds()
            )
            dim_verified = dim_is_verified(getattr(embedding, "dim_source", None))
        except TimeoutError:
            embedding_dim = embedding.dim
            dim_verified = False
            logger.warning(
                "embedding probe 超时（>%ss），回退配置维度 dim=%s；不阻塞启动"
                "（维度未证实：禁止破坏性维度迁移）",
                probe_timeout_seconds(),
                embedding_dim,
            )
        except Exception:
            embedding_dim = embedding.dim
            dim_verified = False
            logger.exception(
                "embedding probe failed, fallback dim=%s; facts recall may degrade"
                "（维度未证实：禁止破坏性维度迁移）",
                embedding_dim,
            )
        self.embedding = embedding

        db_url = os.getenv("DATABASE_URL", "")
        memory = await init_memory(db_url, embedding_dim, dim_verified=dim_verified)
        self.memory = memory
        self.stats_store, self.stats_collector = await init_group_stats(db_url)
        (
            self.group_archive_store,
            self.group_archive_buffer,
        ) = await init_group_archive(db_url)

        self.skill_registry = self._build_shared_skill_registry(config)

        try:
            from agentcore.llm.providers import ensure_migrated as _ensure

            _ensure()
        except Exception:
            logger.warning("LLM providers 迁移失败，继续用 env 配置", exc_info=True)
        try:
            from agentcore.skills.search_providers import ensure_migrated as _ensure

            _ensure()
        except Exception:
            logger.warning("search providers 迁移失败，继续用 env 配置", exc_info=True)

        llm = get_shared_llm_client()
        self.llm = llm

        async def _llm_fallback_notify(ev: dict) -> None:
            try:
                kind = ev.get("kind")
                if kind == "switched":
                    cooldown = int(ev.get("cooldown") or 0)
                    text = (
                        "⚠️ 主模型不可用，已切换到备用模型\n"
                        f"主模型：{ev.get('primary_model')}\n"
                        f"备用模型：{ev.get('fallback_model')}\n"
                        f"错误类型：{ev.get('error')}\n"
                        "对话仍在继续（走备用线路）；恢复后我会再通知你。"
                    )
                    if cooldown > 0:
                        text += f"\n（持续故障每 {cooldown // 60} 分钟最多提醒一次）"
                elif kind == "recovered":
                    text = (
                        "✅ 主模型已恢复\n"
                        f"主模型：{ev.get('primary_model')}\n"
                        f"已停用备用模型 {ev.get('fallback_model')}"
                    )
                else:
                    text = f"LLM 主备状态变化：{kind}"
                await self.notify_superusers(text)
            except Exception:
                logger.warning("llm fallback notify push failed", exc_info=True)
            _diag_record(
                kind,
                primary_model=ev.get("primary_model"),
                fallback_model=ev.get("fallback_model"),
                error=ev.get("error"),
            )

        llm.on_fallback = _llm_fallback_notify

        await self._start_mcp()

        from agentcore.skills.llm_info import register_llm_info_skills

        register_llm_info_skills(self.skill_registry, llm)

        for ext in extensions:
            await self._call_extension_hook(ext, "register_skills")

        if os.getenv("AGENT_WEB_TOKEN"):
            mounted = False
            for ext in extensions:
                if ext.mount_web is None:
                    continue
                try:
                    mounted = bool(ext.mount_web())
                except Exception:
                    logger.exception("platform extension %s mount_web failed", ext.name)
                    mounted = False
                break
            self.web_mounted = mounted
        else:
            self.web_mounted = None
        setattr(self.driver, "_agent_web_mounted", self.web_mounted)

        from agentcore.personas import load_manager

        persona_factory = self.services.get("build_persona_manager")
        if callable(persona_factory):
            self.persona_manager = persona_factory()
        else:
            self.persona_manager = load_manager()
        self.growth = build_growth(self.memory, self.llm, self.notify_superusers)

        self.memory, self.archive = wire_archive(self.memory, config)
        agent_cfg = config.get("agent", {}) or {}
        kb_cfg = config.get("rag", {}) or {}
        self.kb = KnowledgeBase(self.memory, embedding, kb_cfg, llm=self.llm)
        self.engine = AgentEngine(
            self.llm,
            self.skill_registry,
            self.memory,
            agent_cfg,
            embedding=embedding,
            persona_manager=self.persona_manager,
            kb=self.kb,
            growth=self.growth,
        )
        admin = self.services.get("admin")
        if admin is not None and hasattr(admin, "set_growth"):
            admin.set_growth(self.growth)

        scheduler_factory = self.services.get("build_scheduler")
        if callable(scheduler_factory):
            scheduler = scheduler_factory()
        else:
            scheduler = AgentScheduler(timezone=str(tz.zoneinfo()))
        self.scheduler = scheduler
        if self.kb.enabled:
            scheduler.add_cron(
                "kb_digest",
                self.kb.digest_cron,
                self.kb.digest,
                name="每天从记忆蒸馏知识入库",
            )
        register_doc_maintenance(scheduler)

        for ext in extensions:
            await self._call_extension_hook(ext, "register_jobs")
        scheduler.start()

        self._publish_driver_state()
        from plugins.qq_agent_adapter.boot_marker import write_boot_marker

        write_boot_marker()
        from plugins.qq_agent_adapter.health import HealthMonitor

        health = HealthMonitor(
            driver=self.driver, memory=self.memory, scheduler=self.scheduler
        )
        await health.start()
        self.health = health
        setattr(self.driver, "_agent_health", health)

    def _build_shared_skill_registry(self, config: dict):
        from agentcore.skills.admin_skills import register_skill_admin_skills
        from agentcore.skills.builtin import register_builtin_skills
        from agentcore.skills.installer import SkillInstaller
        from agentcore.skills.local import load_local_skills
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        skills_cfg = config.get("skills", {}) or {}
        skill_default = skills_cfg.get("default_permission", "public")
        checker = PermissionChecker(
            superusers=set(load_superusers()),
            group_skills={},
            user_skills={},
            default_permission=skill_default,
            allowed_groups=set(env_allowed_groups()),
        )
        registry = SkillRegistry(permission_checker=checker)
        register_builtin_skills(registry)
        skills_dir = os.getenv("AGENT_SKILLS_DIR", "data/skills")
        installer = SkillInstaller(skills_dir=Path(skills_dir))
        self.services["installer"] = installer
        for manifest in installer.list_manifests():
            try:
                registry.install(manifest)
            except ValueError as e:
                logger.warning("跳过无法安装的 skill %s：%s", manifest.name, e)
        register_skill_admin_skills(registry, installer)
        load_local_skills(Path(skills_dir), registry)
        import importlib

        import agentcore.skills as _skills_pkg

        _skill_mod = importlib.import_module("agentcore.skills.registry")
        _skill_mod.registry = registry
        _skills_pkg.registry = registry
        return registry

    async def _start_mcp(self) -> None:
        mcp_route = self.services.get("mcp_route")
        if mcp_route is None:
            return
        try:
            from agentcore.mcp.config import load_config as _load_mcp_config

            cfg = _load_mcp_config()
            enabled = cfg.enabled()
            if not enabled:
                # 无启用 server 时不装配 manager：不加载 manager 依赖，也不注册聊天内
                # MCP 配置/状态技能；需要启用时改配置后重启进程。
                self.mcp_manager = None
                self.mcp_aclose = None
                return

            from agentcore.mcp.confirm import ConfirmationGate
            from agentcore.mcp.drafts import DraftStore
            from agentcore.mcp.manager import MCPManager

            gate = ConfirmationGate()
            drafts = DraftStore()
            llm = self.llm

            async def _sampling(messages, system_prompt, max_tokens):
                response = await _mcp_sampling_chat(llm, messages, max_tokens)
                choices = response.get("choices") or []
                content = (
                    str((choices[0].get("message") or {}).get("content") or "")
                    if choices
                    else ""
                )
                if not content:
                    raise RuntimeError("empty sampling response")
                model = str(llm.model_status().get("active") or "current")
                return content, model

            manager = MCPManager(
                cfg.servers,
                self.skill_registry,
                gate,
                drafts,
                sampling_handler=_sampling,
                elicitation_handler=mcp_route.handle_elicitation,
            )
            mcp_route.setup(manager, gate)
            await manager.start()

            async def _close_mcp():
                await mcp_route.shutdown()
                await manager.stop()

            self.mcp_manager = manager
            self.mcp_aclose = _close_mcp
            setattr(self.driver, "_agent_mcp_manager", manager)
            setattr(self.driver, "_agent_mcp_aclose", _close_mcp)
            _diag_record("mcp_started", servers=len(enabled))
        except Exception as exc:
            self.mcp_manager = None
            self.mcp_aclose = None
            logger.warning("MCP 客户端启动失败，功能降级：%s", type(exc).__name__)

    def _publish_driver_state(self) -> None:
        attrs = {
            "_agent_memory": self.memory,
            "_agent_archive": self.archive,
            "_agent_embedding": self.embedding,
            "_agent_persona_manager": self.persona_manager,
            "_agent_engine": self.engine,
            "_agent_kb": self.kb,
            "_agent_scheduler": self.scheduler,
            "_agent_sink": self.sink,
            "_agent_push": self.push,
            "_agent_nudge": self.nudge,
            "_agent_group_stats_store": self.stats_store,
            "_agent_group_stats": self.stats_collector,
            "_agent_group_archive_store": self.group_archive_store,
            "_agent_group_archive": self.group_archive_buffer,
        }
        for key, value in attrs.items():
            setattr(self.driver, key, value)

    # ---- 停机 ----
    async def shutdown(self) -> None:
        if self.shutdown_complete:
            return
        if self._shutdown_task is None:
            self._shutdown_task = asyncio.create_task(self._shutdown_once())
        # 调用方取消不能取消实际收尾；只有后台任务结束后才标记完成。
        await asyncio.shield(self._shutdown_task)

    async def _shutdown_once(self) -> None:
        try:
            await self._do_shutdown()
        finally:
            self.shutdown_complete = True

    async def _do_shutdown(self) -> None:
        async def _run_quiesce() -> None:
            callbacks: list[tuple[str, Callable[[], Awaitable[None]]]] = []
            if self.health is not None:
                callbacks.append(("health", self.health.stop))
            callbacks.extend(list(self._quiescers.items()))
            for name, cb in callbacks:
                try:
                    await cb()
                except Exception:
                    logger.warning("quiesce %s failed", name, exc_info=True)

        debouncers: list[Any] = []
        seen: set[int] = set()
        for name, getter in list(self._debouncers.items()):
            try:
                value = getter() if callable(getter) else getter
            except Exception:
                logger.exception("get debouncer %s failed", name)
                value = None
            if value is not None and id(value) not in seen:
                seen.add(id(value))
                debouncers.append(value)

        closers: list[Callable[[], Awaitable[None]]] = []

        emb = self.embedding
        if emb is not None and hasattr(emb, "aclose"):
            closers.append(emb.aclose)

        async def _close_shared_llm():
            from agentcore.skills.registry import close_shared_llm_client

            await close_shared_llm_client()

        async def _close_search():
            from agentcore.skills.search import aclose_search_client

            await aclose_search_client()

        async def _close_wiki():
            from agentcore.skills.wiki_lookup import aclose_wiki_client

            await aclose_wiki_client()

        async def _close_media():
            from plugins.qq_agent_adapter.media import aclose_shared_client

            await aclose_shared_client()

        closers.extend([_close_shared_llm, _close_search, _close_wiki, _close_media])
        closers.extend(list(self._extra_closers.values()))

        growth_closer = getattr(self.growth, "aclose", None)
        stats_flush = (
            self.stats_collector.flush if self.stats_collector is not None else None
        )
        archive_flush = (
            self.group_archive_buffer.flush
            if self.group_archive_buffer is not None
            else None
        )
        await _lifecycle_shutdown(
            quiesce=_run_quiesce,
            debouncer=debouncers[0] if debouncers else None,
            debouncers=debouncers[1:],
            memory=self.memory,
            scheduler=self.scheduler,
            stats_flush=stats_flush,
            archive_flush=archive_flush,
            growth_aclose=growth_closer,
            mcp_aclose=self.mcp_aclose,
            extra_closers=closers,
        )


async def _build_runtime(driver: Any) -> AgentRuntime:
    runtime = AgentRuntime(driver)
    try:
        await runtime.start()
    except BaseException:
        if getattr(driver, "_agent_runtime", None) is runtime:
            setattr(driver, "_agent_runtime", None)
        raise
    setattr(driver, "_agent_runtime", runtime)
    return runtime


async def ensure_runtime(driver: Any) -> AgentRuntime:
    """取得或构建 driver 对应的共享运行时（幂等、并发安全）。

    构建任务保存在 driver 上并用 ``shield`` 等待：调用方取消不会取消构建；
    失败任务保留，后续启动钩子观察到同一异常而不是反复执行有副作用的准备步骤。
    """
    existing = getattr(driver, "_agent_runtime", None)
    if existing is not None and getattr(existing, "started", False):
        return existing
    if getattr(driver, "_agent_runtime_lock", None) is None:
        setattr(driver, "_agent_runtime_lock", asyncio.Lock())
    task = getattr(driver, "_agent_runtime_boot_task", None)
    if task is None:
        task = asyncio.create_task(_build_runtime(driver))
        setattr(driver, "_agent_runtime_boot_task", task)
    return await asyncio.shield(task)


async def shutdown_runtime(
    driver: Any = None, *, runtime: AgentRuntime | None = None
) -> None:
    rt = runtime or (
        getattr(driver, "_agent_runtime", None) if driver is not None else None
    )
    if rt is not None:
        await rt.shutdown()


__all__ = [
    "AgentRuntime",
    "DENY_MESSAGE",
    "PlatformExtension",
    "build_growth",
    "embedding_hint_for",
    "ensure_runtime",
    "growth_active",
    "growth_enabled_env",
    "growth_interval_env",
    "growth_max_chars_env",
    "init_group_archive",
    "init_group_stats",
    "init_memory",
    "load_feishu_allowed_groups",
    "load_feishu_superusers",
    "probe_timeout_seconds",
    "register_doc_maintenance",
    "reminder_tick_seconds",
    "shutdown_runtime",
    "wire_archive",
    "wire_growth_notify",
]
