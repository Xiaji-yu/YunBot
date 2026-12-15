"""Backup configuration, listing, job status, and download tickets."""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from agentcore.boolenv import env_bool
from plugins.qq_agent_adapter.web_common import (
    _boot_config,
    _resolve_dir,
    _write_enabled,
)
from plugins.qq_agent_adapter.web_state import _backup_job, _download_tickets

_DOWNLOAD_COOKIE = "agent_backup_dl"

_DOWNLOAD_TICKET_TTL = 90


def _prune_download_tickets(now: float | None = None) -> None:
    at = time.time() if now is None else now
    for key in [k for k, v in _download_tickets.items() if v["exp"] <= at]:
        del _download_tickets[key]


def _issue_download_ticket(name: str, source_ip: str) -> str:
    _prune_download_tickets()
    ticket = secrets.token_urlsafe(32)
    _download_tickets[ticket] = {
        "name": name,
        "exp": time.time() + _DOWNLOAD_TICKET_TTL,
        "ip": source_ip,
    }
    return ticket


def _consume_download_ticket(ticket: str, source_ip: str) -> str | None:
    """一次性消费票据：过期/伪造/换 IP 都返回 None；拿不到就重新走确认。"""
    _prune_download_tickets()
    item = _download_tickets.pop(ticket, None)
    if not item:
        return None
    if item.get("ip") != source_ip:
        # 严格相等：一空一非空即拒（fail-closed，REVIEW L2）。双侧同空（签发与消费
        # 都拿不到 client 地址）仍相等放行——那是「双方都没有 IP 信息」，不是绕过。
        return None
    return str(item.get("name") or "")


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
                "has_sha256": Path(f"{p}.sha256").is_file(),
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
