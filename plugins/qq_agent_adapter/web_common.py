"""Shared imports, guarded FastAPI types, and pure web helpers.

Kept separate so feature modules can be imported even when FastAPI is not
installed; ``mount_web`` remains the fail-closed installation point.
"""

from __future__ import annotations

import errno
import ipaddress
import logging
import os
from pathlib import Path

from agentcore.boolenv import env_bool
from plugins.qq_agent_adapter import config_write as cw

logger = logging.getLogger("plugins.qq_agent_adapter.web")

# 必须**模块级**导入：调用方使用 ``from __future__ import annotations``，
# FastAPI 靠模块全局解析 ``Request`` 等注解；函数内 import 会被当成 query 参数。
try:
    from fastapi import Depends, FastAPI, HTTPException, Query, Request
    from fastapi.responses import (
        FileResponse,
        HTMLResponse,
        JSONResponse,
        RedirectResponse,
    )
except Exception:  # pragma: no cover - 没有 fastapi 的部署
    Depends = FastAPI = HTTPException = Query = Request = None  # type: ignore[assignment]
    FileResponse = HTMLResponse = JSONResponse = RedirectResponse = None  # type: ignore[assignment]


def _write_enabled() -> bool:
    # 布尔 env 统一走 boolenv；认不出时告警一次后仍按**关**处理。
    return bool(_allow_cidrs()) and env_bool("AGENT_WEB_WRITE", False)


def _client_ip(request) -> str:
    return request.client.host if request.client else ""


def _trusted_proxies() -> list[str]:
    raw = (os.getenv("AGENT_WEB_TRUSTED_PROXIES") or "").strip()
    return [c.strip() for c in raw.split(",") if c.strip()]


def _is_trusted_peer(addr) -> bool:
    if addr.is_loopback:
        return True
    for cidr in _trusted_proxies():
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def _write_os_error(exc: OSError) -> HTTPException:
    if exc.errno in {errno.EROFS, errno.EACCES, errno.EPERM}:
        detail = (
            "write_failed_read_only_or_permission；检查 systemd ProtectSystem=strict 的"
            " ReadWritePaths 是否包含 .env/config.yaml，以及运行用户/文件属主"
        )
    else:
        detail = f"write_failed: {type(exc).__name__}: {exc}"
    return HTTPException(status_code=500, detail=detail)


def _env_value_or_none(key: str) -> str | None:
    """读 .env 某键当前值；文件缺失/读失败返回 None（展示层显示"未设置"）。"""
    try:
        return cw.parse_env_value(cw.read_env_text(cw.env_file_path()), key)
    except OSError:
        return None


def _web_token() -> str:
    return (os.getenv("AGENT_WEB_TOKEN") or "").strip()


def _allow_cidrs() -> list[str]:
    raw = (os.getenv("AGENT_WEB_ALLOW_CIDRS") or "").strip()
    return [c.strip() for c in raw.split(",") if c.strip()]


def _ip_allowed(host: str) -> bool:
    """未配置白名单 = 只靠 token；配置了则源 IP 必须在任一网段内。"""
    cidrs = _allow_cidrs()
    if not cidrs:
        return True
    if not host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    for c in cidrs:
        try:
            if addr in ipaddress.ip_network(c, strict=False):
                return True
        except ValueError:
            logger.warning("AGENT_WEB_ALLOW_CIDRS 含非法网段：%r", c)
    return False


def _boot_config() -> dict:
    """读启动配置（``AGENT_CONFIG`` 指向的文件，默认 config.yaml）。"""
    import yaml

    path = os.getenv("AGENT_CONFIG", "config.yaml")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _resolve_dir(raw: str) -> Path:
    """相对路径按 CWD 解析（与 bot 的 WorkingDirectory 一致），不 resolve symlink。"""
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p
