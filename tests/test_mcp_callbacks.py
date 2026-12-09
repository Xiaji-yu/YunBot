from __future__ import annotations

from types import SimpleNamespace

import mcp_types as types
import pytest

from agentcore.mcp.confirm import ConfirmationGate
from agentcore.mcp.drafts import DraftStore
from agentcore.mcp.manager import InvocationContext, MCPManager, ServerState
from agentcore.skills.registry import SkillRegistry


def _manager(tmp_path, config):
    manager = MCPManager(
        [config],
        SkillRegistry(),
        ConfirmationGate(),
        DraftStore(tmp_path / "drafts"),
        sampling_handler=None,
        elicitation_handler=None,
    )
    state = ServerState(config=config)
    manager.states[config.id] = state
    return manager, state


@pytest.mark.asyncio
async def test_sampling_uses_handler_without_tools(tmp_path):
    config = SimpleNamespace(id="blog", sampling_enabled=True, elicitation_enabled=True)
    manager, state = _manager(tmp_path, config)

    async def sample(messages, system_prompt, max_tokens):
        assert messages == [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hello"},
        ]
        assert system_prompt == "sys"
        assert max_tokens == 100
        return "sample-result", "model-x"

    manager.sampling_handler = sample
    params = types.CreateMessageRequestParams(
        messages=[
            types.SamplingMessage(role="user", content=types.TextContent(text="hello"))
        ],
        systemPrompt="sys",
        maxTokens=100,
    )
    result = await manager._sampling_callback(state, None, params)
    assert result.content.text == "sample-result"
    assert result.model == "model-x"


@pytest.mark.asyncio
async def test_sampling_rejects_tool_requests(tmp_path):
    config = SimpleNamespace(id="blog", sampling_enabled=True, elicitation_enabled=True)
    manager, state = _manager(tmp_path, config)

    async def sample(_messages, _system, _max_tokens):
        return "should-not-run", "x"

    manager.sampling_handler = sample
    params = types.CreateMessageRequestParams(
        messages=[
            types.SamplingMessage(role="user", content=types.TextContent(text="hello"))
        ],
        maxTokens=100,
        tools=[types.Tool(name="x", inputSchema={"type": "object"})],
    )
    result = await manager._sampling_callback(state, None, params)
    assert isinstance(result, types.ErrorData)


@pytest.mark.asyncio
async def test_roots_only_returns_configured_paths(tmp_path):
    root = tmp_path / "allowed"
    config = SimpleNamespace(
        id="blog",
        sampling_enabled=True,
        elicitation_enabled=True,
        allowed_roots=(str(root),),
    )
    manager, state = _manager(tmp_path, config)
    result = await manager._list_roots_callback(state, None)
    assert len(result.roots) == 1
    assert str(result.roots[0].uri).startswith("file://")


@pytest.mark.asyncio
async def test_elicitation_requires_active_invocation(tmp_path):
    config = SimpleNamespace(id="blog", sampling_enabled=True, elicitation_enabled=True)
    manager, state = _manager(tmp_path, config)

    async def elicit(_user_id, _chat_key, _params):
        return types.ElicitResult(action="accept", content={"name": "A"})

    manager.elicitation_handler = elicit
    params = types.ElicitRequestFormParams(
        message="name?",
        requestedSchema={"type": "object", "properties": {"name": {"type": "string"}}},
    )
    cancelled = await manager._elicitation_callback(state, None, params)
    assert cancelled.action == "cancel"
    state.invocation = InvocationContext("u1", "p:u1")
    accepted = await manager._elicitation_callback(state, None, params)
    assert accepted.action == "accept"
    assert accepted.content == {"name": "A"}
