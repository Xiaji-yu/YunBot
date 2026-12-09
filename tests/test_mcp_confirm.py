from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agentcore.mcp.confirm import ConfirmationGate, PendingExistsError


@pytest.mark.asyncio
async def test_confirm_is_bound_to_user_and_chat_and_single_use():
    gate = ConfirmationGate(ttl=10)
    calls = []

    async def execute():
        calls.append(1)
        return "done"

    await gate.offer(
        user_id="u1",
        chat_key="g:1:u1",
        summary="delete",
        executor=execute,
        meta={"server": "blog", "tool": "delete_post"},
    )
    assert (
        await gate.confirm(user_id="u2", chat_key="g:1:u1")
        == "没有待确认的 MCP 操作，或已过期。"
    )
    assert (
        await gate.confirm(user_id="u1", chat_key="g:2:u1")
        == "没有待确认的 MCP 操作，或已过期。"
    )
    assert calls == []
    assert await gate.confirm(user_id="u1", chat_key="g:1:u1") == "done"
    assert calls == [1]
    assert (
        await gate.confirm(user_id="u1", chat_key="g:1:u1")
        == "没有待确认的 MCP 操作，或已过期。"
    )


@pytest.mark.asyncio
async def test_pending_not_overwritten_and_cancel():
    gate = ConfirmationGate(ttl=10)

    async def execute():
        return "done"

    await gate.offer(user_id="u1", chat_key="p:u1", summary="one", executor=execute)
    with pytest.raises(PendingExistsError):
        await gate.offer(user_id="u1", chat_key="p:u1", summary="two", executor=execute)
    assert await gate.cancel(user_id="u1", chat_key="p:u1") is True
    assert await gate.get(user_id="u1", chat_key="p:u1") is None


@pytest.mark.asyncio
async def test_expired_pending_is_pruned(monkeypatch):
    gate = ConfirmationGate(ttl=1)
    times = iter([0.0, 2.0])
    monkeypatch.setattr(
        "agentcore.mcp.confirm.time", SimpleNamespace(monotonic=lambda: next(times))
    )

    async def execute():
        return "done"

    await gate.offer(user_id="u1", chat_key="p:u1", summary="one", executor=execute)
    assert await gate.get(user_id="u1", chat_key="p:u1") is None


@pytest.mark.asyncio
async def test_concurrent_confirm_executes_once():
    gate = ConfirmationGate(ttl=10)
    calls = []

    async def execute():
        calls.append(1)
        await asyncio.sleep(0)
        return "done"

    await gate.offer(user_id="u1", chat_key="p:u1", summary="one", executor=execute)
    results = await asyncio.gather(
        gate.confirm(user_id="u1", chat_key="p:u1"),
        gate.confirm(user_id="u1", chat_key="p:u1"),
    )
    assert calls == [1]
    assert sum(r == "done" for r in results) == 1


@pytest.mark.asyncio
async def test_new_pending_waits_for_previous_execution():
    gate = ConfirmationGate(ttl=10)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def first():
        calls.append("first")
        started.set()
        await release.wait()
        return "first-done"

    async def second():
        calls.append("second")
        return "second-done"

    await gate.offer(user_id="u1", chat_key="p:u1", summary="one", executor=first)
    task1 = asyncio.create_task(gate.confirm(user_id="u1", chat_key="p:u1"))
    await started.wait()
    await gate.offer(user_id="u1", chat_key="p:u1", summary="two", executor=second)
    task2 = asyncio.create_task(gate.confirm(user_id="u1", chat_key="p:u1"))
    await asyncio.sleep(0)
    assert calls == ["first"]
    release.set()
    assert await task1 == "first-done"
    assert await task2 == "second-done"
    assert calls == ["first", "second"]
