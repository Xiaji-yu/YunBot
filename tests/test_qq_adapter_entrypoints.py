"""QQ adapter 启动装配入口的 characterization 测试。

这些测试固定现有降级与异常隔离契约，不修改生产实现；高风险平台能力仍只留在
`plugins/qq_agent_adapter/`。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import plugins.qq_agent_adapter as adapter
from agentcore import groupstats
from agentcore.groupstats import raw as raw_archive
from agentcore.groupstats import tokenize as group_tokenize
from agentcore.scheduler import nudge as nudge_module
from agentcore.scheduler import push as push_module
from agentcore.scheduler.nudge_config import NudgeConfig
from agentcore.scheduler.push import PushConfig, PushJob

pytestmark = pytest.mark.asyncio


class RecordingScheduler:
    def __init__(self) -> None:
        self.intervals: list[dict] = []

    def add_interval(self, key, seconds, callback, *, name) -> None:
        self.intervals.append(
            {"key": key, "seconds": seconds, "callback": callback, "name": name}
        )


class FakeStore:
    def __init__(self) -> None:
        self.close_calls = 0

    async def aclose(self) -> None:
        self.close_calls += 1


class FakeArchiveStore(FakeStore):
    def __init__(self, *, fail_init: bool = False) -> None:
        super().__init__()
        self.fail_init = fail_init

    async def init(self) -> None:
        if self.fail_init:
            raise RuntimeError("archive init failed")


def _patch_push(
    monkeypatch,
    config: PushConfig,
    *,
    register_error: bool = False,
):
    monkeypatch.setattr(push_module, "load_push_config", lambda _config: config)
    monkeypatch.setattr(
        push_module.PushService, "_import_legacy_state", lambda self: None
    )
    registered: list[push_module.PushService] = []

    async def register_jobs(self):
        if register_error:
            raise RuntimeError("register failed")
        registered.append(self)
        return {}

    monkeypatch.setattr(push_module.PushService, "register_jobs", register_jobs)
    return registered


def _patch_nudge(
    monkeypatch,
    config: NudgeConfig,
    *,
    register_error: bool = False,
):
    monkeypatch.setattr(nudge_module, "load_nudge_config", lambda **kwargs: config)
    monkeypatch.setattr(nudge_module.NudgeService, "_load_hot", lambda self: None)
    registered: list[nudge_module.NudgeService] = []

    async def register_targets(self):
        if register_error:
            raise RuntimeError("register failed")
        registered.append(self)
        return {}

    monkeypatch.setattr(nudge_module.NudgeService, "register_targets", register_targets)
    return registered


def _push_config(**kwargs) -> PushConfig:
    kwargs.setdefault(
        "jobs",
        [
            PushJob(
                name="daily",
                cron="0 9 * * *",
                target="group:123",
                prompt="hello",
                template="",
            )
        ],
    )
    return PushConfig(**kwargs)


async def test_build_push_disabled_returns_none(monkeypatch) -> None:
    scheduler = RecordingScheduler()
    _patch_push(monkeypatch, _push_config(enabled=False))

    result = await adapter._build_push(object(), object(), object(), scheduler, {})

    assert result is None
    assert scheduler.intervals == []


async def test_build_push_registers_jobs_and_interval(monkeypatch) -> None:
    scheduler = RecordingScheduler()
    registered = _patch_push(monkeypatch, _push_config(enabled=True, tick=17))

    result = await adapter._build_push(object(), object(), object(), scheduler, {})

    assert registered == [result]
    assert scheduler.intervals == [
        {
            "key": "push",
            "seconds": 17,
            "callback": result.tick,
            "name": "定时内容推送",
        }
    ]


async def test_build_push_registration_failure_degrades_to_none(monkeypatch) -> None:
    scheduler = RecordingScheduler()
    _patch_push(monkeypatch, _push_config(enabled=True), register_error=True)

    result = await adapter._build_push(object(), object(), object(), scheduler, {})

    assert result is None
    assert scheduler.intervals == []


async def test_build_push_alert_notify_receives_message(monkeypatch) -> None:
    notices: list[str] = []

    async def notify(text: str) -> None:
        notices.append(text)

    _patch_push(monkeypatch, _push_config(enabled=True, jobs=[]))
    result = await adapter._build_push(
        object(), object(), object(), RecordingScheduler(), {}, notify=notify
    )

    await result.on_alert("push alert")

    assert notices == ["push alert"]


async def test_build_push_alert_isolates_notify_failure(monkeypatch) -> None:
    async def notify(text: str) -> None:
        raise RuntimeError("notify failed")

    _patch_push(monkeypatch, _push_config(enabled=True, jobs=[]))
    result = await adapter._build_push(
        object(), object(), object(), RecordingScheduler(), {}, notify=notify
    )

    await result.on_alert("push alert")


async def test_build_nudge_without_targets_returns_none(monkeypatch) -> None:
    scheduler = RecordingScheduler()
    _patch_nudge(monkeypatch, NudgeConfig(targets=[]))

    result = await adapter._build_nudge(object(), object(), object(), scheduler, {})

    assert result is None
    assert scheduler.intervals == []


async def test_build_nudge_registers_interval_even_when_disabled(monkeypatch) -> None:
    scheduler = RecordingScheduler()
    registered = _patch_nudge(
        monkeypatch,
        NudgeConfig(enabled=False, targets=["private:123"], tick_seconds=42),
    )

    result = await adapter._build_nudge(object(), object(), object(), scheduler, {})

    assert registered == [result]
    assert scheduler.intervals == [
        {
            "key": "nudge",
            "seconds": 42,
            "callback": result.tick,
            "name": "主动联系",
        }
    ]


async def test_build_nudge_registration_failure_degrades_to_none(monkeypatch) -> None:
    scheduler = RecordingScheduler()
    _patch_nudge(
        monkeypatch,
        NudgeConfig(enabled=True, targets=["private:123"]),
        register_error=True,
    )

    result = await adapter._build_nudge(object(), object(), object(), scheduler, {})

    assert result is None
    assert scheduler.intervals == []


async def test_build_nudge_alert_isolates_driver_notify_failure(monkeypatch) -> None:
    async def fail_notify(bot, text: str) -> None:
        raise RuntimeError("driver notify failed")

    monkeypatch.setattr(adapter, "_notify_superusers", fail_notify)
    _patch_nudge(monkeypatch, NudgeConfig(enabled=True, targets=["private:123"]))
    result = await adapter._build_nudge(
        object(),
        object(),
        object(),
        RecordingScheduler(),
        {},
        driver=SimpleNamespace(bots={"bot": object()}),
    )

    await result.on_alert("nudge alert")


async def test_init_group_stats_disabled(monkeypatch) -> None:
    monkeypatch.setattr(groupstats, "enabled", lambda: False)

    async def unexpected_open(db_url):
        raise AssertionError("disabled stats must not open a store")

    monkeypatch.setattr(groupstats, "open_store", unexpected_open)

    assert await adapter._init_group_stats("test-db") == (None, None)


async def test_init_group_stats_pg_failure_falls_back_to_memory(monkeypatch) -> None:
    store = FakeStore()
    collector = object()
    calls: list[str] = []

    async def open_store(db_url: str):
        calls.append(db_url)
        if len(calls) == 1:
            raise RuntimeError("pg failed")
        return store

    monkeypatch.setattr(groupstats, "enabled", lambda: True)
    monkeypatch.setattr(groupstats, "open_store", open_store)
    monkeypatch.setattr(groupstats, "configure", lambda candidate: collector)
    monkeypatch.setattr(group_tokenize, "prewarm", lambda: None)

    result = await adapter._init_group_stats("test-db")
    await asyncio.sleep(0)

    assert calls == ["test-db", ""]
    assert result == (store, collector)


async def test_init_group_stats_memory_failure_disables_feature(monkeypatch) -> None:
    async def open_store(db_url: str):
        raise RuntimeError("store failed")

    monkeypatch.setattr(groupstats, "enabled", lambda: True)
    monkeypatch.setattr(groupstats, "open_store", open_store)

    assert await adapter._init_group_stats("test-db") == (None, None)


async def test_init_group_stats_closes_store_when_collector_unavailable(
    monkeypatch,
) -> None:
    store = FakeStore()

    async def open_store(db_url: str):
        return store

    monkeypatch.setattr(groupstats, "enabled", lambda: True)
    monkeypatch.setattr(groupstats, "open_store", open_store)
    monkeypatch.setattr(groupstats, "configure", lambda candidate: None)

    assert await adapter._init_group_stats("test-db") == (None, None)
    assert store.close_calls == 1


async def test_init_group_archive_disabled(monkeypatch) -> None:
    monkeypatch.setattr(groupstats, "archive_enabled", lambda: False)

    def unexpected_store(db_url):
        raise AssertionError("disabled archive must not construct a store")

    monkeypatch.setattr(raw_archive, "RawArchiveStore", unexpected_store)

    assert await adapter._init_group_archive("test-db") == (None, None)


async def test_init_group_archive_without_db_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(groupstats, "archive_enabled", lambda: True)

    def unexpected_store(db_url):
        raise AssertionError("archive without DB must not construct a store")

    monkeypatch.setattr(raw_archive, "RawArchiveStore", unexpected_store)

    assert await adapter._init_group_archive("") == (None, None)


async def test_init_group_archive_init_failure_closes_store(monkeypatch) -> None:
    store = FakeArchiveStore(fail_init=True)
    monkeypatch.setattr(groupstats, "archive_enabled", lambda: True)
    monkeypatch.setattr(raw_archive, "RawArchiveStore", lambda db_url: store)

    assert await adapter._init_group_archive("test-db") == (None, None)
    assert store.close_calls == 1


async def test_init_group_archive_closes_store_when_buffer_unavailable(
    monkeypatch,
) -> None:
    store = FakeArchiveStore()
    monkeypatch.setattr(groupstats, "archive_enabled", lambda: True)
    monkeypatch.setattr(raw_archive, "RawArchiveStore", lambda db_url: store)
    monkeypatch.setattr(groupstats, "configure_archive", lambda candidate: None)

    assert await adapter._init_group_archive("test-db") == (None, None)
    assert store.close_calls == 1


async def test_init_group_archive_success_returns_store_and_buffer(monkeypatch) -> None:
    store = FakeArchiveStore()
    buffer = object()
    monkeypatch.setattr(groupstats, "archive_enabled", lambda: True)
    monkeypatch.setattr(raw_archive, "RawArchiveStore", lambda db_url: store)
    monkeypatch.setattr(groupstats, "configure_archive", lambda candidate: buffer)

    assert await adapter._init_group_archive("test-db") == (store, buffer)
    assert store.close_calls == 0
