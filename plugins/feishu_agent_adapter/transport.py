"""飞书长连接传输：独立 lark 线程/事件循环 + 主 loop 回调桥。

设计要点（见 docs/feishu.md 与 lark-oapi 1.10.0 源码）：
- ``lark_oapi.ws.client`` 在 import 时捕获模块级 ``loop``，``WSClient.start()``
  在该 loop 上阻塞运行；这里在独立线程创建 event loop 并显式绑定
  ``ws.client.loop``，避免与 NoneBot 主 loop 冲突。
- 入站回调只把事件通过 ``asyncio.run_coroutine_threadsafe`` 投递到主 loop，
  不在 lark 线程/回调线程跑引擎或写库。
- 停止时调用 ``channel.stop()``、停止独立 loop 并回收线程；``quiesce`` 仅
  停止接收新事件与解绑 message 回调，保留 channel 供出站发送。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
from collections.abc import Callable
from typing import Any

from .config import FeishuConfig
from .seen import SeenBackend, SeenStore, event_key

logger = logging.getLogger(__name__)

# 测试可注入/替换；生产通过惰性导入读取 lark_oapi.channel.FeishuChannel。
FeishuChannel: Any = None

_STARTUP_TIMEOUT_SECONDS = 5.0
_READY_TIMEOUT_SECONDS = 5.0
_READY_POLL_SECONDS = 0.01
_SETTLE_SECONDS = 0.03
_STOP_JOIN_TIMEOUT_SECONDS = 5.0
_MISSING = object()
_LARK_SECRET_QUERY_RE = re.compile(
    r"([?&](?:access_key|ticket|token|app_secret)=)[^&\s]+", re.IGNORECASE
)


class _LarkSecretRedactionFilter(logging.Filter):
    _yunbot_secret_filter = True

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _LARK_SECRET_QUERY_RE.sub(r"\1[REDACTED]", message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def _configure_lark_logging() -> None:
    """SDK 会把 WS URL（含临时 access_key/ticket）打到日志，统一脱敏。"""
    logger = logging.getLogger("Lark")
    if any(getattr(f, "_yunbot_secret_filter", False) for f in logger.filters):
        return
    logger.addFilter(_LarkSecretRedactionFilter())


def build_lark_options() -> dict[str, Any]:
    """构造飞书 SDK channel 的精确策略/安全/入站/出站配置。"""
    from lark_oapi.channel import (
        ChatQueueConfig,
        DedupConfig,
        InboundConfig,
        MarkdownConverter,
        MediaCapabilities,
        MessageContent,  # noqa: F401  (确认导入路径)
        OutboundConfig,
        PolicyConfig,
        RetryConfig,
        SafetyConfig,
        TextBatchConfig,
        TransportConfig,
    )
    from lark_oapi.channel.safety.types import MediaBatchConfig
    from lark_oapi.core.enum import LogLevel

    return {
        "log_level": LogLevel.ERROR,
        "transport": TransportConfig(kind="ws", auto_reconnect=True),
        "policy": PolicyConfig(
            dm_policy="open",
            group_policy="open",
            require_mention=False,
            respond_to_mention_all=False,
        ),
        "safety": SafetyConfig(
            dedup=DedupConfig(enabled=True),
            text_batch=TextBatchConfig(
                delay_ms=0,
                long_delay_ms=0,
                max_messages=1,
                max_chars=1,
            ),
            media_batch=MediaBatchConfig(enabled=False),
            chat_queue=ChatQueueConfig(enabled=True),
        ),
        "inbound": InboundConfig(
            expand_merge_forward=False,
            fetch_interactive_card=False,
            reaction_notifications="off",
            media_capabilities=MediaCapabilities(
                image=True,
                audio=False,
                video=False,
                file=False,
                sticker=False,
            ),
            drop_self_sent=True,
        ),
        "outbound": OutboundConfig(
            retry=RetryConfig(max_attempts=1),
            markdown_converter=MarkdownConverter(enabled=False),
        ),
    }


def _load_channel_class():
    global FeishuChannel
    if FeishuChannel is None:
        from lark_oapi.channel import FeishuChannel as _FeishuChannel

        FeishuChannel = _FeishuChannel
    _configure_lark_logging()
    return FeishuChannel


def create_channel(config: FeishuConfig):
    """创建真实 FeishuChannel；仅在真正启动时调用（惰性导入 lark）。"""
    cls = _load_channel_class()
    options = build_lark_options()
    return cls(
        app_id=config.app_id,
        app_secret=config.app_secret,
        **options,
    )


class FeishuTransport:
    def __init__(
        self,
        config: FeishuConfig,
        on_message: Callable[[Any], Any],
        *,
        main_loop: asyncio.AbstractEventLoop | None = None,
        channel_factory: Callable[[FeishuConfig], Any] | None = None,
        seen_store: SeenBackend | None = None,
        seen_factory: Callable[[FeishuConfig], SeenBackend] | None = None,
    ):
        self.config = config
        self._on_message = on_message
        self._main_loop = main_loop
        self._channel_factory = channel_factory or create_channel
        self._seen_store = seen_store
        self._seen_factory = seen_factory
        self._owns_seen_store = seen_store is None
        self._seen_unavailable = False
        self._channel: Any = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._constructed = threading.Event()
        self._exited = threading.Event()
        self._accepting = False
        self._stopping = False
        self._started_ok = False
        self._error: BaseException | None = None
        self._bridge_futures: set[Any] = set()
        self._bridge_lock = threading.Lock()
        self._unsubscribers: list[Callable[[], Any]] = []

    @property
    def channel(self) -> Any:
        return self._channel

    @property
    def thread(self) -> threading.Thread | None:
        return self._thread

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        return self._loop

    @property
    def available(self) -> bool:
        return bool(
            self._started_ok
            and self._accepting
            and self._error is None
            and not self._stopping
        )

    @property
    def error(self) -> BaseException | None:
        return self._error

    @property
    def seen_store(self) -> SeenBackend | None:
        return self._seen_store

    @property
    def bot_open_id(self) -> str | None:
        channel = self._channel
        if channel is None:
            return None
        try:
            identity = getattr(channel, "bot_identity", None)
            open_id = (
                getattr(identity, "open_id", None) if identity is not None else None
            )
            if open_id:
                return str(open_id)
            raw = getattr(channel, "_bot_open_id", None)
            if raw:
                return str(raw)
        except Exception:
            return None
        return None

    # ------------------------------------------------------------------
    # 启停
    # ------------------------------------------------------------------
    async def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive() and self.available:
            return True
        if self._thread is not None and self._thread.is_alive():
            # 上一次启动未完成/已 quiesce：先清理再重启
            await self.stop()
        self._main_loop = self._main_loop or asyncio.get_running_loop()
        self._constructed = threading.Event()
        self._exited = threading.Event()
        self._accepting = True
        self._stopping = False
        self._error = None
        self._started_ok = False
        self._channel = None
        self._unsubscribers.clear()
        thread = threading.Thread(
            target=self._thread_main, name="feishu-lark", daemon=True
        )
        self._thread = thread
        thread.start()
        try:
            await asyncio.to_thread(self._constructed.wait, _STARTUP_TIMEOUT_SECONDS)
        except Exception:
            pass
        if not self._constructed.is_set():
            self._error = self._error or TimeoutError(
                "feishu channel construct timeout"
            )
            await self.stop()
            return False
        if not await self._wait_until_ready():
            await self.stop()
            return False
        self._started_ok = True
        # 打开失败不阻断 QQ/飞书启动，但后续事件全部 fail-closed。
        if self._owns_seen_store:
            self._seen_unavailable = False
        self._get_seen_store()
        return True

    async def _wait_until_ready(self) -> bool:
        """等待真实 WS 建连；无 readiness API 的 fake 仅做短 settle。"""
        channel = self._channel
        state = _channel_readiness(channel)
        if state is None:
            await asyncio.sleep(_SETTLE_SECONDS)
            return self._error is None and not self._exited.is_set()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _READY_TIMEOUT_SECONDS
        while True:
            if self._error is not None or self._exited.is_set():
                return False
            if _channel_readiness(channel) is True:
                return True
            if loop.time() >= deadline:
                self._error = TimeoutError("feishu channel ready timeout")
                return False
            await asyncio.sleep(_READY_POLL_SECONDS)

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        ws_module = None
        previous_loop: Any = _MISSING
        try:
            try:
                from lark_oapi.ws import client as ws_module

                previous_loop = getattr(ws_module, "loop", _MISSING)
                # lark 模块级 loop 必须在 start() 前指向本线程 loop，否则
                # WSClient.start() 会跑到主 loop / 已运行 loop 上。
                ws_module.loop = loop
            except Exception:
                ws_module = None
            channel = self._channel_factory(self.config)
            self._channel = channel
            self._subscribe_events(channel)
            self._constructed.set()
            channel.start()
        except BaseException as exc:  # noqa: BLE001 - 线程边界必须兜底
            if not self._stopping:
                self._error = exc
                logger.error("飞书长连接启动/运行失败（%s）", type(exc).__name__)
        finally:
            self._constructed.set()
            if ws_module is not None and previous_loop is not _MISSING:
                try:
                    if getattr(ws_module, "loop", None) is loop:
                        ws_module.loop = previous_loop
                except Exception:
                    pass
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            finally:
                try:
                    loop.close()
                except Exception:
                    pass
                asyncio.set_event_loop(None)
                self._exited.set()

    def _subscribe_events(self, channel: Any) -> None:
        def _on(name: str, callback: Callable[..., Any]) -> None:
            try:
                unsubscribe = channel.on(name, callback)
            except Exception:
                logger.warning("飞书 channel 事件订阅失败：%s", name)
                return
            if callable(unsubscribe):
                self._unsubscribers.append(unsubscribe)

        _on("message", self._on_channel_message)
        _on("reconnecting", self._on_reconnecting)
        _on("reconnected", self._on_reconnected)
        _on("error", self._on_channel_error)

    def _on_reconnecting(self) -> None:
        logger.warning("飞书长连接重连中")

    def _on_reconnected(self) -> None:
        logger.info("飞书长连接已恢复")

    def _on_channel_error(self, exc: Any = None) -> None:
        logger.warning(
            "飞书通道错误事件（%s）", type(exc).__name__ if exc else "unknown"
        )

    # ------------------------------------------------------------------
    # 入站回调桥（同步函数，供 SDK 任意线程调用）
    # ------------------------------------------------------------------
    def _on_channel_message(self, inbound: Any) -> None:
        if not self._accepting or self._stopping:
            return
        loop = self._main_loop
        if loop is None or loop.is_closed():
            logger.warning("飞书入站回调丢弃：主事件循环不可用")
            return
        try:
            if not loop.is_running():
                logger.warning("飞书入站回调丢弃：主事件循环未运行")
                return
        except Exception:
            pass
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._dispatch_to_main(inbound), loop
            )
        except Exception as exc:
            logger.warning("飞书入站回调桥接失败（%s）", type(exc).__name__)
            return
        with self._bridge_lock:
            self._bridge_futures.add(future)

        def _done(fut) -> None:
            with self._bridge_lock:
                self._bridge_futures.discard(fut)
            try:
                fut.result()
            except Exception as exc:
                logger.warning("飞书入站处理异常（%s）", type(exc).__name__)

        future.add_done_callback(_done)

    def _get_seen_store(self) -> SeenBackend | None:
        if self._seen_unavailable:
            return None
        if self._seen_store is None:
            factory = self._seen_factory or (lambda config: SeenStore(config.app_id))
            try:
                self._seen_store = factory(self.config)
            except Exception as exc:
                self._seen_unavailable = True
                logger.warning(
                    "飞书事件去重不可用，入站事件丢弃（%s）", type(exc).__name__
                )
                return None
        return self._seen_store

    async def _dispatch_to_main(self, inbound: Any) -> None:
        if not self._accepting or self._stopping:
            return
        store = self._get_seen_store()
        if store is None:
            return
        try:
            key = event_key(inbound, self.config.app_id)
        except Exception as exc:
            logger.warning("飞书入站事件缺少标识，丢弃（%s）", type(exc).__name__)
            return
        try:
            claimed = await asyncio.to_thread(store.claim, *key)
        except Exception as exc:
            logger.warning(
                "飞书事件去重写入失败，入站事件丢弃（%s）", type(exc).__name__
            )
            return
        if not claimed:
            return
        try:
            result = self._on_message(inbound)
            if inspect.isawaitable(result):
                await result
        except BaseException as exc:
            # 只释放尚未正常返回的事件；引擎异常仍由 handler 正常返回收敛为
            # done，不能在这里重跑，否则 LLM/工具副作用会重复。
            if isinstance(exc, asyncio.CancelledError):
                # 取消可能发生在副作用之后：保留 inflight 阻断重投，绝不 release。
                raise
            try:
                await asyncio.to_thread(store.release, *key)
            except Exception as release_exc:
                logger.warning("飞书事件去重释放失败（%s）", type(release_exc).__name__)
            if not isinstance(exc, Exception):
                raise
            logger.warning("飞书入站处理异常（%s）", type(exc).__name__)
            return
        try:
            await asyncio.to_thread(store.done, *key)
        except Exception as exc:
            logger.warning("飞书事件去重完成记录失败（%s）", type(exc).__name__)

    def send_text_blocking_placeholder(self) -> None:  # pragma: no cover
        return None

    # ------------------------------------------------------------------
    # quiesce / 关闭
    # ------------------------------------------------------------------
    def quiesce(self) -> None:
        """停止接收新入站事件（解绑回调并丢弃在途桥接），保留 channel 可发送。"""
        self._accepting = False
        for unsubscribe in list(self._unsubscribers):
            try:
                unsubscribe()
            except Exception:
                pass
        self._unsubscribers.clear()

    async def stop(self, *, join_timeout: float = _STOP_JOIN_TIMEOUT_SECONDS) -> None:
        self.quiesce()
        self._stopping = True
        channel = self._channel
        if channel is not None:
            await _call_channel_stop(channel, join_timeout)
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                if loop.is_running():
                    loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            try:
                await asyncio.to_thread(thread.join, join_timeout)
            except Exception:
                pass
        if self._owns_seen_store and self._seen_store is not None:
            close = getattr(self._seen_store, "close", None)
            if callable(close):
                close()
            self._seen_store = None
        self._started_ok = False
        self._channel = None
        self._loop = None
        self._thread = None


def _channel_readiness(channel: Any) -> bool | None:
    """返回 True/False；None 表示 fake/旧 SDK 没有可观察的就绪信号。"""
    ws_client = getattr(channel, "_ws_client", None)
    if ws_client is not None:
        # SDK 自身在 start() 阻塞期间用 _conn 判断 WS 是否已建立；此时
        # channel.is_ready 可能要等 start() 返回后才翻转，不能单独依赖它。
        return getattr(ws_client, "_conn", None) is not None
    ready = getattr(channel, "is_ready", None)
    if ready is None:
        return None
    try:
        return bool(ready() if callable(ready) else ready)
    except Exception:
        return False


async def _call_channel_stop(channel: Any, join_timeout: float) -> None:
    stop = getattr(channel, "stop", None)
    if not callable(stop):
        return
    try:
        if inspect.iscoroutinefunction(stop):
            try:
                await stop(join_timeout=join_timeout)
            except TypeError:
                await stop()
        else:

            def _invoke():
                try:
                    return stop(join_timeout=join_timeout)
                except TypeError:
                    return stop()

            result = await asyncio.to_thread(_invoke)
            if inspect.isawaitable(result):
                await result
    except Exception as exc:
        logger.warning("关闭飞书 channel 失败（%s）", type(exc).__name__)
