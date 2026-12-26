"""MCP server 配置：独立 0600 JSON，凭据只进运行时解析。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

CONFIG_FILE_ENV = "AGENT_MCP_CONFIG_FILE"
_DEFAULT_PATH = "data/state/mcp-servers.json"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_TRANSPORTS = {"http", "sse", "stdio"}
_MAX_HEADERS = 32
_MAX_HEADER_CHARS = 8192


class MCPConfigError(ValueError):
    """配置不合法；message 面向管理员，不含凭据。"""


@dataclass(frozen=True)
class MCPServerConfig:
    id: str
    name: str
    transport: str
    enabled: bool = True
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    token: str = ""
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    cwd: str = ""
    connect_timeout: float = 10.0
    read_timeout: float = 120.0
    reconnect_initial: float = 1.0
    reconnect_max: float = 60.0
    allowed_roots: tuple[str, ...] = ()
    sampling_enabled: bool = True
    elicitation_enabled: bool = True

    def public(self) -> dict[str, Any]:
        """可安全回显的配置视图；绝不包含 token/header 值。"""
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "endpoint_host": urlsplit(self.url).netloc if self.url else "",
            "header_names": sorted(self.headers),
            "token_set": bool(self.token),
            "command": self.command,
            "allowed_roots": list(self.allowed_roots),
            "sampling_enabled": self.sampling_enabled,
            "elicitation_enabled": self.elicitation_enabled,
        }

    def to_dict(self) -> dict[str, Any]:
        """完整配置（含凭据），仅供配置管理面读写磁盘时使用。"""
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "connect_timeout": self.connect_timeout,
            "read_timeout": self.read_timeout,
            "reconnect_initial": self.reconnect_initial,
            "reconnect_max": self.reconnect_max,
            "allowed_roots": list(self.allowed_roots),
            "sampling_enabled": self.sampling_enabled,
            "elicitation_enabled": self.elicitation_enabled,
        }
        if self.transport in {"http", "sse"}:
            data.update(url=self.url, headers=dict(self.headers), token=self.token)
        else:
            data.update(
                command=self.command,
                args=list(self.args),
                env=dict(self.env),
                cwd=self.cwd,
            )
        return data

    def revision(self) -> str:
        """完整配置的稳定摘要；供 Web 并发校验，不暴露凭据原文。"""
        text = json.dumps(
            self.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def admin_view(self) -> dict[str, Any]:
        """Web 管理面视图：端点可编辑，但凭据值仍只报是否已设置。"""
        return {
            "id": self.id,
            "revision": self.revision(),
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "endpoint": self.url,
            "header_names": sorted(self.headers),
            "token_set": bool(self.token),
            "command": self.command,
            "args": list(self.args),
            "env_names": sorted(self.env),
            "cwd": self.cwd,
            "connect_timeout": self.connect_timeout,
            "read_timeout": self.read_timeout,
            "reconnect_initial": self.reconnect_initial,
            "reconnect_max": self.reconnect_max,
            "allowed_roots": list(self.allowed_roots),
            "sampling_enabled": self.sampling_enabled,
            "elicitation_enabled": self.elicitation_enabled,
        }


@dataclass(frozen=True)
class MCPConfig:
    servers: tuple[MCPServerConfig, ...] = ()
    version: int = 1

    def by_id(self, server_id: str) -> MCPServerConfig | None:
        return next((s for s in self.servers if s.id == server_id), None)

    def enabled(self) -> tuple[MCPServerConfig, ...]:
        return tuple(s for s in self.servers if s.enabled)


def config_path() -> Path:
    return Path((os.getenv(CONFIG_FILE_ENV) or "").strip() or _DEFAULT_PATH)


def read_only_tools_from_env() -> tuple[tuple[str, str], ...]:
    """管理员显式免确认名单：``AGENT_MCP_READ_ONLY_TOOLS=server:tool,server:*``。

    远端 annotations 不参与授权；未配置时返回空集合（fail-closed）。
    非法条目忽略并告警，不让脏配置意外放行。
    """
    raw = os.getenv("AGENT_MCP_READ_ONLY_TOOLS") or ""
    out: set[tuple[str, str]] = set()
    for item in raw.split(","):
        server_id, sep, tool_name = item.strip().partition(":")
        if (
            not sep
            or not _ID_RE.fullmatch(server_id)
            or not tool_name
            or len(tool_name) > 128
        ):
            logger.warning("MCP read-only allowlist entry ignored (invalid format)")
            continue
        out.add((server_id, tool_name))
    return tuple(sorted(out))


def resolve_env_ref(value: str) -> str:
    """解析 ``env:NAME``；非引用原样返回。缺失变量返回空串（fail-closed）。"""
    text = (value or "").strip()
    if not text.startswith("env:"):
        return text
    name = text[4:].strip()
    if not name:
        return ""
    return (os.getenv(name) or "").strip()


def _string_map(value: Any, *, label: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise MCPConfigError(f"{label} 必须是对象")
    out: dict[str, str] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not key or len(key) > 256:
            raise MCPConfigError(f"{label} 键名非法")
        if not isinstance(raw, str):
            raise MCPConfigError(f"{label} 值必须是字符串")
        out[key] = raw
    return out


def _bool(value: Any, *, label: str, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise MCPConfigError(f"{label} 必须是布尔值")


def _number(
    value: Any, *, label: str, default: float, low: float, high: float
) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise MCPConfigError(f"{label} 必须是数字")
    result = float(value)
    if not low <= result <= high:
        raise MCPConfigError(f"{label} 超出允许范围")
    return result


def _server_from_dict(raw: Any, *, index: int) -> MCPServerConfig:
    if not isinstance(raw, dict):
        raise MCPConfigError(f"servers[{index}] 必须是对象")
    server_id = raw.get("id")
    if not isinstance(server_id, str) or not _ID_RE.fullmatch(server_id):
        raise MCPConfigError(f"servers[{index}].id 非法")
    name = raw.get("name") or server_id
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise MCPConfigError(f"servers[{index}].name 非法")
    transport = raw.get("transport", "http")
    if transport not in _TRANSPORTS:
        raise MCPConfigError(f"server {server_id}: transport 必须是 http/sse/stdio")

    url = raw.get("url") or ""
    if not isinstance(url, str):
        raise MCPConfigError(f"server {server_id}: url 必须是字符串")
    url = url.strip()
    if transport in {"http", "sse"}:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise MCPConfigError(f"server {server_id}: url 必须是 http/https")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise MCPConfigError(f"server {server_id}: url 不得包含凭据/查询串/片段")

    headers = _string_map(raw.get("headers"), label=f"server {server_id}.headers")
    if (
        len(headers) > _MAX_HEADERS
        or sum(len(k) + len(v) for k, v in headers.items()) > _MAX_HEADER_CHARS
    ):
        raise MCPConfigError(f"server {server_id}: headers 过大")
    token = raw.get("token") or ""
    if not isinstance(token, str):
        raise MCPConfigError(f"server {server_id}: token 必须是字符串")

    command = raw.get("command") or ""
    if not isinstance(command, str):
        raise MCPConfigError(f"server {server_id}: command 必须是字符串")
    args_raw = raw.get("args") or []
    if not isinstance(args_raw, list) or not all(isinstance(x, str) for x in args_raw):
        raise MCPConfigError(f"server {server_id}: args 必须是字符串数组")
    if transport == "stdio" and not command.strip():
        raise MCPConfigError(f"server {server_id}: stdio 需要 command")

    env = _string_map(raw.get("env"), label=f"server {server_id}.env")
    cwd = raw.get("cwd") or ""
    if not isinstance(cwd, str):
        raise MCPConfigError(f"server {server_id}: cwd 必须是字符串")
    roots_raw = raw.get("allowed_roots") or []
    if not isinstance(roots_raw, list) or not all(
        isinstance(x, str) for x in roots_raw
    ):
        raise MCPConfigError(f"server {server_id}: allowed_roots 必须是字符串数组")

    return MCPServerConfig(
        id=server_id,
        name=name.strip(),
        transport=transport,
        enabled=_bool(
            raw.get("enabled"), label=f"server {server_id}.enabled", default=True
        ),
        url=url,
        headers=headers,
        token=token.strip(),
        command=command.strip(),
        args=tuple(args_raw),
        env=env,
        cwd=cwd.strip(),
        connect_timeout=_number(
            raw.get("connect_timeout"),
            label=f"server {server_id}.connect_timeout",
            default=10.0,
            low=0.1,
            high=120.0,
        ),
        read_timeout=_number(
            raw.get("read_timeout"),
            label=f"server {server_id}.read_timeout",
            default=120.0,
            low=0.1,
            high=3600.0,
        ),
        reconnect_initial=_number(
            raw.get("reconnect_initial"),
            label=f"server {server_id}.reconnect_initial",
            default=1.0,
            low=0.1,
            high=60.0,
        ),
        reconnect_max=_number(
            raw.get("reconnect_max"),
            label=f"server {server_id}.reconnect_max",
            default=60.0,
            low=1.0,
            high=3600.0,
        ),
        allowed_roots=tuple(x.strip() for x in roots_raw if x.strip()),
        sampling_enabled=_bool(
            raw.get("sampling_enabled"),
            label=f"server {server_id}.sampling_enabled",
            default=True,
        ),
        elicitation_enabled=_bool(
            raw.get("elicitation_enabled"),
            label=f"server {server_id}.elicitation_enabled",
            default=True,
        ),
    )


def validate_server(raw: Any, *, index: int = 0) -> MCPServerConfig:
    """校验单个 server 配置（Web 写面复用同一 schema）。"""
    return _server_from_dict(raw, index=index)


def parse_config(data: Any) -> MCPConfig:
    if not isinstance(data, dict):
        raise MCPConfigError("配置顶层必须是对象")
    version = data.get("version", 1)
    if version != 1:
        raise MCPConfigError("不支持的 MCP 配置版本")
    raw_servers = data.get("servers")
    if not isinstance(raw_servers, list):
        raise MCPConfigError("servers 必须是数组")
    servers = tuple(
        _server_from_dict(raw, index=i) for i, raw in enumerate(raw_servers)
    )
    ids = [s.id for s in servers]
    if len(ids) != len(set(ids)):
        raise MCPConfigError("server id 不得重复")
    return MCPConfig(servers=servers, version=1)


def load_config(path: str | Path | None = None) -> MCPConfig:
    p = Path(path) if path is not None else config_path()
    if not p.exists():
        return MCPConfig()
    if p.is_symlink():
        raise MCPConfigError("MCP 配置文件不得是符号链接")
    try:
        os.chmod(p, 0o600)
    except OSError:
        logger.warning("MCP 配置 chmod 0600 失败", exc_info=True)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MCPConfigError("MCP 配置读取失败或不是合法 JSON") from exc
    return parse_config(data)


def save_config(config: MCPConfig, path: str | Path | None = None) -> None:
    """原子写 0600 JSON；只接受本模块解析过的配置对象。"""
    p = Path(path) if path is not None else config_path()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {
        "version": 1,
        "servers": [s.to_dict() for s in config.servers],
    }
    fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".part", dir=p.parent)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, p)
        os.chmod(p, 0o600)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
