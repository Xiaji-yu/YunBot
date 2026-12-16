"""健康心跳：组件采样、0600 原子写与停机标记。"""

from __future__ import annotations

import asyncio
import json
import stat

from plugins.qq_agent_adapter import health


class _Driver:
    def __init__(self, *, connected=True, web=True):
        self.bots = {"bot": object()} if connected else {}
        if web is not None:
            self._agent_web_mounted = web


class _Pool:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = 0

    async def fetchval(self, _sql):
        self.calls += 1
        if self.fail:
            raise RuntimeError("db down")
        return 1


class _Memory:
    def __init__(self, *, pool=None, db_url=None):
        self.pool = pool
        self.db_url = db_url


class _Scheduler:
    def __init__(self, *, started=True, draining=False):
        self._started = started
        self._draining = draining


def _snapshot(tmp_path, *, driver=None, memory=None, scheduler=None):
    monitor = health.HealthMonitor(
        driver=driver or _Driver(),
        memory=memory if memory is not None else _Memory(pool=_Pool()),
        scheduler=scheduler or _Scheduler(),
        interval=1,
        path=tmp_path / "health.json",
    )
    payload = asyncio.run(monitor._snapshot())
    monitor._write(payload)
    return payload, tmp_path / "health.json"


def test_healthy_snapshot_is_private(tmp_path):
    payload, path = _snapshot(tmp_path)

    assert payload["healthy"] is True
    assert payload["onebot"] is True
    assert payload["web"] is True
    assert payload["db"] is True
    assert payload["scheduler"] is True
    assert payload["shutting_down"] is False
    assert payload["errors"] == []
    assert set(payload) >= {
        "schema",
        "pid",
        "sha",
        "branch",
        "version",
        "started_at",
        "heartbeat_at",
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text(encoding="utf-8"))["healthy"] is True


def test_disconnected_onebot_is_unhealthy(tmp_path):
    payload, _ = _snapshot(tmp_path, driver=_Driver(connected=False, web=None))
    assert payload["onebot"] is False
    assert payload["web"] is None
    assert payload["healthy"] is False


def test_web_failure_is_unhealthy(tmp_path):
    payload, _ = _snapshot(tmp_path, driver=_Driver(web=False))
    assert payload["web"] is False
    assert payload["healthy"] is False


def test_db_pool_failure_is_unhealthy(tmp_path):
    payload, _ = _snapshot(tmp_path, memory=_Memory(pool=_Pool(fail=True)))
    assert payload["db"] is False
    assert any(e.startswith("db:") for e in payload["errors"])
    assert payload["healthy"] is False


def test_configured_db_without_pool_is_unhealthy(tmp_path):
    payload, _ = _snapshot(tmp_path, memory=_Memory(db_url="postgresql://unused/db"))
    assert payload["db"] is False
    assert "db: pool unavailable" in payload["errors"]


def test_in_memory_without_db_is_allowed(tmp_path):
    payload, _ = _snapshot(tmp_path, memory=_Memory())
    assert payload["db"] is None
    assert payload["healthy"] is True


def test_scheduler_draining_is_unhealthy(tmp_path):
    payload, _ = _snapshot(tmp_path, scheduler=_Scheduler(started=True, draining=True))
    assert payload["scheduler"] is False
    assert payload["healthy"] is False


def test_start_and_stop_writes_shutdown_marker(tmp_path):
    path = tmp_path / "health.json"
    monitor = health.HealthMonitor(
        driver=_Driver(),
        memory=_Memory(),
        scheduler=_Scheduler(),
        interval=0.01,
        path=path,
    )

    async def scenario():
        await monitor.start()
        await asyncio.sleep(0.03)
        await monitor.stop()

    asyncio.run(scenario())
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["shutting_down"] is True
    assert payload["healthy"] is False
    assert monitor._task is None


def test_invalid_interval_falls_back_to_five(monkeypatch):
    for raw in ("abc", "0", "-1", "nan", "inf"):
        monkeypatch.setenv("AGENT_HEALTH_INTERVAL", raw)
        assert health._env_interval() == 5.0
    monkeypatch.setenv("AGENT_HEALTH_INTERVAL", "2.5")
    assert health._env_interval() == 2.5
