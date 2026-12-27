"""P2 持久化事件去重：仅使用临时 SQLite，不连接飞书或生产库。"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from plugins.feishu_agent_adapter.config import FeishuConfig
from plugins.feishu_agent_adapter.transport import FeishuTransport


def _cfg() -> FeishuConfig:
    return FeishuConfig(app_id="cli_seen_test", app_secret="test-only")


def _event(event_id: str = "om_1", **extra) -> SimpleNamespace:
    return SimpleNamespace(id=event_id, **extra)


def _rows(path):
    with sqlite3.connect(path) as db:
        return db.execute(
            "SELECT app_id, event_type, event_id, state FROM feishu_seen"
        ).fetchall()


def test_default_store_permissions_wal_and_no_message_body(tmp_path):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "state" / "feishu_seen.sqlite3"
    store = SeenStore("cli_a", db_path=path)
    try:
        assert store.claim("cli_a", "message", "om_1") is True
        assert store.claim("cli_a", "message", "om_1") is False
    finally:
        store.close()

    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        columns = [row[1] for row in db.execute("PRAGMA table_info(feishu_seen)")]
    assert set(columns) == {
        "app_id",
        "event_type",
        "event_id",
        "state",
        "created_at",
        "updated_at",
    }
    assert b"private message text marker" not in path.read_bytes()


def test_default_database_path_is_data_state(tmp_path, monkeypatch):
    from plugins.feishu_agent_adapter.seen import DEFAULT_DB_PATH, SeenStore

    monkeypatch.chdir(tmp_path)
    assert DEFAULT_DB_PATH == Path("data/state/feishu_seen.sqlite3")
    store = SeenStore("cli_a")
    try:
        assert store.claim("cli_a", "message", "om_default")
    finally:
        store.close()
    assert (tmp_path / "data/state/feishu_seen.sqlite3").is_file()


def test_duplicate_across_restart_and_key_includes_app_and_type(tmp_path):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    store = SeenStore("cli_a", db_path=path)
    assert store.claim("cli_a", "message", "om_1")
    store.done("cli_a", "message", "om_1")
    store.close()

    reopened = SeenStore("cli_a", db_path=path)
    try:
        assert reopened.claim("cli_a", "message", "om_1") is False
        assert reopened.claim("cli_b", "message", "om_1") is True
        assert reopened.claim("cli_a", "card.action.trigger", "om_1") is True
    finally:
        reopened.close()


@pytest.mark.asyncio
async def test_concurrent_claim_has_one_winner(tmp_path):
    from plugins.feishu_agent_adapter.seen import SeenStore

    store = SeenStore("cli_a", db_path=tmp_path / "seen.sqlite3")
    try:
        barrier = asyncio.Event()

        async def claim_once() -> bool:
            await barrier.wait()
            return await asyncio.to_thread(store.claim, "cli_a", "message", "om_race")

        tasks = [asyncio.create_task(claim_once()) for _ in range(16)]
        barrier.set()
        results = await asyncio.gather(*tasks)
        assert results.count(True) == 1
        assert results.count(False) == 15
    finally:
        store.close()


def test_concurrent_claims_from_separate_connections_have_one_winner(tmp_path):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    stores = [SeenStore("cli_a", db_path=path) for _ in range(8)]
    barrier = threading.Barrier(len(stores))

    def claim_once(store: SeenStore) -> bool:
        try:
            barrier.wait(timeout=10)
            return store.claim("cli_a", "message", "om_multi_connection")
        finally:
            store.close()

    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        results = list(pool.map(claim_once, stores))
    assert results.count(True) == 1
    assert _rows(path) == [("cli_a", "message", "om_multi_connection", "inflight")]


def test_ttl_and_capacity_cleanup_use_injected_clock(tmp_path):
    from plugins.feishu_agent_adapter.seen import SeenStore

    now = [1000.0]
    path = tmp_path / "seen.sqlite3"
    store = SeenStore(
        "cli_a",
        db_path=path,
        clock=lambda: now[0],
        ttl_seconds=10,
        max_records=2,
        cleanup_interval_seconds=5,
    )
    try:
        assert store.claim("cli_a", "message", "old")
        assert store.claim("cli_a", "message", "keep")
        now[0] += 6
        assert store.claim("cli_a", "message", "new")
        assert len(_rows(path)) == 2  # 定期清理删除最旧记录
        assert ("cli_a", "message", "keep", "inflight") in _rows(path)
        now[0] += 5
        assert store.claim("cli_a", "message", "after-expiry")
        rows = _rows(path)
        assert ("cli_a", "message", "old", "inflight") not in rows
        assert ("cli_a", "message", "keep", "inflight") not in rows
        assert ("cli_a", "message", "new", "inflight") in rows
        assert len(rows) <= 2
    finally:
        store.close()


def test_corrupt_database_is_quarantined_and_recovered(tmp_path, caplog):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    path.write_bytes(b"not a sqlite database")
    with caplog.at_level(logging.WARNING):
        store = SeenStore("cli_a", db_path=path)
    try:
        assert any("损坏" in record.getMessage() for record in caplog.records)
        assert list(tmp_path.glob("seen.sqlite3.corrupt-*"))
        assert store.claim("cli_a", "message", "om_1") is True
    finally:
        store.close()


def test_non_corruption_sqlite_error_is_not_quarantined(tmp_path, monkeypatch):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    path.write_bytes(b"keep this file")
    connect = Mock(side_effect=sqlite3.OperationalError("database is locked"))
    monkeypatch.setattr(SeenStore, "_connect", connect)
    with pytest.raises(sqlite3.OperationalError):
        SeenStore("cli_a", db_path=path)
    assert path.read_bytes() == b"keep this file"
    assert not list(tmp_path.glob("seen.sqlite3.corrupt-*"))
    assert connect.call_count == 1


class _FailingStore:
    def __init__(self, *, fail_claim=False, fail_done=False):
        self.fail_claim = fail_claim
        self.fail_done = fail_done
        self.claims = 0
        self.dones = 0
        self.releases = 0

    def claim(self, app_id: str, event_type: str, event_id: str) -> bool:
        self.claims += 1
        if self.fail_claim:
            raise sqlite3.OperationalError("disk unavailable")
        return self.claims == 1

    def done(self, app_id: str, event_type: str, event_id: str) -> None:
        self.dones += 1
        if self.fail_done:
            raise sqlite3.OperationalError("disk unavailable")

    def release(self, app_id: str, event_type: str, event_id: str) -> None:
        self.releases += 1


@pytest.mark.asyncio
async def test_transport_deduplicates_before_handler_and_done_after_return(tmp_path):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    store = SeenStore("cli_seen_test", db_path=path)
    handler = Mock(return_value=None)
    transport = FeishuTransport(
        _cfg(), handler, seen_store=store, main_loop=asyncio.get_running_loop()
    )
    transport._accepting = True
    try:
        await transport._dispatch_to_main(_event("om_1", chat_id="oc_a"))
        await transport._dispatch_to_main(_event("om_1", chat_id="oc_b"))
        assert handler.call_count == 1
        assert _rows(path) == [("cli_seen_test", "message", "om_1", "done")]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_transport_handler_exception_releases_but_engine_error_does_not_rerun(
    tmp_path,
):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    store = SeenStore("cli_seen_test", db_path=path)
    handler = Mock(side_effect=[RuntimeError("before side effect"), None, None])
    transport = FeishuTransport(
        _cfg(), handler, seen_store=store, main_loop=asyncio.get_running_loop()
    )
    transport._accepting = True
    try:
        await transport._dispatch_to_main(_event("om_release"))
        assert _rows(path) == []
        await transport._dispatch_to_main(_event("om_release"))
        await transport._dispatch_to_main(_event("om_release"))
        assert handler.call_count == 2
        assert _rows(path)[0][3] == "done"
    finally:
        store.close()


@pytest.mark.asyncio
async def test_transport_cancellation_keeps_inflight_and_never_releases():
    """取消可能发生在副作用之后，不能 release 后重放同一事件。"""
    store = _FailingStore()
    started = asyncio.Event()

    async def handler(_inbound):
        started.set()
        await asyncio.Event().wait()

    transport = FeishuTransport(_cfg(), handler, seen_store=store)
    transport._accepting = True
    task = asyncio.create_task(transport._dispatch_to_main(_event("om_cancel")))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.releases == 0
    await transport._dispatch_to_main(_event("om_cancel"))
    assert store.claims == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["claim", "open", "missing_id"])
async def test_transport_fail_closed_and_missing_identifier_drops(failure, caplog):
    store = None if failure == "open" else _FailingStore(fail_claim=failure == "claim")
    handler = Mock()
    transport = FeishuTransport(
        _cfg(),
        handler,
        seen_store=store,
        seen_factory=Mock(side_effect=sqlite3.OperationalError("read-only")),
        main_loop=asyncio.get_running_loop(),
    )
    transport._accepting = True
    inbound = _event() if failure != "missing_id" else SimpleNamespace(chat_id="oc_a")
    with caplog.at_level(logging.WARNING):
        await transport._dispatch_to_main(inbound)
    assert handler.call_count == 0
    assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.asyncio
async def test_transport_done_write_failure_does_not_reinvoke_handler(caplog):
    store = _FailingStore(fail_done=True)
    handler = Mock()
    transport = FeishuTransport(
        _cfg(), handler, seen_store=store, main_loop=asyncio.get_running_loop()
    )
    transport._accepting = True
    with caplog.at_level(logging.WARNING):
        await transport._dispatch_to_main(_event("om_1"))
        await transport._dispatch_to_main(_event("om_1"))
    assert handler.call_count == 1
    assert store.dones == 1
    assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.asyncio
async def test_transport_real_sqlite_write_trigger_failure_never_calls_handler(
    tmp_path, caplog
):
    from plugins.feishu_agent_adapter.seen import SeenStore

    path = tmp_path / "seen.sqlite3"
    store = SeenStore("cli_seen_test", db_path=path)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TRIGGER reject_insert BEFORE INSERT ON feishu_seen "
            "BEGIN SELECT RAISE(ABORT, 'write denied'); END"
        )
    handler = Mock()
    transport = FeishuTransport(
        _cfg(), handler, seen_store=store, main_loop=asyncio.get_running_loop()
    )
    transport._accepting = True
    try:
        with caplog.at_level(logging.WARNING):
            await transport._dispatch_to_main(_event("om_1"))
        assert handler.call_count == 0
        assert any(record.levelno == logging.WARNING for record in caplog.records)
    finally:
        store.close()
