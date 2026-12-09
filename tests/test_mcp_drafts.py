from __future__ import annotations

import stat
from types import SimpleNamespace

import pytest

from agentcore.mcp.drafts import DraftStore


@pytest.mark.asyncio
async def test_draft_roundtrip_consume_and_permissions(tmp_path):
    store = DraftStore(tmp_path)
    handle = await store.put("hello 世界")
    path = tmp_path / f"{handle}.bin"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert await store.read(handle) == "hello 世界".encode()
    assert await store.consume(handle) == "hello 世界".encode()
    assert not path.exists()
    with pytest.raises(ValueError):
        await store.read(handle)


@pytest.mark.asyncio
async def test_draft_ttl_and_size_limit(tmp_path, monkeypatch):
    store = DraftStore(tmp_path, ttl=10, max_bytes=4)
    with pytest.raises(ValueError):
        await store.put("12345")
    small = await store.put("1234")
    monkeypatch.setattr(
        "agentcore.mcp.drafts.time", SimpleNamespace(time=lambda: 10**20)
    )
    with pytest.raises(ValueError):
        await store.read(small)


@pytest.mark.asyncio
async def test_draft_rejects_bad_handle(tmp_path):
    store = DraftStore(tmp_path)
    with pytest.raises(ValueError):
        await store.read("../secret")
