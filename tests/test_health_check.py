"""scripts/health_check.py：心跳新鲜度、身份与组件判据。"""

from __future__ import annotations

import asyncio
import json
import os

import pytest

from scripts import health_check


def _write_pair(
    tmp_path, *, heartbeat=100.0, health_sha="a" * 12, boot_sha=None, **overrides
):
    health = {
        "schema": 1,
        "pid": os.getpid(),
        "sha": health_sha,
        "branch": "main",
        "version": "0",
        "started_at": 90.0,
        "heartbeat_at": heartbeat,
        "onebot": True,
        "web": None,
        "db": True,
        "scheduler": True,
        "shutting_down": False,
        "errors": [],
        "healthy": True,
    }
    health.update(overrides)
    hp = tmp_path / "health.json"
    bp = tmp_path / "boot.json"
    hp.write_text(json.dumps(health), encoding="utf-8")
    bp.write_text(
        json.dumps({"pid": os.getpid(), "sha": boot_sha or health_sha}),
        encoding="utf-8",
    )
    return hp, bp


@pytest.fixture
def state_paths(tmp_path, monkeypatch):
    hp, bp = _write_pair(tmp_path)
    monkeypatch.setattr(health_check, "HEALTH_PATH", hp)
    monkeypatch.setattr(health_check, "BOOT_PATH", bp)
    monkeypatch.setattr(health_check, "_pid_runs_this_checkout", lambda _pid: True)
    return hp, bp


def test_valid_heartbeat_passes(state_paths):
    ok, result = health_check.validate(now=110.0, max_age=15.0)
    assert ok is True
    assert result["ok"] is True
    assert result["heartbeat_age"] == 10.0
    assert result["reasons"] == []


def test_expected_sha_must_match_health_and_boot(state_paths, tmp_path):
    hp, bp = _write_pair(tmp_path, health_sha="a" * 12, boot_sha="b" * 12)
    ok, result = health_check.validate(expected_sha="c" * 20, now=110.0)
    assert ok is False
    assert any(r.startswith("sha:") for r in result["reasons"])


def test_stale_heartbeat_fails(state_paths):
    ok, result = health_check.validate(now=200.0, max_age=15.0)
    assert ok is False
    assert any(r.startswith("heartbeat:") for r in result["reasons"])


@pytest.mark.parametrize(
    ("overrides", "prefix"),
    [
        ({"shutting_down": True}, "shutting_down:"),
        ({"healthy": False}, "healthy:"),
        ({"onebot": False}, "onebot:"),
        ({"scheduler": False}, "scheduler:"),
        ({"web": False}, "web:"),
        ({"db": False}, "db:"),
        ({"errors": ["db: down"]}, "errors:"),
    ],
)
def test_component_failure_fails(state_paths, overrides, prefix):
    hp, _ = state_paths
    data = json.loads(hp.read_text(encoding="utf-8"))
    data.update(overrides)
    hp.write_text(json.dumps(data), encoding="utf-8")
    ok, result = health_check.validate(now=110.0)
    assert ok is False
    assert any(r.startswith(prefix) for r in result["reasons"])


def test_missing_heartbeat_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(health_check, "HEALTH_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(health_check, "BOOT_PATH", tmp_path / "missing-boot.json")
    monkeypatch.setattr(health_check, "_pid_runs_this_checkout", lambda _pid: True)
    ok, result = health_check.validate(now=110.0)
    assert ok is False
    assert result["reasons"]


def test_max_age_env_rejects_invalid_values(monkeypatch):
    for raw in ("abc", "0", "-1", "nan", "inf"):
        monkeypatch.setenv("AGENT_HEALTH_MAX_AGE", raw)
        assert health_check._max_age() == 15.0
    monkeypatch.setenv("AGENT_HEALTH_MAX_AGE", "7.5")
    assert health_check._max_age() == 7.5


@pytest.mark.asyncio
async def test_independent_db_query_hang_has_total_timeout(monkeypatch):
    """M7：独立探测的连接+查询必须有总超时，不能永久卡住健康检查。"""
    import sys

    class HangingConnection:
        async def fetchval(self, _sql):
            await asyncio.sleep(10)

        async def close(self):
            return None

    class FakeAsyncpg:
        @staticmethod
        async def connect(url, timeout=None):
            await asyncio.sleep(10)
            return HangingConnection()

    monkeypatch.setenv("DATABASE_URL", "postgresql://unused/db")
    monkeypatch.setattr(health_check, "_DB_PROBE_TIMEOUT", 0.02, raising=False)
    monkeypatch.setitem(sys.modules, "asyncpg", FakeAsyncpg)
    ok, error = await asyncio.wait_for(health_check._db_ok(), timeout=0.5)
    assert ok is False
    assert error is not None and error.startswith("db:")


def test_main_independent_db_failure_returns_nonzero(state_paths, monkeypatch, capsys):
    async def db_fail():
        return False, "db: refused"

    monkeypatch.setattr(health_check, "_db_ok", db_fail)
    # main() 正常会从部署目录加载 .env；测试进程必须隔离，避免污染后续用例。
    monkeypatch.setattr(health_check, "load_dotenv", lambda *args, **kwargs: False)
    code = asyncio.run(health_check.main([]))
    out = json.loads(capsys.readouterr().out)
    assert code == 1
    assert out["ok"] is False
    assert out["independent_db"] is False
    assert "db: refused" in out["reasons"]
