"""飞书传输层 spike：独立 loop/线程、回调桥、配置项、启停与错误日志。"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from plugins.feishu_agent_adapter import seen
from plugins.feishu_agent_adapter.config import FeishuConfig
from plugins.feishu_agent_adapter.transport import FeishuTransport, build_lark_options


@pytest.fixture(autouse=True)
def _isolated_seen_store(tmp_path, monkeypatch):
    """真实 transport 默认去重库也必须隔离，重复本地运行不得互相抑制。"""
    monkeypatch.setattr(seen, "DEFAULT_DB_PATH", tmp_path / "feishu_seen.sqlite3")


def test_plugin_import_does_not_import_lark():
    code = (
        "import sys; import plugins.feishu_agent_adapter; "
        "raise SystemExit(1 if 'lark_oapi' in sys.modules else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True)
    assert result.returncode == 0, result.stderr.decode()


def test_lark_logging_redacts_ws_credentials(caplog):
    from plugins.feishu_agent_adapter.transport import _configure_lark_logging

    _configure_lark_logging()
    logger = logging.getLogger("Lark")
    with caplog.at_level(logging.INFO, logger="Lark"):
        logger.info(
            "connected to wss://example.invalid/ws?access_key=secret-key&ticket=secret-ticket"
        )
    assert "secret-key" not in caplog.text
    assert "secret-ticket" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_lark_options_exact_safety_and_policy():
    opts = build_lark_options()
    assert (
        opts["log_level"].value == 40
    )  # ERROR：禁止 SDK 打印含临时 WS 凭据的 INFO URL
    policy = opts["policy"]
    assert policy.dm_policy == "open"
    assert policy.group_policy == "open"
    assert policy.require_mention is False
    assert policy.respond_to_mention_all is False

    safety = opts["safety"]
    assert safety.dedup.enabled is True
    assert safety.text_batch.delay_ms == 0
    assert safety.text_batch.long_delay_ms == 0
    assert safety.text_batch.max_messages == 1
    assert safety.text_batch.max_chars == 1
    assert safety.media_batch.enabled is False
    assert safety.chat_queue.enabled is True

    inbound = opts["inbound"]
    assert inbound.expand_merge_forward is False
    assert inbound.fetch_interactive_card is False
    assert inbound.reaction_notifications == "off"
    assert inbound.drop_self_sent is True
    media = inbound.media_capabilities
    assert (media.image, media.audio, media.video, media.file, media.sticker) == (
        True,
        False,
        False,
        False,
        False,
    )

    outbound = opts["outbound"]
    assert outbound.retry.max_attempts == 1
    assert outbound.markdown_converter.enabled is False


class _FakeChannel:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.handlers: dict[str, list] = {}
        self.stop_calls = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self.start_thread_id: int | None = None

    def on(self, name, handler):
        self.handlers.setdefault(name, []).append(handler)

        def _unsubscribe():
            if handler in self.handlers.get(name, []):
                self.handlers[name].remove(handler)

        return _unsubscribe

    def start(self):
        self.start_thread_id = threading.get_ident()
        self.started.set()
        if self.fail:
            raise RuntimeError("secret-app-secret-should-not-log")
        # 模拟 WSClient.start() 阻塞直到 stop。
        self.release.wait(5.0)

    def stop(self, join_timeout=5):
        self.stop_calls += 1
        self.release.set()


@pytest.mark.asyncio
async def test_transport_independent_loop_callback_bridge_and_stop_recycles_thread(
    caplog,
):
    fake = _FakeChannel()
    main_loop = asyncio.get_running_loop()
    main_thread = threading.get_ident()
    seen: list[tuple[object, int]] = []
    event = asyncio.Event()

    async def _on_message(msg):
        seen.append((msg, threading.get_ident()))
        event.set()

    cfg = FeishuConfig(app_id="cli_test", app_secret="sec_test")
    transport = FeishuTransport(cfg, _on_message, channel_factory=lambda _cfg: fake)
    assert await transport.start() is True
    assert transport.available is True
    assert fake.start_thread_id != main_thread
    assert transport.loop is not main_loop
    thread = transport.thread
    assert thread is not None and thread.is_alive()
    handler = fake.handlers["message"][0]

    # 从非主线程调用 SDK handler，验证桥回主 loop
    caller = threading.Thread(
        target=handler, args=(SimpleNamespace(id="m1"),), daemon=True
    )
    caller.start()
    caller.join(2.0)
    await asyncio.wait_for(event.wait(), timeout=2.0)
    assert seen and seen[0][1] == main_thread

    # quiesce 后不再接收新事件，但 channel 尚未 stop
    transport.quiesce()
    handler(SimpleNamespace(id="m2"))
    await asyncio.sleep(0.05)
    assert len(seen) == 1
    assert fake.stop_calls == 0
    assert transport.available is False

    await transport.stop()
    assert fake.stop_calls == 1
    assert not thread.is_alive()
    assert transport.thread is None
    assert transport.channel is None

    # 重连/错误日志只记类型，不泄露异常正文
    with caplog.at_level(logging.WARNING):
        transport._on_reconnecting()
        transport._on_reconnected()
        transport._on_channel_error(RuntimeError("secret-token-value"))
    assert "secret-token-value" not in caplog.text


@pytest.mark.asyncio
async def test_transport_start_failure_marks_unavailable_without_secret_leak(
    monkeypatch, caplog
):
    monkeypatch.setattr(
        "plugins.feishu_agent_adapter.transport.create_channel",
        lambda cfg: _FakeChannel(fail=True),
    )
    cfg = FeishuConfig(app_id="cli_x", app_secret="secret_abc")
    transport = FeishuTransport(cfg, lambda _m: None)
    with caplog.at_level(logging.WARNING):
        ok = await transport.start()
    assert ok is False
    assert transport.available is False
    assert transport.error is not None
    assert "secret_abc" not in caplog.text
    assert "secret-app-secret-should-not-log" not in caplog.text


class _ReadinessChannel(_FakeChannel):
    def __init__(self, *, fail_after: float | None = None):
        super().__init__()
        self.ready = False
        self.fail_after = fail_after

    @property
    def is_ready(self):
        return self.ready

    def start(self):
        self.start_thread_id = threading.get_ident()
        self.started.set()
        if self.fail_after is not None:
            time.sleep(self.fail_after)
            raise RuntimeError("late-secret")
        time.sleep(0.08)
        self.ready = True
        self.release.wait(5.0)


@pytest.mark.asyncio
async def test_transport_waits_for_real_readiness(monkeypatch):
    monkeypatch.setattr(
        "plugins.feishu_agent_adapter.transport._READY_TIMEOUT_SECONDS", 1.0
    )
    fake = _ReadinessChannel()
    transport = FeishuTransport(
        FeishuConfig(app_id="cli_x", app_secret="sec_x"),
        lambda _m: None,
        channel_factory=lambda _cfg: fake,
    )
    assert await transport.start() is True
    assert fake.ready is True
    assert transport.available is True
    await transport.stop()


@pytest.mark.asyncio
async def test_transport_delayed_failure_is_not_reported_ready(monkeypatch, caplog):
    monkeypatch.setattr(
        "plugins.feishu_agent_adapter.transport._READY_TIMEOUT_SECONDS", 1.0
    )
    fake = _ReadinessChannel(fail_after=0.08)
    transport = FeishuTransport(
        FeishuConfig(app_id="cli_x", app_secret="sec_x"),
        lambda _m: None,
        channel_factory=lambda _cfg: fake,
    )
    with caplog.at_level(logging.WARNING):
        assert await transport.start() is False
    assert transport.available is False
    assert transport.error is not None
    assert "late-secret" not in caplog.text


@pytest.mark.asyncio
async def test_transport_drops_callback_when_main_loop_closed(caplog):
    transport = FeishuTransport(
        FeishuConfig(app_id="cli_x", app_secret="sec_x"),
        lambda _m: None,
    )
    loop = asyncio.new_event_loop()
    loop.close()
    transport._main_loop = loop
    transport._accepting = True
    with caplog.at_level(logging.WARNING):
        transport._on_channel_message(SimpleNamespace(id="m1"))
    assert "主事件循环不可用" in caplog.text
