"""MCP 自然语言确认与 elicitation 交互。"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

import mcp_types as types
from nonebot import on_message
from nonebot.adapters.onebot.v11 import MessageEvent

from agentcore.workspace.utils import is_superuser

from .acl import is_allowed

logger = logging.getLogger(__name__)

_manager: Any = None
_gate: Any = None
_CONFIRM_WORDS = {"确认", "确认执行"}
_CANCEL_WORDS = {"取消", "取消确认"}


@dataclass
class _InputWait:
    user_id: str
    chat_key: str
    future: asyncio.Future[str]


_input_waits: dict[tuple[str, str], _InputWait] = {}


def setup(manager: Any, gate: Any) -> None:
    global _manager, _gate
    _manager = manager
    _gate = gate


def _chat_key(event: MessageEvent) -> tuple[str, str]:
    user_id = str(event.get_user_id())
    group_id = getattr(event, "group_id", None)
    key = f"g:{group_id}:{user_id}" if group_id is not None else f"p:{user_id}"
    return user_id, key


def _not_self_message(event: MessageEvent) -> bool:
    self_id = str(getattr(event, "self_id", "") or "")
    return not (self_id and str(event.get_user_id()) == self_id)


def _base_rule(event: MessageEvent) -> bool:
    if not _not_self_message(event) or not is_allowed(event):
        return False
    user_id, _key = _chat_key(event)
    return is_superuser(user_id)


def _confirm_rule(event: MessageEvent) -> bool:
    if not _base_rule(event) or _gate is None:
        return False
    text = str(event.get_message()).strip()
    if text not in _CONFIRM_WORDS | _CANCEL_WORDS:
        return False
    user_id, key = _chat_key(event)
    return _gate.has_pending(user_id=user_id, chat_key=key)


def _input_rule(event: MessageEvent) -> bool:
    if not _base_rule(event):
        return False
    user_id, key = _chat_key(event)
    return (user_id, key) in _input_waits


_input_matcher = on_message(rule=_input_rule, priority=7, block=True)
_confirm_matcher = on_message(rule=_confirm_rule, priority=8, block=True)


@_input_matcher.handle()
async def _handle_input(event: MessageEvent):
    user_id, key = _chat_key(event)
    wait = _input_waits.pop((user_id, key), None)
    if wait is not None and not wait.future.done():
        wait.future.set_result(str(event.get_message()).strip())
    await _input_matcher.finish()


@_confirm_matcher.handle()
async def _handle_confirm(event: MessageEvent):
    user_id, key = _chat_key(event)
    text = str(event.get_message()).strip()
    if text in _CANCEL_WORDS:
        cancelled = await _gate.cancel(user_id=user_id, chat_key=key)
        await _confirm_matcher.finish(
            "已取消 MCP 操作。" if cancelled else "没有待确认的 MCP 操作。"
        )
    result = await _gate.confirm(user_id=user_id, chat_key=key)
    await _confirm_matcher.finish(result)


def _coerce_form_value(value: str, schema: dict[str, Any]) -> Any:
    kind = schema.get("type")
    if kind == "integer":
        return int(value)
    if kind == "number":
        return float(value)
    if kind == "boolean":
        if value.strip().lower() in {"true", "yes", "1", "是"}:
            return True
        if value.strip().lower() in {"false", "no", "0", "否"}:
            return False
        raise ValueError("not bool")
    return value


def _parse_form(text: str, schema: dict[str, Any]) -> dict[str, Any] | None:
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return None
    required = schema.get("required") or []
    if len(properties) == 1:
        name = next(iter(properties))
        try:
            return {name: _coerce_form_value(text, properties[name])}
        except (TypeError, ValueError):
            return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if any(name not in data for name in required):
        return None
    out: dict[str, Any] = {}
    for name, value in data.items():
        if name not in properties:
            return None
        if not isinstance(value, str):
            out[name] = value
            continue
        try:
            out[name] = _coerce_form_value(value, properties[name])
        except (TypeError, ValueError):
            return None
    return out


async def handle_elicitation(
    user_id: str, chat_key: str, params: types.ElicitRequestParams
) -> types.ElicitResult | None:
    """把服务端 elicitation 转成同一 user+chat 的 QQ 多轮问答。"""
    key = (user_id, chat_key)
    if key in _input_waits:
        return types.ElicitResult(action="cancel")
    if params.mode == "url":
        await _confirm_matcher.send(
            f"MCP 需要你打开一个外部流程：{params.message}\n"
            f"链接：{params.url}\n回复“接受”继续，取消请回复“取消”。"
        )
    else:
        await _confirm_matcher.send(
            f"MCP 请求补充信息：{params.message}\n"
            "请按请求 schema 回复；单字段可直接回复值，多字段请回复 JSON。"
        )
    loop = asyncio.get_running_loop()
    try:
        while True:
            future: asyncio.Future[str] = loop.create_future()
            _input_waits[key] = _InputWait(user_id, chat_key, future)
            try:
                text = await asyncio.wait_for(future, timeout=180)
            except TimeoutError:
                return types.ElicitResult(action="cancel")
            if text in _CANCEL_WORDS:
                return types.ElicitResult(action="cancel")
            if params.mode == "url":
                if text in {"接受", "确认接受"}:
                    return types.ElicitResult(action="accept")
                await _confirm_matcher.send("请回复“接受”或“取消”。")
                continue
            content = _parse_form(text, params.requested_schema)
            if content is None:
                await _confirm_matcher.send(
                    "回复格式不符合 schema，请重试或回复“取消”。"
                )
                continue
            return types.ElicitResult(action="accept", content=content)
    finally:
        _input_waits.pop(key, None)


async def shutdown() -> None:
    for wait in list(_input_waits.values()):
        if not wait.future.done():
            wait.future.cancel()
    _input_waits.clear()
    if _gate is not None:
        await _gate.clear()
