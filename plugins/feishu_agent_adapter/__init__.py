"""飞书消息平台适配层（与 QQ 适配层共享进程内运行时，独立身份空间）。"""

from __future__ import annotations

import logging
from typing import Any

from . import acl as feishu_acl  # noqa: F401 - compatibility export
from .config import load_config, log_disabled_once
from .handler import FeishuMessageHandler
from .inbound import analyze_inbound  # noqa: F401 - stable module export
from .outbound_queue import OutboundQueueFull
from .transport import FeishuTransport

logger = logging.getLogger(__name__)

_controller: FeishuPlatform | None = None


class FeishuPlatform:
    """单个共享运行时上的飞书平台控制器（传输、通知、quiesce/关闭）。"""

    def __init__(self, runtime: Any, config: Any):
        self.runtime = runtime
        self.config = config
        self.transport: FeishuTransport | None = None
        self.handler: FeishuMessageHandler | None = None
        self.available = False
        self._started = False

    async def start(self) -> bool:
        if not self.config.enabled:
            log_disabled_once()
            return False
        if self._started:
            return self.available
        try:
            handler = FeishuMessageHandler(
                self.runtime,
                channel_getter=lambda: (
                    self.transport.channel if self.transport is not None else None
                ),
                bot_open_id_getter=self._bot_open_id,
            )
            transport = FeishuTransport(
                self.config,
                handler.handle_message,
                main_loop=_running_loop(),
            )
            # 兼容在插件模块或 transport 子模块上替换 FeishuTransport 的测试。
            from . import transport as _transport_mod

            if _transport_mod.FeishuTransport is not FeishuTransport:
                transport = _transport_mod.FeishuTransport(
                    self.config,
                    handler.handle_message,
                    main_loop=_running_loop(),
                )
            self.handler = handler
            self.transport = transport
            ok = await transport.start()
        except Exception as exc:
            await self._cleanup_failed_start()
            logger.error("飞书适配层启动失败，已标记不可用（%s）", type(exc).__name__)
            return False
        self.available = bool(ok) and transport.available
        if not self.available:
            await self._cleanup_failed_start()
            logger.error("飞书适配层启动失败，已标记不可用（不影响 QQ）")
            return False
        self._started = True
        logger.info("飞书适配层已启动（长连接后台线程）")
        return True

    async def _cleanup_failed_start(self) -> None:
        self.available = False
        self._started = False
        transport, self.transport = self.transport, None
        self.handler = None
        if transport is None:
            return
        try:
            await transport.stop()
        except Exception:
            logger.warning("飞书启动失败后的传输清理失败", exc_info=True)

    def _bot_open_id(self) -> str | None:
        if self.transport is None:
            return None
        return self.transport.bot_open_id

    def get_debouncer(self):
        return self.handler.get_debouncer() if self.handler is not None else None

    async def notify_superusers(self, text: str) -> None:
        """只通知飞书超管（FEISHU_SUPERUSERS 规范化身份），不碰 QQ 超管。"""
        if self.transport is None or not self.available:
            return
        from agentcore.platform_ids import load_feishu_superusers, normalize_feishu_user

        for uid in list(load_feishu_superusers()):
            canonical = normalize_feishu_user(str(uid))
            if not canonical:
                continue
            try:
                from . import outbound

                queue = (
                    self.handler.outbound_queue if self.handler is not None else None
                )
                if queue is None:
                    return
                await queue.submit(
                    f"feishu:p:{canonical}",
                    lambda user_id=canonical: outbound.send_text(
                        self.transport.channel,
                        user_id=user_id,
                        group_id=None,
                        text=text,
                    ),
                )
            except OutboundQueueFull:
                from agentcore import outbox

                outbox.record(
                    canonical,
                    "failed",
                    ref="feishu:superusers",
                    detail="outbox_queue_full",
                )
                logger.warning("飞书超管通知出站队列已满/关闭，未发送")
            except Exception as exc:
                logger.warning("飞书超管通知发送失败（%s）", type(exc).__name__)

    async def quiesce(self) -> None:
        """停机 quiesce：停止接收新事件，保留出站发送通道。"""
        if self.transport is not None:
            self.transport.quiesce()

    async def close(self, timeout: float | None = 30.0) -> None:
        try:
            if self.handler is not None:
                await self.handler.close(timeout=timeout)
        finally:
            # handler drain 超时/取消也必须释放 channel、lark 线程与去重库。
            try:
                if self.transport is not None:
                    await self.transport.stop()
            finally:
                self.available = False


def _running_loop():
    import asyncio

    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _feishu_prepare(runtime: Any) -> None:
    global _controller
    config = load_config()
    if not config.enabled:
        log_disabled_once()
    controller = FeishuPlatform(runtime, config)
    _controller = controller
    runtime.services["feishu_controller"] = controller

    async def _notify(text: str) -> None:
        await controller.notify_superusers(text)

    async def _quiesce() -> None:
        await controller.quiesce()

    async def _close() -> None:
        await controller.close()

    runtime.register_notifier("feishu", _notify)
    runtime.register_debouncer("feishu", controller.get_debouncer)
    runtime.register_quiesce("feishu", _quiesce)
    runtime.register_extra_closer("feishu", _close)


def _register_feishu_skills(runtime: Any) -> None:
    registry = getattr(runtime, "skill_registry", None)
    if registry is None:
        return
    from .group_stats import register_review_skill
    from .image_render import register_feishu_image_skills

    controller = _controller

    def _channel():
        return (
            controller.transport.channel
            if controller is not None and controller.transport is not None
            else None
        )

    def _outbound_queue():
        if controller is not None and controller.handler is not None:
            return controller.handler.outbound_queue
        return None

    register_review_skill(
        registry,
        getattr(runtime, "stats_store", None),
        getattr(runtime, "llm", None),
        _channel,
        _outbound_queue,
    )
    register_feishu_image_skills(registry, _channel, _outbound_queue)


def _register_feishu_extension() -> None:
    from plugins.agent_runtime.extensions import PlatformExtension, register_extension

    register_extension(
        PlatformExtension(
            name="feishu",
            order=20,
            prepare=_feishu_prepare,
            register_skills=_register_feishu_skills,
        )
    )


_register_feishu_extension()


try:
    from nonebot import get_driver as _get_driver

    _driver = _get_driver()
except Exception:
    _driver = None

if _driver is not None:

    @_driver.on_startup
    async def _feishu_startup():
        config = load_config()
        if not config.enabled:
            log_disabled_once()
            return
        try:
            from plugins.agent_runtime.runtime import ensure_runtime

            runtime = await ensure_runtime(_driver)
            controller = runtime.services.get("feishu_controller")
            if controller is None:
                controller = FeishuPlatform(runtime, config)
                runtime.services["feishu_controller"] = controller
                global _controller
                _controller = controller
            await controller.start()
        except Exception as exc:
            logger.error("飞书适配层启动失败，已标记不可用（%s）", type(exc).__name__)

    @_driver.on_shutdown
    async def _feishu_shutdown():
        runtime = getattr(_driver, "_agent_runtime", None)
        if runtime is not None:
            from plugins.agent_runtime.runtime import shutdown_runtime

            await shutdown_runtime(_driver)
            return
        if _controller is not None:
            await _controller.close()
