from __future__ import annotations

from types import SimpleNamespace

import mcp_types as types
import pytest

from agentcore.mcp.confirm import ConfirmationGate
from agentcore.mcp.drafts import DraftStore
from agentcore.mcp.manager import MCPManager, ServerState
from agentcore.skills.registry import SkillRegistry


class FlakyClient:
    def __init__(self, failures: int, *, result=None):
        self.failures = failures
        self.calls = 0
        self.result = result or types.CallToolResult(
            content=[types.TextContent(text="ok")]
        )
        self.listen_filters = []

    async def call_tool(self, name, arguments):
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError("down")
        return self.result

    def listen(self, **kwargs):
        self.listen_filters.append(kwargs)

        class Subscription:
            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

        class CM:
            async def __aenter__(self):
                return Subscription()

            async def __aexit__(self, *_args):
                return False

        return CM()


def _manager(tmp_path, client, *, read_only: bool):
    registry = SkillRegistry()
    manager = MCPManager(
        [],
        registry,
        ConfirmationGate(),
        DraftStore(tmp_path / "drafts"),
        output_root=tmp_path / "workspace",
    )
    annotations = types.ToolAnnotations(readOnlyHint=True) if read_only else None
    tool = types.Tool(name="t", inputSchema={"type": "object"}, annotations=annotations)
    state = ServerState(
        config=SimpleNamespace(id="blog", name="Blog", connect_timeout=1.0),
        client=client,
        tools={"t": tool},
    )
    state.connected.set()
    manager.states["blog"] = state
    return manager


@pytest.mark.asyncio
async def test_read_call_retries_after_transport_failure(tmp_path):
    client = FlakyClient(1)
    manager = _manager(tmp_path, client, read_only=True)
    result = await manager.execute_tool(
        server_id="blog", tool_name="t", arguments={}, user_id="u1", chat_key="p:u1"
    )
    assert result == "ok"
    assert client.calls == 2


@pytest.mark.asyncio
async def test_write_call_never_retries_uncertain_failure(tmp_path):
    client = FlakyClient(5)
    manager = _manager(tmp_path, client, read_only=False)
    result = await manager.execute_tool(
        server_id="blog", tool_name="t", arguments={}, user_id="u1", chat_key="p:u1"
    )
    assert "结果不确定" in result
    assert "未自动重发" in result
    assert client.calls == 1


@pytest.mark.asyncio
async def test_large_result_is_saved_to_workspace(tmp_path):
    result = types.CallToolResult(content=[types.TextContent(text="x" * 13000)])
    client = FlakyClient(0, result=result)
    manager = _manager(tmp_path, client, read_only=True)
    text = await manager.execute_tool(
        server_id="blog", tool_name="t", arguments={}, user_id="u1", chat_key="p:u1"
    )
    assert "完整内容已保存到工作区" in text
    assert "mcp-output" in text


@pytest.mark.asyncio
async def test_content_ref_consumed_only_at_execution(tmp_path):
    class Client:
        async def call_tool(self, name, arguments):
            assert arguments == {"content": "body"}
            return types.CallToolResult(content=[types.TextContent(text="ok")])

    manager = _manager(tmp_path, Client(), read_only=False)
    handle = await manager.drafts.put("body")
    result = await manager.execute_tool(
        server_id="blog",
        tool_name="t",
        arguments={"content_ref": handle},
        user_id="u1",
        chat_key="p:u1",
    )
    assert result == "ok"


@pytest.mark.asyncio
async def test_resource_subscription_restarts_listen_with_uri(tmp_path):
    client = FlakyClient(0)
    manager = _manager(tmp_path, client, read_only=True)
    result = await manager.execute_meta(
        server_id="blog",
        operation="resource_subscribe",
        user_id="u1",
        chat_key="p:u1",
        uri="test://resource",
    )
    assert "已订阅" in result
    state = manager.states["blog"]
    assert state.subscribed_resources == {"test://resource"}
    assert client.listen_filters[-1]["resource_subscriptions"] == ["test://resource"]
    await manager.execute_meta(
        server_id="blog",
        operation="resource_unsubscribe",
        user_id="u1",
        chat_key="p:u1",
        uri="test://resource",
    )
    assert state.subscribed_resources == set()
