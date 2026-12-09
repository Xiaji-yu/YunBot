from __future__ import annotations

import sys

import mcp_types as types
import pytest

from agentcore.mcp.config import MCPServerConfig
from agentcore.mcp.confirm import ConfirmationGate
from agentcore.mcp.drafts import DraftStore
from agentcore.mcp.manager import MCPManager
from agentcore.skills.registry import SkillRegistry


@pytest.mark.asyncio
async def test_stdio_server_end_to_end(tmp_path):
    server = tmp_path / "server.py"
    server.write_text(
        """
from mcp.server.mcpserver import MCPServer
server = MCPServer("test-server")

@server.tool()
def echo(text: str) -> str:
    return f"echo:{text}"

@server.resource("test://hello")
def hello() -> str:
    return "hello-resource"

@server.prompt()
def greet(name: str) -> str:
    return f"Hello {name}"

if __name__ == "__main__":
    server.run(transport="stdio")
""",
        encoding="utf-8",
    )
    cfg = MCPServerConfig(
        id="test",
        name="Test",
        transport="stdio",
        command=sys.executable,
        args=(str(server),),
    )
    registry = SkillRegistry()
    manager = MCPManager(
        [cfg],
        registry,
        ConfirmationGate(),
        DraftStore(tmp_path / "drafts"),
        output_root=tmp_path / "workspace",
    )
    await manager.start()
    try:
        await manager.wait_ready(10)
        status = manager.public_status()[0]
        assert status["connected"] is True
        assert status["tools"] == 1
        assert status["resources"] == 1
        assert status["prompts"] == 1
        assert "mcp_test_echo" in registry.skills
        result = await manager.execute_tool(
            server_id="test",
            tool_name="echo",
            arguments={"text": "hi"},
            user_id="u1",
            chat_key="p:u1",
        )
        assert "echo:hi" in result
        resource = await manager.execute_meta(
            server_id="test",
            operation="resource_read",
            user_id="u1",
            chat_key="p:u1",
            uri="test://hello",
        )
        assert resource == "hello-resource"
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_stdio_server_callbacks_end_to_end(tmp_path):
    server = tmp_path / "callback_server.py"
    server.write_text(
        """
import json
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

async def list_tools(ctx, params):
    return types.ListToolsResult(tools=[types.Tool(name="callback", inputSchema={"type": "object", "properties": {}})])

async def call_tool(ctx, params):
    roots = await ctx.session.list_roots()
    sampled = await ctx.session.create_message([types.SamplingMessage(role="user", content=types.TextContent(text="sample"))], max_tokens=50)
    elicited = await ctx.session.elicit_form("name?", {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
    return types.CallToolResult(content=[types.TextContent(text=json.dumps({"roots": [str(r.uri) for r in roots.roots], "sample": sampled.content.text, "elicit": elicited.action, "content": elicited.content}))])

server = Server("callback-test", on_list_tools=list_tools, on_call_tool=call_tool)

async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
""",
        encoding="utf-8",
    )
    cfg = MCPServerConfig(
        id="cb",
        name="Callbacks",
        transport="stdio",
        command=sys.executable,
        args=(str(server),),
        allowed_roots=(str(tmp_path),),
    )

    async def sample(_messages, _system, _max_tokens):
        return "sampled-by-bot", "current-model"

    async def elicit(user_id, chat_key, _params):
        assert (user_id, chat_key) == ("u1", "p:u1")
        return types.ElicitResult(action="accept", content={"name": "Alice"})

    manager = MCPManager(
        [cfg],
        SkillRegistry(),
        ConfirmationGate(),
        DraftStore(tmp_path / "drafts"),
        output_root=tmp_path / "workspace",
        sampling_handler=sample,
        elicitation_handler=elicit,
    )
    await manager.start()
    try:
        await manager.wait_ready(10)
        result = await manager.execute_tool(
            server_id="cb",
            tool_name="callback",
            arguments={},
            user_id="u1",
            chat_key="p:u1",
        )
        assert "sampled-by-bot" in result
        assert '"elicit": "accept"' in result
        assert '"name": "Alice"' in result
        assert str(tmp_path) in result
    finally:
        await manager.stop()
