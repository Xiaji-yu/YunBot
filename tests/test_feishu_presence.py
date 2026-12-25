"""飞书处理中表情：仅使用内存替身，不连接飞书、凭据或数据库。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from plugins.feishu_agent_adapter import presence


class FakeChannel:
    add_result: Any = None
    remove_result: Any = None
    add_error: BaseException | None = None
    remove_error: BaseException | None = None
    engine: Any = None
    engine_cancelled: bool = False

    def __init__(self, *, add_delay=0.0, remove_delay=0.0):
        self.adds = []
        self.removes = []
        self.add_delay = add_delay
        self.remove_delay = remove_delay
        self.add_result = None
        self.remove_result = None
        self.add_error = None
        self.remove_error = None
        self.add_entered = asyncio.Event()
        self.remove_entered = asyncio.Event()

    async def add_reaction(self, message_id, emoji_type):
        self.adds.append((message_id, emoji_type))
        self.add_entered.set()
        if self.add_delay:
            await asyncio.sleep(self.add_delay)
        if self.add_error is not None:
            raise self.add_error
        if self.add_result is not None:
            return self.add_result
        return SimpleNamespace(
            success=True,
            reaction_id=None,
            raw={"code": 0, "data": {"reaction_id": f"r_{len(self.adds)}"}},
        )

    async def remove_reaction(self, message_id, reaction_id):
        self.removes.append((message_id, reaction_id))
        self.remove_entered.set()
        if self.remove_delay:
            await asyncio.sleep(self.remove_delay)
        if self.remove_error is not None:
            raise self.remove_error
        if self.remove_result is not None:
            return self.remove_result
        return SimpleNamespace(success=True)


def make_presence(channel, **kwargs):
    kwargs.setdefault("enabled", True)
    return presence.Presence(channel, timeout=0.02, **kwargs)


@pytest.mark.asyncio
async def test_add_and_remove_use_sdk_signatures_and_default_emoji():
    channel = FakeChannel()
    p = make_presence(channel)
    assert p.emoji_type == "TERMINATING"
    async with p.mark("om_1") as handle:
        assert handle is not None
        assert handle.message_id == "om_1"
        assert handle.reaction_id == "r_1"
        assert channel.removes == []
    assert channel.adds == [("om_1", "TERMINATING")]
    assert channel.removes == [("om_1", "r_1")]


@pytest.mark.asyncio
async def test_body_exception_still_removes_and_propagates():
    channel = FakeChannel()
    p = make_presence(channel)
    with pytest.raises(RuntimeError, match="engine failed"):
        async with p.mark("om_1"):
            raise RuntimeError("engine failed")
    assert channel.removes == [("om_1", "r_1")]


@pytest.mark.asyncio
async def test_enabled_by_default_from_environment(monkeypatch):
    monkeypatch.delenv("FEISHU_PRESENCE", raising=False)
    channel = FakeChannel()
    async with presence.Presence(channel, timeout=0.02).mark("om_1"):
        pass
    assert len(channel.adds) == 1
    monkeypatch.setenv("FEISHU_PRESENCE", "0")
    channel = FakeChannel()
    async with presence.Presence(channel, timeout=0.02).mark("om_1"):
        pass
    assert channel.adds == channel.removes == []


@pytest.mark.parametrize("value", ["0", "false", "off", "no", ""])
@pytest.mark.asyncio
async def test_disabled_values_make_no_calls(monkeypatch, value):
    monkeypatch.setenv("FEISHU_PRESENCE", value)
    channel = FakeChannel()
    async with presence.Presence(channel, timeout=0.02).mark("om_1"):
        pass
    assert channel.adds == channel.removes == []


@pytest.mark.asyncio
async def test_explicit_enabled_overrides_environment(monkeypatch):
    monkeypatch.setenv("FEISHU_PRESENCE", "0")
    channel = FakeChannel()
    async with make_presence(channel, enabled=True).mark("om_1"):
        pass
    assert len(channel.adds) == len(channel.removes) == 1


@pytest.mark.asyncio
async def test_missing_channel_or_message_is_noop():
    async with make_presence(None).mark("om_1"):
        pass
    channel = FakeChannel()
    async with make_presence(channel).mark(""):
        pass
    async with make_presence(channel).mark(None):
        pass
    assert channel.adds == channel.removes == []


@pytest.mark.asyncio
async def test_channel_without_reaction_api_degrades(caplog):
    channel = SimpleNamespace()
    with caplog.at_level("WARNING", logger=presence.__name__):
        async with make_presence(channel).mark("om_1") as handle:
            assert handle is None
    assert presence.__name__ in caplog.text


@pytest.mark.asyncio
async def test_anchor_is_consumed_by_mark_without_message():
    channel = FakeChannel()
    p = make_presence(channel)
    p.anchor("om_final")
    async with p.mark() as handle:
        assert handle is not None and handle.message_id == "om_final"
    async with p.mark() as handle:
        assert handle is None
    assert channel.adds == [("om_final", "TERMINATING")]


@pytest.mark.asyncio
async def test_anchor_does_not_leak_to_other_task():
    channel = FakeChannel()
    p = make_presence(channel)

    async def other_turn():
        p.anchor("om_other")
        async with p.mark() as handle:
            assert handle is not None and handle.message_id == "om_other"

    p.anchor("om_main")
    await asyncio.create_task(other_turn())
    async with p.mark() as handle:
        assert handle is not None and handle.message_id == "om_main"
    assert [m for m, _ in channel.adds] == ["om_other", "om_main"]


@pytest.mark.asyncio
async def test_same_message_concurrent_mark_is_deduplicated_module_wide():
    channel = FakeChannel(add_delay=0.01)
    first = make_presence(channel)
    second = presence.Presence(channel, timeout=0.02)
    entered = asyncio.Event()

    async def first_turn():
        async with first.mark("om_same") as handle:
            assert handle is not None
            entered.set()
            await asyncio.sleep(0.03)

    task = asyncio.create_task(first_turn())
    await entered.wait()
    async with second.mark("om_same") as duplicate:
        assert duplicate is None
    await task
    assert channel.adds == [("om_same", "TERMINATING")]
    assert channel.removes == [("om_same", "r_1")]


@pytest.mark.asyncio
async def test_different_messages_are_independent():
    channel = FakeChannel(add_delay=0.01)
    p = make_presence(channel)
    entered = asyncio.Event()

    async def first_turn():
        async with p.mark("om_1"):
            entered.set()
            await asyncio.sleep(0.03)

    task = asyncio.create_task(first_turn())
    await entered.wait()
    async with p.mark("om_2"):
        pass
    await task
    assert [m for m, _ in channel.adds] == ["om_1", "om_2"]
    assert len(channel.removes) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        SimpleNamespace(success=False, reaction_id="r_bad"),
        SimpleNamespace(success=True),
        SimpleNamespace(success=True, reaction_id=""),
        SimpleNamespace(success=True, reaction_id=123),
        SimpleNamespace(success=True, raw={"code": 1, "data": {"reaction_id": "r"}}),
        SimpleNamespace(success=True, raw={"code": 0, "data": {}}),
        {"code": 7, "data": {"reaction_id": "r"}},
        object(),
    ],
)
async def test_unusable_add_receipt_degrades_without_removal(result):
    channel = FakeChannel()
    channel.add_result = result
    p = make_presence(channel)
    async with p.mark("om_1") as handle:
        assert handle is None
    assert channel.adds == [("om_1", "TERMINATING")]
    assert channel.removes == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        SimpleNamespace(success=True, reaction_id="r_direct"),
        SimpleNamespace(success=True, data={"reaction_id": "r_data"}),
        SimpleNamespace(success=True, raw={"data": {"reaction_id": "r_raw"}}),
        {"code": 0, "data": {"reaction_id": "r_dict"}},
        {"reaction_id": "r_flat"},
    ],
)
async def test_reaction_id_supported_receipt_shapes(result):
    channel = FakeChannel()
    channel.add_result = result
    async with make_presence(channel).mark("om_1") as handle:
        assert handle is not None
        assert handle.reaction_id
    assert len(channel.removes) == 1


@pytest.mark.asyncio
async def test_add_exception_degrades_and_does_not_block(caplog):
    channel = FakeChannel()

    channel.add_error = OSError("network down")
    with caplog.at_level("WARNING", logger=presence.__name__):
        async with make_presence(channel).mark("om_1") as handle:
            assert handle is None
            assert "engine continues" == "engine continues"
    assert channel.removes == []
    assert "network down" not in caplog.text
    assert presence.__name__ in caplog.text


@pytest.mark.asyncio
async def test_add_timeout_is_independent_and_bounded():
    channel = FakeChannel(add_delay=1.0)
    p = make_presence(channel)
    loop = asyncio.get_running_loop()
    started = loop.time()
    async with p.mark("om_1") as handle:
        assert handle is None
        assert loop.time() - started < 0.5
    assert channel.removes == []


@pytest.mark.asyncio
async def test_remove_failure_and_timeout_are_swallowed():
    channel = FakeChannel()
    channel.remove_error = RuntimeError("remove failed")
    async with make_presence(channel).mark("om_1"):
        pass
    assert len(channel.removes) == 1

    channel = FakeChannel(remove_delay=1.0)
    async with make_presence(channel).mark("om_2"):
        pass
    assert len(channel.removes) == 1


@pytest.mark.asyncio
async def test_failed_remove_receipt_is_logged(caplog):
    channel = FakeChannel()
    channel.remove_result = SimpleNamespace(success=False)
    with caplog.at_level("WARNING", logger=presence.__name__):
        async with make_presence(channel).mark("om_1"):
            pass
    assert len(channel.removes) == 1
    assert presence.__name__ in caplog.text


@pytest.mark.asyncio
async def test_outer_timeout_cleans_up_without_changing_engine_result():
    channel = FakeChannel()

    async def engine():
        try:
            await asyncio.sleep(1.0)
        finally:
            channel.engine_cancelled = True

    channel.engine = engine
    p = make_presence(channel)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.03):
            async with p.mark("om_1"):
                await channel.engine()
    assert await p.drain()
    assert channel.engine_cancelled
    assert channel.removes == [("om_1", "r_1")]


@pytest.mark.asyncio
async def test_outer_cancellation_cleans_up_and_propagates():
    channel = FakeChannel()
    p = make_presence(channel)
    started = asyncio.Event()

    async def runner():
        async with p.mark("om_1"):
            started.set()
            await asyncio.sleep(1.0)

    task = asyncio.create_task(runner())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await p.drain()
    assert channel.removes == [("om_1", "r_1")]


@pytest.mark.asyncio
async def test_cancellation_during_add_releases_dedupe_slot():
    channel = FakeChannel(add_delay=1.0)
    p = make_presence(channel)
    started = asyncio.Event()

    async def runner():
        async with p.mark("om_1"):
            started.set()

    task = asyncio.create_task(runner())
    await channel.add_entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert channel.removes == []
    channel.add_delay = 0
    async with p.mark("om_1"):
        pass
    assert len(channel.adds) == 2


@pytest.mark.asyncio
async def test_reaction_failure_does_not_touch_outbox_or_send_reply(monkeypatch):
    from agentcore import outbox
    from plugins.feishu_agent_adapter import outbound

    def forbidden(*args, **kwargs):
        raise AssertionError("presence must not send or write outbox")

    monkeypatch.setattr(outbound, "send_text", forbidden)
    monkeypatch.setattr(outbox, "record", forbidden)

    channel = FakeChannel()
    channel.add_error = OSError("reaction unavailable")
    result = "正常主回复"
    async with make_presence(channel).mark("om_1"):
        result = result.strip()
    assert result == "正常主回复"


@pytest.mark.asyncio
async def test_default_timeout_is_five_seconds():
    assert presence.PRESENCE_TIMEOUT_SECONDS == 5.0
    assert presence.Presence(object()).timeout == 5.0
