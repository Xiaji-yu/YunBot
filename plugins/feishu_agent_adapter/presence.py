"""飞书处理中表情：独立短超时、尽力清理，不参与出站记账或重发。

用法（仅在 ACL 通过、合并后的最终触发消息上确有引擎工作时）::

    presence = Presence(channel)
    presence.anchor(payload["message_id"])  # 防抖合并后的最终锚点，可选
    async with presence.mark(payload.get("message_id")):
        reply = await engine.run(...)

``mark`` 返回的句柄含 message_id/reaction_id；无句柄表示已降级。
开关关闭、消息/channel 缺失、添加失败、超时或回执缺 reaction_id 时均
不抛异常、不调用 remove；正常结束、异常、超时、取消时尽力 remove。
SDK 签名：``add_reaction(message_id, emoji_type)`` /
``remove_reaction(message_id, reaction_id)``，均返回 SendResult，表情回执
的 reaction_id 位于 ``result.raw["data"]["reaction_id"]``。
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

PRESENCE_TIMEOUT_SECONDS = 5.0
REACTION_EMOJI = "TERMINATING"
_FALSE_VALUES = {"", "0", "false", "off", "no"}

# 模块级去重：同一消息的重叠回合只由第一个添加；取消后的后台清理
# 完成前仍保留名额，避免清理未完成就重复添加同一表情。
_active_messages: set[str] = set()
_pending_cleanups: set[asyncio.Task[None]] = set()
_anchor: ContextVar[str | None] = ContextVar("feishu_presence_anchor", default=None)


@dataclass(frozen=True)
class ReactionHandle:
    """已确认添加的表情；reaction_id 用于结束时的精确移除。"""

    message_id: str
    reaction_id: str


def _enabled() -> bool:
    raw = os.getenv("FEISHU_PRESENCE")
    return raw is None or raw.strip().lower() not in _FALSE_VALUES


def _receipt_succeeded(result: Any) -> bool:
    if isinstance(result, Mapping):
        code = result.get("code", 0)
        if code not in (0, "0", None):
            return False
    elif getattr(result, "success", None) is False:
        return False
    # SendResult.success 可能为 True，但原始回执仍带非零业务码：以原始码为准。
    for attr in ("raw", "data"):
        raw = getattr(result, attr, None)
        if isinstance(raw, Mapping) and raw.get("code", 0) not in (0, "0", None):
            return False
    return True


def _reaction_id(result: Any) -> str | None:
    if not _receipt_succeeded(result):
        return None
    candidates = [getattr(result, "reaction_id", None)]
    for attr in ("data", "raw"):
        data = getattr(result, attr, None)
        if isinstance(data, Mapping):
            candidates.append(data.get("reaction_id"))
            nested = data.get("data")
            if isinstance(nested, Mapping):
                candidates.append(nested.get("reaction_id"))
    if isinstance(result, Mapping):
        candidates.append(result.get("reaction_id"))
        data = result.get("data")
        if isinstance(data, Mapping):
            candidates.append(data.get("reaction_id"))
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


class Presence:
    """单 channel 的处理中表情管理器；timeout 同时约束添加与移除请求。"""

    def __init__(
        self,
        channel: Any = None,
        *,
        channel_getter: Callable[[], Any] | None = None,
        enabled: bool | None = None,
        timeout: float = PRESENCE_TIMEOUT_SECONDS,
    ):
        self.channel = channel
        self._channel_getter = channel_getter
        self._enabled_override = enabled
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("presence timeout must be a positive finite number")
        self.timeout = float(timeout)
        self.emoji_type = REACTION_EMOJI

    def anchor(self, message_id: str | None) -> None:
        """设置当前任务的最终触发消息；下一次 mark() 消费并清除该锚点。"""
        _anchor.set(message_id.strip() if isinstance(message_id, str) else None)

    @asynccontextmanager
    async def mark(
        self, message_id: str | None = None
    ) -> AsyncIterator[ReactionHandle | None]:
        """添加处理中表情并在退出时尽力移除；任何失败都只降级不抛出。

        message_id 为空时使用 anchor() 设置的当前任务锚点。重叠回合的
        重复消息返回 None，不重复添加。正常/异常退出的移除短超时不重试、
        不写 outbox；取消时移除转入有界后台清理，不延长用户回复总时限，
        由 ``drain`` 或 handler.close 等待。
        """
        anchor = _anchor.get()
        _anchor.set(None)
        if not self._is_enabled():
            yield None
            return
        channel = self.channel
        if channel is None and self._channel_getter is not None:
            try:
                channel = self._channel_getter()
            except Exception:
                channel = None
        if channel is None:
            yield None
            return
        target = message_id.strip() if isinstance(message_id, str) else ""
        target = target or anchor or ""
        if not target or target in _active_messages:
            yield None
            return

        _active_messages.add(target)
        handle: ReactionHandle | None = None
        deferred = False
        try:
            result = await self._call(
                getattr(channel, "add_reaction", None), target, self.emoji_type
            )
            reaction_id = _reaction_id(result)
            if reaction_id:
                handle = ReactionHandle(target, reaction_id)
            else:
                logger.debug("飞书处理中表情无可用回执，本轮降级 message=%s", target)
            yield handle
        except asyncio.CancelledError:
            # 总超时/停机取消：不能在当前任务里再等 SDK 清理请求。
            deferred = handle is not None
            if handle is not None:
                self._schedule_cleanup(channel, target, handle)
            raise
        finally:
            if handle is not None and not deferred:
                try:
                    await self._call(
                        getattr(channel, "remove_reaction", None),
                        target,
                        handle.reaction_id,
                    )
                except asyncio.CancelledError:
                    self._schedule_cleanup(channel, target, handle)
                    raise
            if not deferred:
                _active_messages.discard(target)

    def _schedule_cleanup(
        self, channel: Any, target: str, handle: ReactionHandle
    ) -> None:
        task = asyncio.create_task(
            self._call(
                getattr(channel, "remove_reaction", None),
                target,
                handle.reaction_id,
            )
        )
        _pending_cleanups.add(task)

        def done(completed: asyncio.Task[None]) -> None:
            _pending_cleanups.discard(completed)
            _active_messages.discard(target)

        task.add_done_callback(done)

    async def drain(self, timeout: float | None = PRESENCE_TIMEOUT_SECONDS) -> bool:
        """等待取消后转入后台的移除请求；超时只告警，不阻塞后续关闭。"""
        tasks = list(_pending_cleanups)
        if not tasks:
            return True
        pending = asyncio.gather(*tasks, return_exceptions=True)
        try:
            if timeout is None:
                await pending
            else:
                await asyncio.wait_for(pending, timeout=max(0.0, timeout))
            return True
        except TimeoutError:
            logger.warning("飞书处理中表情后台清理等待超时 tasks=%d", len(tasks))
            return False

    def _is_enabled(self) -> bool:
        return (
            self._enabled_override if self._enabled_override is not None else _enabled()
        )

    async def _call(self, method: Any, *args: str) -> Any:
        """独立短超时调用；请求异常/超时仅记日志，取消继续向外传播。"""
        if method is None:
            logger.warning("飞书处理中表情接口不可用，本轮降级")
            return None
        try:
            result = await asyncio.wait_for(method(*args), timeout=self.timeout)
            if result is not None and not _receipt_succeeded(result):
                logger.warning("飞书处理中表情请求被拒绝 method=%s", method.__name__)
            return result
        except TimeoutError:
            logger.warning("飞书处理中表情请求超时 method=%s", method.__name__)
        except Exception as exc:
            logger.warning(
                "飞书处理中表情请求失败 method=%s error=%s",
                method.__name__,
                type(exc).__name__,
            )
        return None
