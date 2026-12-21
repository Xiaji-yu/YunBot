"""scripts/update_runner.py 的 check-only 影子模式回归。"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "update_runner", ROOT / "scripts" / "update_runner.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


runner = _load_runner()


class _Lock:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def _git(prev: str = "prev", target: str = "target", diff: str = ""):
    def fake(*args: str):
        if args[:2] == ("rev-parse", "HEAD"):
            return SimpleNamespace(returncode=0, stdout=prev + "\n", stderr="")
        if args[0] == "fetch":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[:2] == ("rev-parse", "origin/main"):
            return SimpleNamespace(returncode=0, stdout=target + "\n", stderr="")
        if args[0] == "diff":
            return SimpleNamespace(returncode=0, stdout=diff, stderr="")
        raise AssertionError(args)

    return fake


@pytest.fixture
def state_paths(tmp_path, monkeypatch):
    state = tmp_path / "update-runner.json"
    notice = tmp_path / "update-runner-notice.json"
    monkeypatch.setattr(runner, "STATE_FILE", state)
    monkeypatch.setattr(runner, "NOTICE_FILE", notice)
    monkeypatch.setattr(runner.su, "UPDATE_STATE", tmp_path / "update.json")
    return state, notice


def test_up_to_date_does_not_notify(state_paths, monkeypatch):
    state, notice = state_paths
    lock = _Lock()
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: lock)
    monkeypatch.setattr(runner.su, "git", _git(prev="same", target="same"))
    monkeypatch.setattr(runner.su, "preflight", lambda: (True, "ok"))

    payload = runner.execute()

    assert payload["status"] == "up_to_date"
    assert payload["mode"] == "check_only"
    assert json.loads(state.read_text())["status"] == "up_to_date"
    assert not notice.exists()
    assert not runner.su.UPDATE_STATE.exists()
    assert lock.closed


def test_update_available_writes_private_state_and_notice(state_paths, monkeypatch):
    state, notice = state_paths
    lock = _Lock()
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: lock)
    monkeypatch.setattr(runner.su, "git", _git())
    monkeypatch.setattr(runner.su, "preflight", lambda: (True, "ok"))
    monkeypatch.setattr(runner.su, "ci_checks_passed", lambda sha: (True, "ok"))
    monkeypatch.setattr(runner.su, "dirty_paths", lambda: [])
    monkeypatch.setattr(runner.su, "_schema_versions", lambda: ("0001",))

    payload = runner.execute()

    assert payload["status"] == "update_available"
    assert payload["target_sha"] == "target"
    assert stat.S_IMODE(os.stat(state).st_mode) == 0o600
    assert json.loads(notice.read_text())["status"] == "update_available"
    assert not runner.su.UPDATE_STATE.exists()
    assert lock.closed


def test_ci_failure_is_reported_without_applying(state_paths, monkeypatch):
    state, notice = state_paths
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: _Lock())
    monkeypatch.setattr(runner.su, "git", _git())
    monkeypatch.setattr(runner.su, "preflight", lambda: (True, "ok"))
    monkeypatch.setattr(runner.su, "ci_checks_passed", lambda sha: (False, "CI 未过"))

    payload = runner.execute()

    assert payload["status"] == "ci_failed"
    assert "CI" in payload["reason"]
    assert json.loads(notice.read_text())["status"] == "ci_failed"


def test_migration_change_requires_manual_review(state_paths, monkeypatch):
    state, notice = state_paths
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: _Lock())
    monkeypatch.setattr(
        runner.su,
        "git",
        _git(diff="agentcore/memory/migrations/0002_add.sql\n"),
    )
    monkeypatch.setattr(runner.su, "preflight", lambda: (True, "ok"))
    monkeypatch.setattr(runner.su, "ci_checks_passed", lambda sha: (True, "ok"))
    monkeypatch.setattr(runner.su, "dirty_paths", lambda: [])

    payload = runner.execute()

    assert payload["status"] == "migration_required"
    assert payload["migration_changes"] == ["agentcore/memory/migrations/0002_add.sql"]


def test_migration_diff_failure_is_failed_not_required(state_paths, monkeypatch):
    """L9：无法比较不等于有 migration，不能误导运维去评估不存在的变更。"""
    state, notice = state_paths
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: _Lock())
    monkeypatch.setattr(runner.su, "git", _git())

    def fake_git(*args):
        if args[0] == "diff":
            return SimpleNamespace(returncode=1, stdout="", stderr="bad object")
        return _git()(*args)

    monkeypatch.setattr(runner.su, "git", fake_git)
    monkeypatch.setattr(runner.su, "preflight", lambda: (True, "ok"))
    monkeypatch.setattr(runner.su, "ci_checks_passed", lambda sha: (True, "ok"))
    monkeypatch.setattr(runner.su, "dirty_paths", lambda: [])

    payload = runner.execute()

    assert payload["status"] == "failed"
    assert payload["migration_comparable"] is False
    assert "无法比较" in payload["reason"]
    assert json.loads(notice.read_text())["status"] == "failed"


def test_dirty_preflight_is_classified(state_paths, monkeypatch):
    state, notice = state_paths
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: _Lock())
    monkeypatch.setattr(
        runner.su,
        "preflight",
        lambda: (False, "工作树有改动（只允许 data/ 与人格目录）"),
    )

    payload = runner.execute()

    assert payload["status"] == "dirty"
    assert json.loads(notice.read_text())["status"] == "dirty"


def test_busy_update_lock_skips_without_notice(state_paths, monkeypatch):
    state, notice = state_paths
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: None)

    payload = runner.execute()

    assert payload["status"] == "skipped"
    assert "锁" in payload["reason"]
    assert not notice.exists()


def test_skipped_preserves_existing_notice(state_paths, monkeypatch):
    """L10：锁占用是未检查，不是检查通过，不能清空上一轮告警。"""
    state, notice = state_paths
    old = {"status": "ci_failed", "reason": "旧失败", "checked_at": 1.0}
    notice.write_text(json.dumps(old), encoding="utf-8")
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: None)

    payload = runner.execute()

    assert payload["status"] == "skipped"
    assert json.loads(notice.read_text()) == old
    assert json.loads(state.read_text())["status"] == "skipped"


def test_fetch_failure_is_failed(state_paths, monkeypatch):
    state, notice = state_paths
    monkeypatch.setattr(runner.su, "acquire_lock", lambda: _Lock())
    monkeypatch.setattr(runner.su, "preflight", lambda: (True, "ok"))

    def fake_git(*args):
        if args[0] == "fetch":
            return SimpleNamespace(returncode=1, stdout="", stderr="network down")
        return _git()(*args)

    monkeypatch.setattr(runner.su, "git", fake_git)

    payload = runner.execute()

    assert payload["status"] == "failed"
    assert "network down" in payload["reason"]


def test_systemd_units_are_check_only_and_off_peak():
    service = (
        ROOT / "scripts" / "systemd" / "yunbot-update-runner.service"
    ).read_text()
    timer = (ROOT / "scripts" / "systemd" / "yunbot-update-runner.timer").read_text()

    assert "Type=oneshot" in service
    assert "Environment=AGENT_UPDATE_OK=1" in service, (
        "M1：runner 与 bot 不共享 unit Environment，不注入生产方式标记会永远 refused"
    )
    assert "EnvironmentFile=" in service
    assert "WorkingDirectory=" in service
    assert "update_runner.py" in service
    assert "OnCalendar=*-*-* 04:20:00" in timer
    assert "Persistent=true" in timer
    assert "RandomizedDelaySec=300" in timer
