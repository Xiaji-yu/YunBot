"""MCP server 配置：独立 0600 JSON，凭据只进运行时解析。"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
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
_REVISION_KEY_ENV = "AGENT_MCP_REVISION_KEY"
_REVISION_KEY: bytes | None = None

SENSITIVE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "apikey",
        "cookie",
        "set-cookie",
        "x-auth-token",
        "x-access-token",
        "x-session-token",
        "x-secret-key",
        "x-amz-security-token",
        "x-amz-signature",
        "x-goog-api-key",
        "x-api-token",
        "x-token",
        "x-auth",
        "x-access-key",
        "x-key",
        "x-signature",
        "x-functions-key",
        "x-csrf-token",
        "x-xsrf-token",
        "authentication",
    }
)
_SENSITIVE_HEADER_SUFFIXES = (
    "token",
    "secret",
    "password",
    "passwd",
    "apikey",
    "authorization",
    "cookie",
    "auth",
    "key",
    "signature",
    "credential",
)


def is_sensitive_header(name: str) -> bool:
    """敏感 header 判定：前后端共用同一集合与规范化后缀规则。"""
    lowered = str(name or "").lower()
    normalized = re.sub(r"[^a-z0-9]", "", lowered)
    return lowered in SENSITIVE_HEADER_NAMES or normalized.endswith(
        _SENSITIVE_HEADER_SUFFIXES
    )


def _revision_key() -> bytes:
    """revision HMAC 密钥：只存在服务端进程内，或显式部署注入。"""
    override = (os.getenv(_REVISION_KEY_ENV) or "").strip()
    if override:
        return override.encode("utf-8")
    global _REVISION_KEY
    if _REVISION_KEY is None:
        _REVISION_KEY = secrets.token_bytes(32)
    return _REVISION_KEY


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
        """完整配置的服务端 keyed HMAC；供并发校验，不泄露/不可离线猜凭据。"""
        payload = {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "url": self.url,
            "headers": dict(self.headers),
            "token": self.token,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "cwd": self.cwd,
            "connect_timeout": self.connect_timeout,
            "read_timeout": self.read_timeout,
            "reconnect_initial": self.reconnect_initial,
            "reconnect_max": self.reconnect_max,
            "allowed_roots": list(self.allowed_roots),
            "sampling_enabled": self.sampling_enabled,
            "elicitation_enabled": self.elicitation_enabled,
        }
        text = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hmac.new(
            _revision_key(), text.encode("utf-8"), hashlib.sha256
        ).hexdigest()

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


def _server_from_dict(
    raw: Any, *, index: int, normalize_transport: bool = True
) -> MCPServerConfig:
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

    url_value = raw.get("url")
    if url_value is None or (isinstance(url_value, str) and not url_value.strip()):
        endpoint_value = raw.get("endpoint")
        if endpoint_value is not None:
            url_value = endpoint_value
        elif url_value is None:
            url_value = ""
    if not isinstance(url_value, str):
        raise MCPConfigError(f"server {server_id}: url 必须是字符串")
    url = url_value.strip()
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

    if normalize_transport:
        if transport in {"http", "sse"}:
            # HTTP/SSE 只保留当前 transport 字段；stdio-only 字段不合并、不落盘。
            command = ""
            args_tuple: tuple[str, ...] = ()
            env = {}
            cwd = ""
        else:
            # stdio 只保留当前 transport 字段；HTTP-only 凭据不合并、不回显。
            url = ""
            headers = {}
            token = ""
            args_tuple = tuple(args_raw)
    else:
        args_tuple = tuple(args_raw)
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
        args=args_tuple,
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


def endpoint_change_missing_credentials(
    existing: MCPServerConfig | None,
    *,
    target_transport: str,
    target_url: str,
    token_supplied: str | None = None,
    headers_supplied: dict[str, Any] | None = None,
    env_supplied: dict[str, Any] | None = None,
    clear_token: bool = False,
    clear_headers: bool = False,
    clear_env: bool = False,
) -> list[str]:
    """换 HTTP/SSE 端点时逐通道核对旧非空凭据是否被显式重填或清除。

    Web 与聊天内配置共用同一判据：token、**所有旧非空 header**、env 都必须
    分别提供非空新值或显式 clear_*，避免旧 secret 被静默发往新端点。
    返回缺失通道描述（不含任何凭据值），空列表 = 通过。
    """
    if existing is None:
        return []
    if target_transport not in {"http", "sse"}:
        return []
    if not target_url or target_url == existing.url:
        return []
    missing: list[str] = []
    if str(existing.token or "").strip() and not clear_token:
        if not (token_supplied or "").strip():
            missing.append("token")
    old_headers = [
        str(key) for key, value in existing.headers.items() if str(value or "").strip()
    ]
    if old_headers and not clear_headers:
        supplied = {
            str(key).lower(): value for key, value in (headers_supplied or {}).items()
        }
        for key in old_headers:
            value = supplied.get(key.lower())
            if not isinstance(value, str) or not value.strip():
                missing.append(f"header:{key}")
    old_env = [
        str(key) for key, value in existing.env.items() if str(value or "").strip()
    ]
    if old_env and not clear_env:
        supplied_env = env_supplied if isinstance(env_supplied, dict) else {}
        for key in old_env:
            value = supplied_env.get(key)
            if not isinstance(value, str) or not value.strip():
                missing.append(f"env:{key}")
    return missing


def parse_config(data: Any, *, normalize_transport: bool = True) -> MCPConfig:
    if not isinstance(data, dict):
        raise MCPConfigError("配置顶层必须是对象")
    version = data.get("version", 1)
    if version != 1:
        raise MCPConfigError("不支持的 MCP 配置版本")
    raw_servers = data.get("servers")
    if not isinstance(raw_servers, list):
        raise MCPConfigError("servers 必须是数组")
    servers = tuple(
        _server_from_dict(raw, index=i, normalize_transport=normalize_transport)
        for i, raw in enumerate(raw_servers)
    )
    ids = [s.id for s in servers]
    if len(ids) != len(set(ids)):
        raise MCPConfigError("server id 不得重复")
    return MCPConfig(servers=servers, version=1)


def load_config(path: str | Path | None = None) -> MCPConfig:
    p = Path(path) if path is not None else config_path()
    # 先检查 symlink 再看 exists：悬空 symlink 的 exists() 为 False，不能被当成缺失配置。
    if p.is_symlink():
        raise MCPConfigError("MCP 配置文件不得是符号链接")
    if not p.exists():
        return MCPConfig()
    try:
        os.chmod(p, 0o600)
    except OSError:
        logger.warning("MCP 配置 chmod 0600 失败", exc_info=True)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd: int | None = None
    try:
        fd = os.open(p, flags)
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = None
            data = json.load(fh)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        raise MCPConfigError("MCP 配置读取失败或不是合法 JSON") from exc
    # 读取阶段保留旧文件里的历史字段供管理面提示/端点护栏检查；
    # 真正写入/预览经由 validate_server 按目标 transport 归一化。
    return parse_config(data, normalize_transport=False)


def _chmod_fd_0600(fd: int, path: Path) -> None:
    fchmod = getattr(os, "fchmod", None)
    try:
        if fchmod is not None:
            fchmod(fd, 0o600)
        else:
            os.chmod(path, 0o600)
    except (AttributeError, NotImplementedError, OSError):
        try:
            os.chmod(path, 0o600)
        except OSError:
            logger.warning("MCP 配置 chmod 0600 失败", exc_info=True)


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
    fh = None
    fd_open = True
    try:
        _chmod_fd_0600(fd, tmp)
        fh = os.fdopen(fd, "w", encoding="utf-8")
        fd_open = False
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
        fh.close()
        fh = None
        os.replace(tmp, p)
        try:
            os.chmod(p, 0o600)
        except OSError:
            logger.warning("MCP 配置 chmod 0600 失败", exc_info=True)
    except Exception:
        # 异常路径先关闭 fd/fh，再 unlink；Windows 上打开句柄未关时 unlink 会失败。
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
        elif fd_open:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
