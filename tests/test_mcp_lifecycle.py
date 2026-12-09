from __future__ import annotations

from types import SimpleNamespace

import pytest

from plugins.qq_agent_adapter.lifecycle import shutdown_agent


@pytest.mark.asyncio
async def test_mcp_closes_after_debounce_before_memory():
    calls = []

    async def drain(timeout=None):
        calls.append("scheduler")

    async def flush():
        calls.append("debounce")

    async def close_mcp():
        calls.append("mcp")

    async def close_memory():
        calls.append("memory")

    await shutdown_agent(
        debouncer=SimpleNamespace(flush_all=flush),
        memory=SimpleNamespace(aclose=close_memory),
        scheduler=SimpleNamespace(drain=drain),
        mcp_aclose=close_mcp,
    )
    assert calls == ["scheduler", "debounce", "mcp", "memory"]


@pytest.mark.asyncio
async def test_mcp_close_failure_does_not_block_memory():
    calls = []

    async def close_mcp():
        calls.append("mcp")
        raise RuntimeError("boom")

    async def close_memory():
        calls.append("memory")

    await shutdown_agent(
        memory=SimpleNamespace(aclose=close_memory),
        mcp_aclose=close_mcp,
    )
    assert calls == ["mcp", "memory"]
