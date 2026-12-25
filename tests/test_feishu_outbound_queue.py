"""飞书出站队列：只保序、不重发、有界、可停机 drain。"""

from __future__ import annotations

import asyncio

import pytest

from plugins.feishu_agent_adapter import outbound
from plugins.feishu_agent_adapter.outbound_queue import OutboundQueue, OutboundQueueFull


@pytest.mark.asyncio
async def test_same_key_is_fifo_and_other_keys_run_concurrently():
    queue = OutboundQueue(max_pending=8)
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    order: list[str] = []

    async def send(key: str, blocked: bool = False):
        order.append(f"start:{key}")
        if blocked:
            first_started.set()
            await release_first.wait()
        order.append(f"end:{key}")

    a = asyncio.create_task(queue.submit("a", lambda: send("a", True)))
    await first_started.wait()
    b = asyncio.create_task(queue.submit("a", lambda: send("a")))
    c = asyncio.create_task(queue.submit("b", lambda: send("b")))
    await asyncio.wait_for(c, 1)
    assert order == ["start:a", "start:b", "end:b"]
    assert not b.done()
    release_first.set()
    await asyncio.wait_for(asyncio.gather(a, b), 1)
    assert order == ["start:a", "start:b", "end:b", "end:a", "start:a", "end:a"]


@pytest.mark.asyncio
async def test_failed_predecessor_does_not_block_later_same_key_send():
    queue = OutboundQueue()
    sent: list[str] = []

    async def first():
        sent.append("first")
        raise RuntimeError("send failed")

    async def second():
        sent.append("second")
        return "ok"

    results = await asyncio.gather(
        queue.submit("a", first), queue.submit("a", second), return_exceptions=True
    )
    assert isinstance(results[0], RuntimeError)
    assert results[1] == "ok"
    assert sent == ["first", "second"]
    assert queue.pending("a") == 0


@pytest.mark.asyncio
async def test_cancelling_queued_waiter_does_not_cancel_inflight_predecessor():
    queue = OutboundQueue()
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def first():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def second():
        return "unexpected"

    running = asyncio.create_task(queue.submit("a", first))
    await started.wait()
    queued = asyncio.create_task(queue.submit("a", second))
    # 让内部排队 Task 真正开始 await 前驱，而不是在创建阶段被取消。
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    assert not cancelled.is_set()
    assert not running.done()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert cancelled.is_set()
    assert queue.pending("a") == 0


@pytest.mark.asyncio
async def test_cancelled_predecessor_does_not_block_later_same_key_send():
    queue = OutboundQueue()
    started = asyncio.Event()
    sent: list[str] = []

    async def first():
        started.set()
        await asyncio.Event().wait()

    async def second():
        sent.append("second")
        return "ok"

    running = asyncio.create_task(queue.submit("a", first))
    await started.wait()
    queued = asyncio.create_task(queue.submit("a", second))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert await asyncio.wait_for(queued, 1) == "ok"
    assert sent == ["second"]


@pytest.mark.asyncio
async def test_queue_full_does_not_start_factory_and_releases_capacity():
    queue = OutboundQueue(max_pending=1)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def send():
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()

    first = asyncio.create_task(queue.submit("a", send))
    await started.wait()
    with pytest.raises(OutboundQueueFull):
        await queue.submit("a", send)
    assert calls == 1
    release.set()
    await first
    await queue.submit("a", send)
    assert calls == 2


@pytest.mark.asyncio
async def test_closed_queue_rejects_without_calling_factory():
    queue = OutboundQueue()
    await queue.close()
    called = False

    async def send():
        nonlocal called
        called = True

    with pytest.raises(OutboundQueueFull):
        await queue.submit("a", send)
    assert not called


@pytest.mark.asyncio
async def test_drain_waits_for_inflight_and_queued_sends():
    queue = OutboundQueue()
    started = asyncio.Event()
    release = asyncio.Event()
    sent: list[str] = []

    async def send(name: str):
        if name == "first":
            started.set()
            await release.wait()
        sent.append(name)

    first = asyncio.create_task(queue.submit("a", lambda: send("first")))
    await started.wait()
    second = asyncio.create_task(queue.submit("a", lambda: send("second")))
    release.set()
    await first
    await asyncio.wait_for(queue.close(), 1)
    await second
    assert sent == ["first", "second"]


@pytest.mark.asyncio
async def test_drain_timeout_cancels_once_and_does_not_requeue():
    queue = OutboundQueue()
    started = asyncio.Event()
    cancelled = asyncio.Event()
    calls = 0

    async def send():
        nonlocal calls
        calls += 1
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    task = asyncio.create_task(queue.submit("a", send))
    await started.wait()
    await asyncio.wait_for(queue.close(timeout=0.01), 1)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert cancelled.is_set()
    assert calls == 1
    assert queue.pending("a") == 0


@pytest.mark.asyncio
async def test_full_queue_skips_engine_before_it_is_called():
    from plugins.feishu_agent_adapter.handler import FeishuMessageHandler

    queue = OutboundQueue(max_pending=1)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def send():
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()

    class Engine:
        async def run(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            return "unexpected"

    busy = asyncio.create_task(queue.submit("feishu:p:ou_test", send))
    await started.wait()
    handler = FeishuMessageHandler(engine=Engine(), outbound_queue=queue)
    await handler._answer(
        [
            {
                "user_id": "ou_test",
                "group_id": None,
                "text": "hello",
                "message_id": "om_test",
            }
        ]
    )
    assert calls == 1
    release.set()
    await busy
    await handler.close()


@pytest.mark.asyncio
async def test_handler_send_uncertain_is_recorded_once_on_shutdown_cancel(
    tmp_path, monkeypatch
):
    from plugins.feishu_agent_adapter.handler import FeishuMessageHandler

    ledger = tmp_path / "outbox.jsonl"
    monkeypatch.setenv("AGENT_OUTBOX_FILE", str(ledger))
    channel = type("Channel", (), {"send": lambda self, *a: asyncio.Event().wait()})()
    handler = FeishuMessageHandler(channel=channel)
    started = asyncio.Event()

    original = outbound.send_text

    async def observed(*args, **kwargs):
        started.set()
        return await original(*args, **kwargs)

    monkeypatch.setattr(outbound, "send_text", observed)
    payload = {"user_id": "ou_test", "group_id": None, "message_id": "om_test"}
    task = asyncio.create_task(handler._send_reply(payload, "hello"))
    await started.wait()
    await handler.close(timeout=0.01)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    lines = ledger.with_name(ledger.name + ".uncertain").read_text().splitlines()
    assert len(lines) == 1
    assert '"uncertain"' in lines[0]
