"""Backup configuration, listing, job status, and download tickets."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import time
from pathlib import Path
from typing import Any

from agentcore.boolenv import env_bool
from plugins.qq_agent_adapter.web_common import (
    _boot_config,
    _resolve_dir,
    _write_enabled,
)
from plugins.qq_agent_adapter.web_state import (
    _backup_job,
    _backup_verify_cache,
    _download_tickets,
)

_DOWNLOAD_COOKIE = "agent_backup_dl"

_DOWNLOAD_TICKET_TTL = 90
_DOWNLOAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_VERIFY_CACHE_MAX = 128


def _prune_download_tickets(now: float | None = None) -> None:
    at = time.time() if now is None else now
    for key in [k for k, v in _download_tickets.items() if v["exp"] <= at]:
        del _download_tickets[key]


def _download_cookie_name(download_id: str) -> str:
    return f"{_DOWNLOAD_COOKIE}_{download_id}"


def _valid_download_id(download_id: str) -> bool:
    return bool(_DOWNLOAD_ID_RE.fullmatch(download_id))


def _issue_download_ticket(
    name: str,
    source_ip: str,
    *,
    file_identity: str | None = None,
    config_identity: str | None = None,
) -> str:
    _prune_download_tickets()
    ticket = secrets.token_urlsafe(32)
    download_id = secrets.token_urlsafe(12)
    _download_tickets[ticket] = {
        "id": download_id,
        "name": name,
        "exp": time.time() + _DOWNLOAD_TICKET_TTL,
        "ip": source_ip,
        "file_identity": file_identity,
        "config_identity": config_identity,
    }
    return ticket


def _download_ticket_id(ticket: str) -> str:
    return str(_download_tickets.get(ticket, {}).get("id") or "")


def _take_download_ticket(
    ticket: str,
    source_ip: str,
    download_id: str | None = None,
) -> dict[str, Any] | None:
    """一次性消费票据：过期/伪造/换 IP/换 download_id 都返回 None。

    L12：必须先校验 download_id/IP 再 pop——否则错误搭配的请求会消耗掉
    另一张仍有效的票据（多标签页下载相互踩踏）。
    """
    _prune_download_tickets()
    item = _download_tickets.get(ticket)
    if not item:
        return None
    if item.get("exp", 0) <= time.time():
        _download_tickets.pop(ticket, None)
        return None
    if download_id is not None and item.get("id") != download_id:
        return None
    if item.get("ip") != source_ip:
        # 严格相等：一空一非空即拒（fail-closed，REVIEW L2）。双侧同空（签发与消费
        # 都拿不到 client 地址）仍相等放行——那是「双方都没有 IP 信息」，不是绕过。
        return None
    _download_tickets.pop(ticket, None)
    return item


def _consume_download_ticket(
    ticket: str,
    source_ip: str,
    download_id: str | None = None,
) -> str | None:
    """兼容直接调用方：消费成功后只返回文件名。"""
    item = _take_download_ticket(ticket, source_ip, download_id)
    return str(item.get("name") or "") if item else None


def _backup_settings() -> dict:
    """备份配置口径与 ``__init__.py`` 启动路径一致：env > config.yaml > 默认。"""
    cfg: dict[str, Any] = {}
    try:
        cfg = _boot_config().get("backup") or {}
    except Exception:
        cfg = {}

    def _int(raw: Any, default: int) -> int:
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return default

    enabled = env_bool("AGENT_BACKUP_ENABLED", True)
    return {
        "enabled": enabled,
        "dir": os.getenv("AGENT_BACKUP_DIR") or cfg.get("dir") or "data/backups",
        "keep": _int(os.getenv("AGENT_BACKUP_KEEP") or cfg.get("keep"), 7),
        "mirror_dir": os.getenv("AGENT_BACKUP_MIRROR_DIR")
        or cfg.get("mirror_dir")
        or "",
    }


def _is_regular_file(path: str | Path) -> bool:
    """lstat 判定普通文件（M51：不跟随符号链接）。"""
    try:
        return stat.S_ISREG(Path(path).lstat().st_mode)
    except OSError:
        return False


def _backup_items(directory: Path) -> list[dict]:
    from agentcore.backup import list_backups

    now = time.time()
    out = []
    for it in list_backups(directory):
        p = Path(it["path"])
        out.append(
            {
                "name": it["name"],
                "bytes": it["bytes"],
                "mtime": it["mtime"],
                "kind": it["kind"],
                "age_h": max(0, int((now - it["mtime"]) / 3600)),
                "has_sha256": _is_regular_file(f"{p}.sha256"),
            }
        )
    return out


def _find_backup(directory: Path, name: str) -> Path | None:
    """只认 ``list_backups`` 里精确存在的文件名：``../``、绝对路径、sidecar 全部进不来。"""
    if not name or Path(name).name != name:
        return None
    from agentcore.backup import list_backups

    for it in list_backups(directory):
        if it["name"] == name:
            return Path(it["path"])
    return None


def _backup_config_identity(cfg: dict[str, Any]) -> str:
    """Fingerprint the effective backup configuration used by an action."""
    raw = json.dumps(
        {
            "enabled": bool(cfg.get("enabled")),
            "dir": str(cfg.get("dir") or ""),
            "keep": int(cfg.get("keep") or 0),
            "mirror_dir": str(cfg.get("mirror_dir") or ""),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _backup_file_identity(path: str | Path) -> str:
    """内容绑定的文件身份（M52）：安全打开 + fstat + 全量 SHA-256。

    不再把 st_ctime 当跨平台内容变更时间（Windows 上是创建时间）；同大小
    原地改写并恢复 mtime 仍会改变摘要。同时拒绝符号链接/非普通文件。
    """
    from agentcore.backup import db_backup

    return db_backup.file_identity(path)


def _backup_file_identity_fd(fd: int, st: os.stat_result | None = None) -> str:
    from agentcore.backup import db_backup

    return db_backup.file_identity_from_fd(fd, st)


def _backup_sidecar_identity(path: str | Path) -> str:
    try:
        return _backup_file_identity(f"{path}.sha256")
    except OSError:
        return "missing"


def _backup_verify_key(path: str | Path) -> tuple[str, str, str]:
    p = Path(path)
    return (
        str(p.absolute()),
        _backup_file_identity(p),
        _backup_sidecar_identity(p),
    )


def _backup_confirmation_value(cfg: dict[str, Any], path: str | Path) -> str:
    """Bind a confirmation to both configuration and target file identity."""
    return json.dumps(
        {
            "config": _backup_config_identity(cfg),
            "file": _backup_file_identity(path),
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _backup_run_confirmation_value(cfg: dict[str, Any], db_url: str) -> str:
    """Bind a manual run to its effective settings without retaining the DSN."""
    database = hashlib.sha256(db_url.encode("utf-8")).hexdigest() if db_url else None
    return json.dumps(
        {
            "config": _backup_config_identity(cfg),
            "database": database,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


class BackupChangedError(RuntimeError):
    """The verified file changed while it was being read."""


def _verify_backup_cached(path: str | Path) -> dict[str, Any]:
    """Cache verification by file + sidecar identity, never by filename alone."""
    key = _backup_verify_key(path)
    cached = _backup_verify_cache.get(key)
    if cached is not None:
        return dict(cached)

    from agentcore.backup import verify_backup

    result = verify_backup(path)
    try:
        changed = _backup_verify_key(path) != key
    except OSError as e:
        raise BackupChangedError from e
    if changed:
        raise BackupChangedError
    if result.get("status") != "unreadable":
        _backup_verify_cache[key] = dict(result)
        while len(_backup_verify_cache) > _VERIFY_CACHE_MAX:
            _backup_verify_cache.pop(next(iter(_backup_verify_cache)))
    return result


def _backup_job_payload() -> dict:
    job = dict(_backup_job)
    job.pop("_task", None)  # Task 不可 JSON 序列化，只为防 GC 持有
    last = job.get("last")
    if isinstance(last, dict):
        job["last"] = {
            k: v for k, v in last.items() if k not in {"path", "mirror_path"}
        }
    return job


async def build_backup() -> dict:
    """备份视图数据（只读）。取不到就置 null + errors，不猜、不补零。"""
    out: dict[str, Any] = {
        "generated_at": time.time(),
        "write_enabled": _write_enabled(),
        "errors": [],
        "job": _backup_job_payload(),
    }
    cfg = _backup_settings()
    out.update(
        {
            "enabled": cfg["enabled"],
            "dir": cfg["dir"],
            "keep": cfg["keep"],
            "mirror_dir": cfg["mirror_dir"],
        }
    )
    directory = _resolve_dir(cfg["dir"])
    try:
        items = _backup_items(directory)
        out["items"] = items
        out["latest"] = items[0] if items else None
        out["totals"] = {
            "count": len(items),
            "bytes": sum(i["bytes"] for i in items),
        }
        try:
            usage = shutil.disk_usage(
                directory if directory.exists() else directory.parent
            )
            out["disk"] = {
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
            }
        except OSError as e:
            out["disk"] = None
            out["errors"].append(f"disk: {type(e).__name__}")
    except Exception as e:
        out["items"] = None
        out["latest"] = None
        out["totals"] = None
        out["errors"].append(f"backups: {type(e).__name__}")
    mirror = cfg["mirror_dir"]
    # NAS/异地挂载掉线时 stat 可能卡住：只做一次 is_dir 且限时 1s，不递归列文件。
    readable = False
    if mirror:
        try:
            readable = await asyncio.wait_for(
                asyncio.to_thread(_resolve_dir(mirror).is_dir), timeout=1.0
            )
        except (TimeoutError, OSError):
            readable = False
    out["mirror"] = {
        "configured": bool(mirror),
        "dir": mirror,
        "readable": readable,
    }
    return out
