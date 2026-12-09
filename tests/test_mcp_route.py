from __future__ import annotations

import asyncio
import importlib

import mcp_types as types
import pytest

route = importlib.import_module("plugins.qq_agent_adapter.mcp_route")


@pytest.mark.asyncio
async def test_form_elicitation_roundtrip(monkeypatch):
    sent = []

    async def send(text):
        sent.append(text)

    monkeypatch.setattr(route._confirm_matcher, "send", send)
    params = types.ElicitRequestFormParams(
        message="Need name",
        requestedSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    )

    async def reply():
        await asyncio.sleep(0)
        wait = route._input_waits[("u1", "p:u1")]
        wait.future.set_result("Alice")

    task = asyncio.create_task(reply())
    result = await route.handle_elicitation("u1", "p:u1", params)
    await task
    assert result.action == "accept"
    assert result.content == {"name": "Alice"}
    assert sent
    assert route._input_waits == {}


@pytest.mark.asyncio
async def test_url_elicitation_waits_for_completion(monkeypatch):
    async def send(_text):
        return None

    monkeypatch.setattr(route._confirm_matcher, "send", send)
    params = types.ElicitRequestURLParams(
        message="Open", url="https://example.com/auth"
    )

    async def reply():
        await asyncio.sleep(0)
        route._input_waits[("u1", "p:u1")].future.set_result("接受")

    task = asyncio.create_task(reply())
    result = await route.handle_elicitation("u1", "p:u1", params)
    await task
    assert result.action == "accept"


@pytest.mark.asyncio
async def test_elicitation_cancel(monkeypatch):
    async def send(_text):
        return None

    monkeypatch.setattr(route._confirm_matcher, "send", send)
    params = types.ElicitRequestFormParams(
        message="Need name",
        requestedSchema={"type": "object", "properties": {"name": {"type": "string"}}},
    )

    async def reply():
        await asyncio.sleep(0)
        route._input_waits[("u1", "p:u1")].future.set_result("取消")

    task = asyncio.create_task(reply())
    result = await route.handle_elicitation("u1", "p:u1", params)
    await task
    assert result.action == "cancel"


def test_parse_form_single_and_json():
    one = {
        "type": "object",
        "properties": {"age": {"type": "integer"}},
        "required": ["age"],
    }
    assert route._parse_form("42", one) == {"age": 42}
    multi = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
        "required": ["name", "age"],
    }
    assert route._parse_form('{"name":"A","age":3}', multi) == {"name": "A", "age": 3}
    assert route._parse_form('{"name":"A"}', multi) is None
