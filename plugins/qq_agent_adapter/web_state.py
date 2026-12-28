"""Process-local mutable state shared by the web facade and feature modules.

Objects are created once and re-exported by ``web``.  Tests and callers mutate
them in place, so identity must be preserved (never copy these containers).
"""

from __future__ import annotations

from typing import Any

_history_cache: dict[str, Any] = {"at": 0.0, "value": None}
_group_stats_cache: dict[str, Any] = {
    "at": 0.0,
    "store": None,
    "key": None,
    "value": None,
}
_kb_stats_cache: dict[str, Any] = {"at": 0.0, "kb": None, "value": None}

_sessions: dict[str, dict[str, Any]] = {}
_login_fails: dict[str, list[int]] = {}
_login_lock_notified: set[str] = set()


def clear_login_lockouts() -> int:
    """清除全部源 IP 的 Web 登录失败/锁定计数，返回清除的 IP 桶数量。"""
    cleared = len(_login_fails)
    _login_fails.clear()
    _login_lock_notified.clear()
    return cleared


_used_confirms: dict[str, int] = {}
_confirm_bases: dict[str, tuple[int, str]] = {}

_backup_job: dict[str, Any] = {
    "running": False,
    "started_at": 0.0,
    "last": None,
    "last_error": None,
}
_download_tickets: dict[str, dict[str, Any]] = {}
_backup_verify_cache: dict[tuple[str, str, str], dict[str, Any]] = {}

_nebula_cache: dict[str, Any] = {"at": 0.0, "value": None}
