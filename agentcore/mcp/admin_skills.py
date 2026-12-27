"""MCP 配置管理技能：聊天内受控增删改查 server（仅超管私聊）。"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from agentcore.diagnostics import record
from agentcore.mcp.config import (
    MCPConfig,
    MCPConfigError,
    endpoint_change_missing_credentials,
    load_config,
    parse_config,
    save_config,
)
from agentcore.mcp.confirm import PendingExistsError
from agentcore.skills.web_fetch import url_rejection_reason
from agentcore.workspace.utils import is_superuser

if TYPE_CHECKING:
    from agentcore.mcp.manager import MCPManager

logger = logging.getLogger(__name__)

_WRITE_PERMISSIONS = {"http", "sse"}


class _PreparedServer(dict):
    """带 offer 时磁盘快照的 server dict；键仍是纯配置，不污染落盘 schema。"""

    base_exists: bool
    base_rev: str | None


class MCPConfigChangedError(MCPConfigError):
    """确认期间磁盘配置已变化，拒绝用旧快照覆盖。"""


def _denied(user_id: str) -> str | None:
    if user_id.startswith("cron:"):
        return "MCP 配置技能在无人值守轮次中不可用。"
    if not is_superuser(user_id):
        return "无权限：仅超级管理员可管理 MCP 配置。"
    return None


def _chat_key(user_id: str, group_id: str | None) -> str:
    return f"g:{group_id}:{user_id}" if group_id else f"p:{user_id}"


def _server_summary(server_id: str, raw: dict[str, Any]) -> str:
    transport = str(raw.get("transport") or "http")
    if transport in {"http", "sse"}:
        target = str(raw.get("url") or "")
        token = "已设置" if raw.get("token") else "未设置"
        headers = ", ".join(sorted((raw.get("headers") or {}).keys())) or "无"
        return (
            f"Server: {server_id}\n"
            f"Transport: {transport}\n"
            f"URL: {target}\n"
            f"Token: {token}\n"
            f"Headers: {headers}"
        )
    return f"Server: {server_id}\nTransport: {transport}"


def _confirmation(summary: str) -> str:
    return f"待确认 MCP 配置变更\n{summary}\n\n回复“确认”执行，回复“取消”放弃。"


def _load_current() -> MCPConfig:
    return load_config()


def _raw_servers(config: MCPConfig) -> list[dict[str, Any]]:
    return [s.to_dict() for s in config.servers]


def _find_index(servers: list[dict[str, Any]], server_id: str) -> int | None:
    for index, raw in enumerate(servers):
        if raw.get("id") == server_id:
            return index
    return None


def _prepare_save_with_base(
    server_id: str,
    *,
    url: str | None,
    transport: str | None,
    name: str | None,
    token: str | None,
    headers: dict[str, str] | None,
    enabled: bool | None,
) -> tuple[dict[str, Any], MCPConfig, Any]:
    current = _load_current()
    existing = current.by_id(server_id)
    if existing is not None and existing.transport == "stdio":
        raise MCPConfigError("聊天内不支持编辑 stdio server；请通过 SSH 修改配置")
    if transport is not None and transport not in _WRITE_PERMISSIONS:
        raise MCPConfigError("聊天内仅支持 http / sse transport")

    raw: dict[str, Any] = (
        existing.to_dict() if existing is not None else {"id": server_id}
    )
    if transport is not None:
        raw["transport"] = transport
    elif existing is None:
        raw["transport"] = "http"
    if name is not None:
        raw["name"] = name
    if url is not None:
        raw["url"] = url.strip()
    if not str(raw.get("url") or "").strip():
        raise MCPConfigError("新增 server 必须提供 url")
    if token is not None:
        raw["token"] = token
    if headers is not None:
        raw["headers"] = dict(headers)
    if enabled is not None:
        raw["enabled"] = enabled

    target_transport = str(raw.get("transport") or "http")
    missing = endpoint_change_missing_credentials(
        existing,
        target_transport=target_transport,
        target_url=str(raw.get("url") or "").strip(),
        token_supplied=token,
        headers_supplied=headers,
        clear_token=token is not None and not token.strip(),
        clear_headers=headers is not None and len(headers) == 0,
    )
    if missing:
        raise MCPConfigError(
            "更换端点时必须重新填写或清除旧凭据，避免旧 secret 发往新端点："
            + "、".join(missing)
        )

    servers = _raw_servers(current)
    index = _find_index(servers, server_id)
    if index is None:
        servers.append(raw)
    else:
        servers[index] = raw
    cfg = parse_config({"version": 1, "servers": servers})
    prepared = _PreparedServer(raw)
    prepared.base_exists = existing is not None
    prepared.base_rev = existing.revision() if existing is not None else None
    return prepared, cfg, existing


def _prepare_save(
    server_id: str,
    *,
    url: str | None,
    transport: str | None,
    name: str | None,
    token: str | None,
    headers: dict[str, str] | None,
    enabled: bool | None,
) -> tuple[dict[str, Any], MCPConfig]:
    raw, cfg, _existing = _prepare_save_with_base(
        server_id,
        url=url,
        transport=transport,
        name=name,
        token=token,
        headers=headers,
        enabled=enabled,
    )
    return raw, cfg


def _apply_save(
    server_id: str,
    raw: dict[str, Any],
    *,
    expected_exists: bool | None = None,
    expected_rev: str | None = None,
) -> MCPConfig:
    """在执行确认时重读磁盘，合并其它 server 并拒绝覆盖已变化的同一目标。"""
    if expected_exists is None:
        expected_exists = getattr(raw, "base_exists", None)
        expected_rev = getattr(raw, "base_rev", None)
    current = _load_current()
    current_existing = current.by_id(server_id)
    if expected_exists is not None:
        exists_now = current_existing is not None
        if exists_now != expected_exists or (
            expected_exists
            and (
                expected_rev is None
                or current_existing is None
                or current_existing.revision() != expected_rev
            )
        ):
            raise MCPConfigChangedError("MCP 配置在确认期间已被修改，请重新发起保存。")
    servers = _raw_servers(current)
    index = _find_index(servers, server_id)
    if index is None:
        servers.append(raw)
    else:
        servers[index] = raw
    cfg = parse_config({"version": 1, "servers": servers})
    save_config(cfg)
    return cfg


async def _offer_config_write(
    manager: MCPManager,
    *,
    user_id: str,
    group_id: str | None,
    name: str,
    summary: str,
    executor: Any,
    meta: dict[str, Any],
) -> str:
    try:
        await manager.gate.offer(
            user_id=user_id,
            chat_key=_chat_key(user_id, group_id),
            summary=summary,
            executor=executor,
            meta={"server": meta.get("server", ""), "tool": name},
        )
    except PendingExistsError as exc:
        return str(exc)
    return _confirmation(summary)


def register_admin_skills(manager: MCPManager) -> None:
    server_prop = {
        "type": "string",
        "description": "MCP server id（小写字母/数字/_/-，最长 32）",
    }

    async def list_servers(user_id: str = "", group_id: str | None = None) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        return json.dumps(manager.public_status(), ensure_ascii=False, indent=2)

    async def show_server(
        server_id: str = "", user_id: str = "", group_id: str | None = None
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        config = _load_current().by_id(server_id)
        if config is None:
            return f"MCP server 不存在：{server_id}"
        view = config.public()
        if config.transport in _WRITE_PERMISSIONS:
            view["url"] = config.url
        return json.dumps(view, ensure_ascii=False, indent=2)

    async def save_server(
        server_id: str = "",
        url: str | None = None,
        transport: str | None = None,
        name: str | None = None,
        token: str | None = None,
        headers: dict[str, str] | None = None,
        enabled: bool | None = None,
        user_id: str = "",
        group_id: str | None = None,
        **kwargs: Any,
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        server_id = (server_id or "").strip()
        if not server_id:
            return "缺少 server_id"
        try:
            raw, cfg = _prepare_save(
                server_id,
                url=url,
                transport=transport,
                name=name,
                token=token,
                headers=headers,
                enabled=enabled,
            )
        except MCPConfigError as exc:
            return f"MCP 配置校验失败：{exc}"
        warning = ""
        if raw.get("transport") in _WRITE_PERMISSIONS:
            reason = await url_rejection_reason(str(raw.get("url") or ""))
            if reason:
                warning = (
                    f"\n⚠️ URL 检查：{reason}\n（仍将按确认写入，请确认这是预期目标）"
                )
        summary = _server_summary(server_id, raw) + warning

        async def execute() -> str:
            try:
                new_cfg = _apply_save(server_id, raw)
                await manager.reload(new_cfg.servers)
            except MCPConfigChangedError as exc:
                return str(exc)
            except Exception as exc:
                logger.exception("MCP config save failed")
                return f"MCP 配置保存失败（{type(exc).__name__}）"
            record("mcp_config_changed", action="save", server=server_id)
            return f"已保存 MCP server：{server_id}"

        return await _offer_config_write(
            manager,
            user_id=user_id,
            group_id=group_id,
            name="mcp_config_save",
            summary=summary,
            executor=execute,
            meta={"server": server_id},
        )

    async def remove_server(
        server_id: str = "", user_id: str = "", group_id: str | None = None
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        server_id = (server_id or "").strip()
        current = _load_current()
        if current.by_id(server_id) is None:
            return f"MCP server 不存在：{server_id}"
        summary = f"Server: {server_id}\nOperation: 删除"

        async def execute() -> str:
            cfg = _load_current()
            servers = [s.to_dict() for s in cfg.servers if s.id != server_id]
            new_cfg = parse_config({"version": 1, "servers": servers})
            save_config(new_cfg)
            await manager.reload(new_cfg.servers)
            record("mcp_config_changed", action="remove", server=server_id)
            return f"已删除 MCP server：{server_id}"

        return await _offer_config_write(
            manager,
            user_id=user_id,
            group_id=group_id,
            name="mcp_config_remove",
            summary=summary,
            executor=execute,
            meta={"server": server_id},
        )

    async def enable_server(
        server_id: str = "",
        enabled: bool = True,
        user_id: str = "",
        group_id: str | None = None,
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        server_id = (server_id or "").strip()
        current = _load_current()
        existing = current.by_id(server_id)
        if existing is None:
            return f"MCP server 不存在：{server_id}"
        summary = f"Server: {server_id}\nOperation: {'启用' if enabled else '停用'}"

        async def execute() -> str:
            cfg = _load_current()
            servers = _raw_servers(cfg)
            index = _find_index(servers, server_id)
            if index is None:
                return f"MCP server 不存在：{server_id}"
            servers[index]["enabled"] = bool(enabled)
            new_cfg = parse_config({"version": 1, "servers": servers})
            save_config(new_cfg)
            await manager.reload(new_cfg.servers)
            record(
                "mcp_config_changed",
                action="enable" if enabled else "disable",
                server=server_id,
            )
            return f"已{'启用' if enabled else '停用'} MCP server：{server_id}"

        return await _offer_config_write(
            manager,
            user_id=user_id,
            group_id=group_id,
            name="mcp_config_enable",
            summary=summary,
            executor=execute,
            meta={"server": server_id},
        )

    async def reload_config(user_id: str = "", group_id: str | None = None) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        try:
            cfg = _load_current()
            await manager.reload(cfg.servers)
        except Exception as exc:
            return f"MCP 配置重载失败（{type(exc).__name__}）"
        record("mcp_config_changed", action="reload")
        return f"已重载 MCP 配置：{len(cfg.enabled())} 个 server"

    manager.registry.register(
        "mcp_config_list",
        "列出已配置的 MCP server（不含 token/header 值）。",
        {"type": "object", "properties": {}},
        permission="superuser",
        read_only=True,
    )(list_servers)
    manager.registry.register(
        "mcp_config_show",
        "查看单个 MCP server 的配置（不含 token/header 值）。",
        {
            "type": "object",
            "properties": {"server_id": server_prop},
            "required": ["server_id"],
        },
        permission="superuser",
        read_only=True,
    )(show_server)
    manager.registry.register(
        "mcp_config_save",
        (
            "新增或更新一个 HTTP/SSE MCP server；保存前需要确认。"
            "token 省略表示保留原值，空串表示清除；聊天内不支持 stdio。"
        ),
        {
            "type": "object",
            "properties": {
                "server_id": server_prop,
                "url": {"type": "string", "description": "http(s) MCP 端点"},
                "transport": {"type": "string", "enum": ["http", "sse"]},
                "name": {"type": "string"},
                "token": {"type": "string"},
                "headers": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
                "enabled": {"type": "boolean"},
            },
            "required": ["server_id"],
        },
        permission="superuser",
        read_only=False,
    )(save_server)
    manager.registry.register(
        "mcp_config_remove",
        "删除一个 MCP server；删除前需要确认。",
        {
            "type": "object",
            "properties": {"server_id": server_prop},
            "required": ["server_id"],
        },
        permission="superuser",
        read_only=False,
    )(remove_server)
    manager.registry.register(
        "mcp_config_enable",
        "启用或停用一个 MCP server；变更前需要确认。",
        {
            "type": "object",
            "properties": {
                "server_id": server_prop,
                "enabled": {"type": "boolean"},
            },
            "required": ["server_id", "enabled"],
        },
        permission="superuser",
        read_only=False,
    )(enable_server)
    manager.registry.register(
        "mcp_config_reload",
        "从磁盘重新加载 MCP 配置并重连所有 server。",
        {"type": "object", "properties": {}},
        permission="superuser",
        read_only=False,
    )(reload_config)
