"""把 MCP 能力注册成 YunBot skill，并统一走自然语言确认门。"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any

import jsonschema
import mcp_types as types

from agentcore.mcp.confirm import PendingExistsError
from agentcore.workspace.utils import is_superuser

if TYPE_CHECKING:
    from agentcore.mcp.manager import MCPManager, ServerState

logger = logging.getLogger(__name__)

_MAX_INLINE_CONTENT_CHARS = 2000
_REF_FIELDS = ("content", "text", "body", "data", "bytes")


def _chat_key(user_id: str, group_id: str | None) -> str:
    return f"g:{group_id}:{user_id}" if group_id else f"p:{user_id}"


def _denied(user_id: str) -> str | None:
    if user_id.startswith("cron:"):
        return "MCP 技能在无人值守轮次中不可用。"
    if not is_superuser(user_id):
        return "无权限：仅超级管理员可使用 MCP 技能。"
    return None


def _skill_name(server_id: str, tool_name: str) -> str:
    raw = f"mcp_{server_id}_{tool_name}".lower()
    name = re.sub(r"[^a-z0-9_-]", "_", raw)[:64].rstrip("_")
    if not name:
        name = "mcp_tool"
    return name


def _tool_schema(tool: types.Tool) -> dict[str, Any] | None:
    schema = copy.deepcopy(getattr(tool, "input_schema", None) or {})
    if not isinstance(schema, dict):
        return None
    if len(json.dumps(schema, ensure_ascii=False)) > 65536:
        return None
    schema["type"] = "object"
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        properties = {}
        schema["properties"] = properties
    required = schema.get("required")
    if not isinstance(required, list):
        required = []
    for field in _REF_FIELDS:
        if field not in properties:
            continue
        ref = f"{field}_ref"
        properties[ref] = {
            "type": "string",
            "description": (
                f"{field} 的工作区文件路径或 mcp_draft 返回的一次性草稿句柄；"
                "长正文/二进制优先使用此字段"
            ),
        }
        required = [x for x in required if x != field]
    if required:
        schema["required"] = required
    else:
        schema.pop("required", None)
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError:
        return None
    return schema


def _validate_inline(arguments: dict[str, Any]) -> str | None:
    for key in _REF_FIELDS:
        value = arguments.get(key)
        if isinstance(value, str) and len(value) > _MAX_INLINE_CONTENT_CHARS:
            return (
                f"{key} 内联内容过长（{len(value)} 字符）；请改用 mcp_draft 暂存，"
                f"然后传 {key}_ref。"
            )
    return None


def _confirmation_text(server_id: str, tool_name: str, summary: str) -> str:
    return (
        f"待确认 MCP 操作\n"
        f"Server: {server_id}\n"
        f"Tool: {tool_name}\n"
        f"{summary}\n\n"
        "回复“确认”执行，回复“取消”放弃。"
    )


def _register_dynamic(
    manager: MCPManager,
    state: ServerState,
    tool: types.Tool,
    schema: dict[str, Any],
) -> str | None:
    name = _skill_name(state.config.id, tool.name)
    if name in manager.registry.skills:
        digest = hashlib.sha256(f"{state.config.id}:{tool.name}".encode()).hexdigest()[
            :8
        ]
        name = f"{name[:55]}_{digest}"
    if name in manager.registry.skills:
        logger.warning("MCP skill name collision: %s", name)
        return None
    read_only = manager.is_read_only(state.config.id, tool.name)
    confirmation_hint = (
        "这是只读工具，可直接执行，无需确认。"
        if read_only
        else "每次调用都会先展示摘要，必须由同一用户在同一会话回复“确认”后才执行。"
    )
    description = (
        f"调用 MCP server「{state.config.name}」的 {tool.name}。"
        f"{tool.description or ''}\n"
        f"{confirmation_hint}"
        "长正文/二进制请使用 *_ref 字段引用工作区文件或 mcp_draft 草稿。"
    )

    async def handler(
        user_id: str = "", group_id: str | None = None, **arguments: Any
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        invalid = _validate_inline(arguments)
        if invalid:
            return invalid
        chat_key = _chat_key(user_id, group_id)
        summary = manager.summarize_arguments(arguments)

        async def execute() -> str:
            return await manager.execute_tool(
                server_id=state.config.id,
                tool_name=tool.name,
                arguments=arguments,
                user_id=user_id,
                chat_key=chat_key,
            )

        if read_only:
            return await execute()

        try:
            await manager.gate.offer(
                user_id=user_id,
                chat_key=chat_key,
                summary=summary,
                executor=execute,
                meta={"server": state.config.id, "tool": tool.name},
            )
        except PendingExistsError as exc:
            return str(exc)
        return _confirmation_text(state.config.id, tool.name, summary)

    manager.registry.register(
        name,
        description,
        schema,
        permission="superuser",
        read_only=read_only,
        sessions="all",
    )(handler)
    state.skill_names.add(name)
    return name


def register_server_tools(manager: MCPManager, state: ServerState) -> None:
    for old_name in state.skill_names:
        manager.registry.skills.pop(old_name, None)
    state.skill_names.clear()
    for tool in state.tools.values():
        schema = _tool_schema(tool)
        if schema is None:
            logger.warning(
                "MCP tool schema rejected: server=%s tool=%s",
                state.config.id,
                tool.name,
            )
            continue
        _register_dynamic(manager, state, tool, schema)


def _register_meta(
    manager: MCPManager,
    name: str,
    description: str,
    schema: dict[str, Any],
    operation: str,
    extra: dict[str, Any] | None = None,
) -> None:
    async def handler(
        server: str, user_id: str = "", group_id: str | None = None, **kwargs: Any
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        chat_key = _chat_key(user_id, group_id)
        summary = f"Server: {server}\nOperation: {operation}\n{manager.summarize_arguments(kwargs)}"

        async def execute() -> str:
            return await manager.execute_meta(
                server_id=server,
                operation=operation,
                user_id=user_id,
                chat_key=chat_key,
                **kwargs,
            )

        try:
            await manager.gate.offer(
                user_id=user_id,
                chat_key=chat_key,
                summary=summary,
                executor=execute,
                meta={"server": server, "tool": name},
            )
        except PendingExistsError as exc:
            return str(exc)
        return _confirmation_text(server, name, summary)

    manager.registry.register(
        name,
        description,
        {
            "type": "object",
            "properties": {"server": {"type": "string"}},
            "required": ["server"],
            **(extra or {}),
        },
        permission="superuser",
        read_only=False,
        sessions="all",
    )(handler)


def register_meta_skills(manager: MCPManager) -> None:
    server_prop = {"type": "string", "description": "已配置的 MCP server id"}
    _register_meta(
        manager,
        "mcp_resources_list",
        "列出指定 MCP server 的资源；需要确认。",
        {
            "type": "object",
            "properties": {"server": server_prop},
            "required": ["server"],
        },
        "resources_list",
    )
    _register_meta(
        manager,
        "mcp_resource_templates_list",
        "列出指定 MCP server 的资源模板；需要确认。",
        {
            "type": "object",
            "properties": {"server": server_prop},
            "required": ["server"],
        },
        "resource_templates_list",
    )
    _register_meta(
        manager,
        "mcp_resource_subscribe",
        "订阅指定 MCP 资源更新；需要确认。",
        {
            "type": "object",
            "properties": {"server": server_prop, "uri": {"type": "string"}},
            "required": ["server", "uri"],
        },
        "resource_subscribe",
    )
    _register_meta(
        manager,
        "mcp_resource_unsubscribe",
        "取消指定 MCP 资源更新订阅；需要确认。",
        {
            "type": "object",
            "properties": {"server": server_prop, "uri": {"type": "string"}},
            "required": ["server", "uri"],
        },
        "resource_unsubscribe",
    )
    _register_meta(
        manager,
        "mcp_resource_read",
        "读取指定 MCP server 的资源 URI；需要确认。",
        {
            "type": "object",
            "properties": {"server": server_prop, "uri": {"type": "string"}},
            "required": ["server", "uri"],
        },
        "resource_read",
    )
    _register_meta(
        manager,
        "mcp_prompts_list",
        "列出指定 MCP server 的提示；需要确认。",
        {
            "type": "object",
            "properties": {"server": server_prop},
            "required": ["server"],
        },
        "prompts_list",
    )
    _register_meta(
        manager,
        "mcp_prompts_get",
        "获取指定 MCP server 的提示消息；需要确认。",
        {
            "type": "object",
            "properties": {
                "server": server_prop,
                "name": {"type": "string"},
                "arguments": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["server", "name"],
        },
        "prompt_get",
    )
    _register_meta(
        manager,
        "mcp_complete",
        "请求 MCP prompt/resource 补全；需要确认。",
        {
            "type": "object",
            "properties": {
                "server": server_prop,
                "ref_type": {"type": "string", "enum": ["prompt", "resource"]},
                "ref": {"type": "string"},
                "argument": {"type": "string"},
                "value": {"type": "string"},
                "context_arguments": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["server", "ref_type", "ref", "argument", "value"],
        },
        "complete",
    )

    async def draft(
        content: str, user_id: str = "", group_id: str | None = None
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        try:
            handle = await manager.drafts.put(content)
        except ValueError as exc:
            return str(exc)
        return f"草稿已暂存：{handle}（后续用 content_ref 引用）"

    async def status(user_id: str = "", group_id: str | None = None) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        return json.dumps(manager.public_status(), ensure_ascii=False, indent=2)

    manager.registry.register(
        "mcp_draft",
        "把长正文暂存成一次性草稿句柄；正文不会进入后续 MCP 参数、历史或日志。",
        {
            "type": "object",
            "properties": {"content": {"type": "string"}},
            "required": ["content"],
        },
        permission="superuser",
        read_only=False,
        sessions="all",
    )(draft)
    manager.registry.register(
        "mcp_status",
        "查看 MCP server 连接与能力状态。",
        {"type": "object", "properties": {}},
        permission="superuser",
        read_only=True,
        sessions="all",
    )(status)
