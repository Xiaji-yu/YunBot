from __future__ import annotations

import json
import logging

import pytest

from agentcore.loop.engine import (
    AgentEngine,
    _fence_source_desc,
    _history_tool_calls,
    _result_needs_fence,
    _tool_args_for_log,
)
from agentcore.memory.store import InMemoryMemoryStore
from agentcore.skills.registry import SkillRegistry


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat(self, messages, tools=None, max_tokens=None):
        self.calls.append({"messages": messages, "tools": tools})
        return self.responses.pop(0)


def _tool_call(content: str) -> dict:
    return {
        "id": "call_1",
        "type": "function",
        "function": {
            "name": "mcp_draft",
            "arguments": json.dumps({"content": content}),
        },
    }


def test_mcp_fence_rules():
    assert _result_needs_fence("mcp_blog_get_post") is True
    assert _result_needs_fence("mcp_draft") is False
    assert _result_needs_fence("mcp_status") is False
    assert _fence_source_desc("mcp_blog_get_post") == "MCP 服务端返回"


def test_draft_content_redacted_from_history_and_logs():
    calls = _history_tool_calls([_tool_call("SECRET-BODY")])
    assert "SECRET-BODY" not in json.dumps(calls)
    assert "draft" in json.dumps(calls)
    assert "SECRET-BODY" not in _tool_args_for_log(
        "mcp_draft", {"content": "SECRET-BODY"}
    )


@pytest.mark.asyncio
async def test_tool_loop_redacts_draft_before_memory_and_llm(caplog):
    registry = SkillRegistry()

    @registry.register(
        "mcp_draft",
        "draft",
        {
            "type": "object",
            "properties": {"content": {"type": "string"}},
            "required": ["content"],
        },
    )
    async def draft(content: str) -> str:
        return "草稿已暂存：d_abc"

    llm = FakeLLM(
        [
            {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [_tool_call("SECRET-BODY")],
                        }
                    }
                ]
            },
            {"choices": [{"message": {"content": "done"}}]},
        ]
    )
    memory = InMemoryMemoryStore()
    engine = AgentEngine(llm, registry, memory)
    with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
        assert await engine.run({"user_id": "u1"}, "write") == "done"
    session = await memory.resolve_session("u1", None)
    history = await memory.get_history(session)
    assert "SECRET-BODY" not in json.dumps(history, ensure_ascii=False)
    assert "SECRET-BODY" not in json.dumps(llm.calls[1]["messages"], ensure_ascii=False)
    assert "SECRET-BODY" not in caplog.text


@pytest.mark.asyncio
async def test_unattended_hides_mcp_schemas():
    registry = SkillRegistry()

    @registry.register("mcp_status", "status", {"type": "object", "properties": {}})
    async def status() -> str:
        return "ok"

    @registry.register("calc", "calc", {"type": "object", "properties": {}})
    async def calc() -> str:
        return "ok"

    llm = FakeLLM([{"choices": [{"message": {"content": "done"}}]}])
    engine = AgentEngine(llm, registry, InMemoryMemoryStore())
    await engine.run({"user_id": "cron:job", "unattended": True}, "tick")
    names = [s["function"]["name"] for s in llm.calls[0]["tools"]]
    assert "mcp_status" not in names
    assert "calc" in names
