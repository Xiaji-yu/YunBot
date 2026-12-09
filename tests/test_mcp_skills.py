from __future__ import annotations

from types import SimpleNamespace

import mcp_types as types
import pytest

from agentcore.mcp.confirm import ConfirmationGate
from agentcore.mcp.drafts import DraftStore
from agentcore.mcp.manager import MCPManager, ServerState
from agentcore.mcp.skills import register_meta_skills, register_server_tools
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry


class FakeClient:
    def __init__(self, result=None):
        self.result = result or types.CallToolResult(
            content=[types.TextContent(text="ok")]
        )
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return self.result


def _manager(tmp_path, monkeypatch, *, tools=None):
    monkeypatch.setattr("agentcore.mcp.skills.is_superuser", lambda uid: uid == "u1")
    registry = SkillRegistry(PermissionChecker(superusers={"u1"}))
    gate = ConfirmationGate(ttl=10)
    drafts = DraftStore(tmp_path / "drafts")
    manager = MCPManager([], registry, gate, drafts, output_root=tmp_path / "workspace")
    client = FakeClient()
    state = ServerState(
        config=SimpleNamespace(id="blog", name="Blog", connect_timeout=1.0),
        client=client,
        tools=tools or {},
    )
    state.connected.set()
    manager.states["blog"] = state
    return manager, registry, gate, state, client


@pytest.mark.asyncio
async def test_dynamic_tool_requires_confirmation_then_executes(tmp_path, monkeypatch):
    tool = types.Tool(
        name="echo",
        description="Echo",
        inputSchema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    manager, registry, gate, state, client = _manager(
        tmp_path, monkeypatch, tools={"echo": tool}
    )
    register_server_tools(manager, state)
    assert "mcp_blog_echo" in registry.skills
    assert registry.skills["mcp_blog_echo"].sessions == "all"
    assert registry.skills["mcp_blog_echo"].read_only is False

    first = await registry.execute(
        "mcp_blog_echo", user_id="u1", group_id="g1", text="hello"
    )
    assert "待确认 MCP 操作" in first
    assert "hello" in first
    assert client.calls == []
    result = await gate.confirm(user_id="u1", chat_key="g:g1:u1")
    assert result == "ok"
    assert client.calls == [("echo", {"text": "hello"})]


@pytest.mark.asyncio
async def test_read_only_dynamic_tool_executes_without_confirmation(
    tmp_path, monkeypatch
):
    tool = types.Tool(
        name="list_posts",
        description="List post summaries",
        inputSchema={
            "type": "object",
            "properties": {"page": {"type": "integer"}},
        },
        annotations=types.ToolAnnotations(readOnlyHint=True),
    )
    manager, registry, gate, state, client = _manager(
        tmp_path, monkeypatch, tools={"list_posts": tool}
    )
    register_server_tools(manager, state)
    assert registry.skills["mcp_blog_list_posts"].read_only is True

    result = await registry.execute("mcp_blog_list_posts", user_id="u1", page=1)
    assert result == "ok"
    assert client.calls == [("list_posts", {"page": 1})]
    assert await gate.get(user_id="u1", chat_key="p:u1") is None


@pytest.mark.asyncio
async def test_dynamic_tool_permission_and_cron_denied(tmp_path, monkeypatch):
    tool = types.Tool(name="echo", inputSchema={"type": "object", "properties": {}})
    manager, registry, _gate, state, client = _manager(
        tmp_path, monkeypatch, tools={"echo": tool}
    )
    register_server_tools(manager, state)
    assert "unknown skill" in await registry.execute(
        "mcp_blog_echo", user_id="u2", text="x"
    )
    assert "无人值守" in await registry.execute(
        "mcp_blog_echo", user_id="cron:job", perm_user_id="u1", text="x"
    )
    assert client.calls == []


@pytest.mark.asyncio
async def test_content_ref_schema_and_inline_limit(tmp_path, monkeypatch):
    tool = types.Tool(
        name="create_post",
        inputSchema={
            "type": "object",
            "properties": {"content": {"type": "string"}},
            "required": ["content"],
        },
    )
    manager, registry, _gate, state, _client = _manager(
        tmp_path, monkeypatch, tools={"create_post": tool}
    )
    register_server_tools(manager, state)
    schema = registry.skills["mcp_blog_create_post"].params_schema
    assert "content_ref" in schema["properties"]
    assert "content" not in schema.get("required", [])
    too_long = await registry.execute(
        "mcp_blog_create_post", user_id="u1", content="x" * 2001
    )
    assert "内联内容过长" in too_long


@pytest.mark.asyncio
async def test_draft_skill_returns_handle(tmp_path, monkeypatch):
    manager, registry, _gate, _state, _client = _manager(tmp_path, monkeypatch)
    register_meta_skills(manager)
    result = await registry.execute("mcp_draft", user_id="u1", content="long body")
    assert "d_" in result
    handle = result.split("：", 1)[1].split("（", 1)[0]
    assert await manager.drafts.consume(handle) == b"long body"


@pytest.mark.asyncio
async def test_meta_tool_requires_confirmation(tmp_path, monkeypatch):
    manager, registry, gate, _state, _client = _manager(tmp_path, monkeypatch)
    register_meta_skills(manager)
    first = await registry.execute("mcp_resources_list", user_id="u1", server="blog")
    assert "待确认 MCP 操作" in first
    assert await gate.get(user_id="u1", chat_key="p:u1") is not None


@pytest.mark.asyncio
async def test_invalid_tool_schema_is_skipped(tmp_path, monkeypatch):
    tool = types.Tool(
        name="broken",
        inputSchema={"type": "object", "properties": {"x": {"type": "nonsense"}}},
    )
    manager, registry, _gate, state, _client = _manager(
        tmp_path, monkeypatch, tools={"broken": tool}
    )
    register_server_tools(manager, state)
    assert "mcp_blog_broken" not in registry.skills
