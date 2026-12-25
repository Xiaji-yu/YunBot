"""飞书出站队列：按会话保序、跨会话并行；只保序，绝不重发。

出站失败或结果不确定由 :mod:`outbound` 记账后结束；本队列不重排、不重试。
容量统计包含正在发送与排队中的任务，超限直接拒绝，避免新事件继续消耗引擎。
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


def _max_pending() -> int:
    raw = (os.getenv("FEISHU_OUTBOX_QUEUE_MAX_PENDING") or "").strip()
    if not raw:
        return 64
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("FEISHU_OUTBOX_QUEUE_MAX_PENDING=%r 不是整数，回退 64", raw)
        return 64


class OutboundQueueFull(RuntimeError):
    """会话出站已关闭或达到容量上限；调用方不得继续调用引擎。"""


class OutboundQueue:
    def __init__(self, max_pending: int | None = None):
        self.max_pending = (
            max(1, int(max_pending)) if max_pending is not None else _max_pending()
        )
        self._tails: dict[str, asyncio.Task[Any]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._counts: dict[str, int] = {}
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def pending(self, key: str) -> int:
        """该会话正在发送或排队的任务数。"""
        return self._counts.get(key, 0)

    def has_capacity(self, key: str) -> bool:
        return not self._closed and self.pending(key) < self.max_pending

    async def submit(
        self,
        key: str,
        factory: Callable[[], Awaitable[T]],
    ) -> T:
        """登记一次发送并等待结果。工厂在轮到该任务时才调用，拒绝时不创建协程。"""
        if self._closed:
            raise OutboundQueueFull("飞书出站队列已关闭")
        if self.pending(key) >= self.max_pending:
            raise OutboundQueueFull(f"飞书会话出站队列已满（{self.max_pending}）")
        self._counts[key] = self.pending(key) + 1
        previous = self._tails.get(key)
        task = asyncio.create_task(self._run(key, previous, factory))
        self._tails[key] = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await task

    def _release(self, key: str) -> None:
        remaining = self._counts.get(key, 1) - 1
        if remaining > 0:
            self._counts[key] = remaining
        else:
            self._counts.pop(key, None)

    async def _run(
        self,
        key: str,
        previous: asyncio.Task[Any] | None,
        factory: Callable[[], Awaitable[T]],
    ) -> T:
        try:
            if previous is not None:
                # 取消排队调用方只能取消自己，不能连带取消前驱正在发送的回复。
                try:
                    await asyncio.shield(previous)
                except asyncio.CancelledError:
                    # 前驱被取消不代表后序也要取消；当前任务自己被取消时仍传播。
                    if asyncio.current_task().cancelling():
                        raise
                except Exception:
                    # 前驱的异常已返回给它的调用方，不能阻断同会话后续发送。
                    logger.debug("飞书出站前驱发送结束（异常）", exc_info=True)
            # 被关闭并超时取消时，尚未开始的任务不能继续发送。
            if self._closed:
                raise asyncio.CancelledError
            return await factory()
        finally:
            if self._tails.get(key) is asyncio.current_task():
                self._tails.pop(key, None)
            self._release(key)

    async def close(self, timeout: float | None = 30.0) -> bool:
        """停止接新任务并等待 drain；超时取消未完成任务且不重发。"""
        self._closed = True
        tasks = list(self._tasks)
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
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            logger.warning(
                "飞书出站队列停机 drain 超时，取消 %d 个任务且不重发", len(tasks)
            )
            return False
