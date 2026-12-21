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
from agentcore.skills.permissions import PermissionChecker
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


def _tts_tool_call(arguments: str, call_id: str = "call_tts") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "text_to_speech", "arguments": arguments},
    }


def _config_save_tool_call(arguments: str, call_id: str = "call_cfg") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "mcp_config_save", "arguments": arguments},
    }


def _config_save_response(call: dict) -> dict:
    return {"choices": [{"message": {"content": "", "tool_calls": [call]}}]}


def _tts_response(*calls: dict) -> dict:
    return {"choices": [{"message": {"content": "", "tool_calls": list(calls)}}]}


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


def test_tts_text_is_always_redacted_from_history_and_logs():
    secret = "SECRET-TTS-BODY"
    calls = _history_tool_calls([_tts_tool_call(json.dumps({"text": secret}))])
    assert secret not in json.dumps(calls)
    assert "<tts text" in json.dumps(calls)
    assert "sha256=" in json.dumps(calls)
    assert secret not in _tool_args_for_log("text_to_speech", {"text": secret})


def test_tts_malformed_arguments_are_also_redacted():
    secret = '{"text":"SECRET-TTS-BODY"'
    calls = _history_tool_calls([_tts_tool_call(secret)])
    assert secret not in json.dumps(calls)
    assert "text_to_speech arguments unparseable" in json.dumps(calls)


def test_tts_non_string_text_is_redacted():
    assert "SECRET-TTS-BODY" not in _tool_args_for_log(
        "text_to_speech", {"text": ["SECRET-TTS-BODY"]}
    )


@pytest.mark.parametrize(
    "args",
    [
        {"input": "SECRET-TTS-BODY"},
        {"text": "SECRET-TTS-BODY", "instruction": "SECRET-TTS-BODY"},
        ["SECRET-TTS-BODY"],
        "SECRET-TTS-BODY",
        {"text": {"nested": "SECRET-TTS-BODY"}},
    ],
)
def test_tts_redacts_the_whole_argument_shape(args):
    """TTS 只信任白名单 schema，脱敏不能依赖模型是否用了 text 键。"""
    secret = "SECRET-TTS-BODY"
    calls = _history_tool_calls([_tts_tool_call(json.dumps(args))])
    assert secret not in json.dumps(calls, ensure_ascii=False)
    assert secret not in _tool_args_for_log("text_to_speech", args)


@pytest.mark.asyncio
async def test_tool_loop_redacts_tts_before_memory_and_llm(caplog):
    registry = SkillRegistry()

    @registry.register(
        "text_to_speech",
        "tts",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    async def tts(text: str) -> str:
        return "ok: 语音已发送。"

    secret = "SECRET-TTS-BODY"
    llm = FakeLLM(
        [
            {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                _tts_tool_call(json.dumps({"text": secret}))
                            ],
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
        assert await engine.run({"user_id": "u1"}, "speak") == "done"
    session = await memory.resolve_session("u1", None)
    history = await memory.get_history(session)
    assert secret not in json.dumps(history, ensure_ascii=False)
    assert secret not in json.dumps(llm.calls[1]["messages"], ensure_ascii=False)
    assert secret not in caplog.text


def test_mcp_config_save_token_redacted_from_history_and_logs():
    secret = "".join(("MCP", "-TOKEN-", "VALUE"))
    args = {
        "server_id": "blog",
        "token": secret,
        "nested": {"TOKEN": secret},
    }
    for shape in (args, [args], secret):
        calls = _history_tool_calls([_config_save_tool_call(json.dumps(shape))])
        assert secret not in json.dumps(calls, ensure_ascii=False)
        assert "<mcp arguments hidden>" in json.dumps(calls)
        assert secret not in _tool_args_for_log("mcp_config_save", shape)


def test_mcp_config_save_malformed_arguments_are_redacted():
    secret = "".join(("MCP", "-TOKEN-", "VALUE"))
    calls = _history_tool_calls([_config_save_tool_call(secret)])
    assert secret not in json.dumps(calls, ensure_ascii=False)
    assert "mcp_config_save arguments unparseable" in json.dumps(calls)


@pytest.mark.asyncio
async def test_tool_loop_redacts_mcp_config_save_token(caplog):
    registry = SkillRegistry()

    @registry.register(
        "mcp_config_save",
        "save",
        {
            "type": "object",
            "properties": {
                "server_id": {"type": "string"},
                "token": {"type": "string"},
            },
        },
    )
    async def save(server_id: str, token: str = "") -> str:
        return "saved"

    secret = "".join(("MCP", "-TOKEN-", "VALUE"))
    llm = FakeLLM(
        [
            _config_save_response(
                _config_save_tool_call(
                    json.dumps({"server_id": "blog", "token": secret}), "call_1"
                )
            ),
            {"choices": [{"message": {"content": "done"}}]},
        ]
    )
    memory = InMemoryMemoryStore()
    engine = AgentEngine(llm, registry, memory)
    with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
        assert await engine.run({"user_id": "u1"}, "configure") == "done"
    session = await memory.resolve_session("u1", None)
    history = await memory.get_history(session)
    assert secret not in json.dumps(history, ensure_ascii=False)
    assert secret not in json.dumps(llm.calls[1]["messages"], ensure_ascii=False)
    assert secret not in caplog.text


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
    registry = SkillRegistry(PermissionChecker(superusers={"cron:job"}))

    @registry.register(
        "mcp_status",
        "status",
        {"type": "object", "properties": {}},
        permission="restricted",
    )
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


@pytest.mark.asyncio
async def test_uncertain_tts_is_never_reexecuted_in_later_steps(caplog):
    registry = SkillRegistry(PermissionChecker(superusers={"u1"}))
    calls = 0

    @registry.register(
        "text_to_speech",
        "tts",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    )
    async def tts(text: str) -> str:
        nonlocal calls
        calls += 1
        return "uncertain: 语音发送结果不确定。"

    secret = "SECRET-TTS-BODY"
    llm = FakeLLM(
        [
            _tts_response(_tts_tool_call(json.dumps({"text": secret}), f"call_{i}"))
            for i in range(4)
        ]
        + [{"choices": [{"message": {"content": "done"}}]}]
    )
    engine = AgentEngine(llm, registry, InMemoryMemoryStore())
    with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
        assert await engine.run({"user_id": "u1"}, "speak") == "done"
    assert calls == 1
    assert secret not in caplog.text
    assert all(
        "text_to_speech" not in {s["function"]["name"] for s in call["tools"]}
        for call in llm.calls[1:]
    )


@pytest.mark.asyncio
async def test_uncertain_tts_blocks_second_call_in_same_step():
    registry = SkillRegistry(PermissionChecker(superusers={"u1"}))
    calls = 0

    @registry.register(
        "text_to_speech",
        "tts",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    async def tts(text: str) -> str:
        nonlocal calls
        calls += 1
        return "uncertain: 语音发送结果不确定。"

    llm = FakeLLM(
        [
            _tts_response(
                _tts_tool_call(json.dumps({"text": "一"}), "call_1"),
                _tts_tool_call(json.dumps({"text": "二"}), "call_2"),
            ),
            {"choices": [{"message": {"content": "done"}}]},
        ]
    )
    engine = AgentEngine(llm, registry, InMemoryMemoryStore())
    assert await engine.run({"user_id": "u1"}, "speak") == "done"
    assert calls == 1


@pytest.mark.asyncio
async def test_repeated_tts_arguments_never_reach_logs(caplog):
    registry = SkillRegistry()

    @registry.register(
        "text_to_speech",
        "tts",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    async def tts(text: str) -> str:
        return "ok: 语音已发送。"

    secret = "SECRET-TTS-BODY"
    llm = FakeLLM(
        [
            _tts_response(_tts_tool_call(json.dumps({"text": secret}), f"call_{i}"))
            for i in range(4)
        ]
    )
    engine = AgentEngine(llm, registry, InMemoryMemoryStore())
    with caplog.at_level(logging.WARNING, logger="agentcore.loop.engine"):
        await engine.run({"user_id": "u1"}, "speak")
    assert secret not in caplog.text


@pytest.mark.asyncio
async def test_unattended_hides_and_hard_rejects_tts_even_if_hallucinated():
    registry = SkillRegistry()
    calls = 0

    @registry.register(
        "text_to_speech",
        "tts",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    async def tts(text: str) -> str:
        nonlocal calls
        calls += 1
        return "ok: 语音已发送。"

    llm = FakeLLM(
        [
            _tts_response(_tts_tool_call(json.dumps({"text": "你好"}))),
            {"choices": [{"message": {"content": "done"}}]},
        ]
    )
    memory = InMemoryMemoryStore()
    engine = AgentEngine(llm, registry, memory)
    assert (
        await engine.run({"user_id": "cron:job", "unattended": True}, "tick") == "done"
    )
    assert calls == 0
    assert "text_to_speech" not in {
        s["function"]["name"] for s in llm.calls[0]["tools"]
    }
    session = await memory.resolve_session("cron:job", None)
    history = await memory.get_history(session)
    assert "permission denied for skill text_to_speech" in json.dumps(history)
