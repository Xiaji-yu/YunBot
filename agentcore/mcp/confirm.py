"""MCP 自然语言确认门：按 user+chat 绑定，单次消费。"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from agentcore.diagnostics import record

logger = logging.getLogger(__name__)

Executor = Callable[[], Awaitable[str]]


@dataclass(frozen=True)
class PendingAction:
    user_id: str
    chat_key: str
    summary: str
    executor: Executor
    created: float
    deadline: float
    meta: dict[str, Any]


class PendingExistsError(ValueError):
    pass


class ConfirmationGate:
    def __init__(self, *, ttl: float = 180.0, max_pending: int = 128) -> None:
        self.ttl = ttl
        self.max_pending = max_pending
        self._pending: dict[tuple[str, str], PendingAction] = {}
        self._lock = asyncio.Lock()
        self._execute_locks: dict[tuple[str, str], asyncio.Lock] = {}

    def _prune(self, now: float) -> None:
        for key in [k for k, v in self._pending.items() if v.deadline <= now]:
            self._pending.pop(key, None)

    async def offer(
        self,
        *,
        user_id: str,
        chat_key: str,
        summary: str,
        executor: Executor,
        meta: dict[str, Any] | None = None,
    ) -> PendingAction:
        now = time.monotonic()
        async with self._lock:
            self._prune(now)
            key = (user_id, chat_key)
            if key in self._pending:
                raise PendingExistsError("已有一个待确认操作，请先确认或取消")
            if len(self._pending) >= self.max_pending:
                self._prune(now)
                if len(self._pending) >= self.max_pending:
                    raise PendingExistsError("待确认操作过多，请稍后再试")
            action = PendingAction(
                user_id=user_id,
                chat_key=chat_key,
                summary=summary,
                executor=executor,
                created=now,
                deadline=now + self.ttl,
                meta=dict(meta or {}),
            )
            self._pending[key] = action
            return action

    async def confirm(self, *, user_id: str, chat_key: str) -> str:
        key = (user_id, chat_key)
        execute_lock = self._execute_locks.setdefault(key, asyncio.Lock())
        async with execute_lock:
            now = time.monotonic()
            async with self._lock:
                self._prune(now)
                action = self._pending.pop(key, None)
            if action is None:
                return "没有待确认的 MCP 操作，或已过期。"
            record(
                "mcp_action_confirmed",
                server=action.meta.get("server", ""),
                tool=action.meta.get("tool", ""),
            )
            try:
                return await action.executor()
            except Exception as exc:
                logger.exception("MCP confirmed action failed")
                record(
                    "mcp_action_failed",
                    server=action.meta.get("server", ""),
                    tool=action.meta.get("tool", ""),
                    error=type(exc).__name__,
                )
                return f"MCP 操作失败（{type(exc).__name__}），请人工核查是否已执行。"

    async def cancel(self, *, user_id: str, chat_key: str) -> bool:
        async with self._lock:
            return self._pending.pop((user_id, chat_key), None) is not None

    async def get(self, *, user_id: str, chat_key: str) -> PendingAction | None:
        now = time.monotonic()
        async with self._lock:
            self._prune(now)
            return self._pending.get((user_id, chat_key))

    def has_pending(self, *, user_id: str, chat_key: str) -> bool:
        """同步快速判定，供 NoneBot rule 在事件循环内避免拦截普通消息。"""
        self._prune(time.monotonic())
        return (user_id, chat_key) in self._pending

    async def clear(self) -> None:
        async with self._lock:
            self._pending.clear()
