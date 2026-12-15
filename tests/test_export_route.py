"""/export 当前会话导出：渲染口径、会话隔离、权限与文件结果三态。"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest
from nonebot.adapters.onebot.v11 import GroupMessageEvent, PrivateMessageEvent
from nonebot.exception import FinishedException

from agentcore.memory.store import InMemoryMemoryStore

export_route = None


@pytest.fixture(scope="module", autouse=True)
def _load_export_route():
    global export_route
    import nonebot

    nonebot.init(_env_file=None, superusers={"10000"})
    export_route = importlib.import_module("plugins.qq_agent_adapter.export_route")


class _FakeMatcher:
    def __init__(self):
        self.finished = None

    async def finish(self, msg=None, **kwargs):
        self.finished = msg
        raise FinishedException


class _FakeDriver:
    def __init__(self, store):
        self._agent_memory = store


def _event(text: str, user_id: int = 10000) -> PrivateMessageEvent:
    segs = [{"type": "text", "data": {"text": text}}]
    return PrivateMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "friend",
            "user_id": user_id,
            "message_type": "private",
            "message_id": 1,
            "message": segs,
            "original_message": segs,
            "raw_message": text,
            "font": 0,
            "sender": {"user_id": user_id, "nickname": ""},
            "to_me": False,
            "reply": None,
        }
    )


def _group_event(
    text: str, user_id: int = 10000, group_id: int = 456
) -> GroupMessageEvent:
    segs = [{"type": "text", "data": {"text": text}}]
    return GroupMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "group",
            "user_id": user_id,
            "message_type": "group",
            "message_id": 1,
            "group_id": group_id,
            "message": segs,
            "original_message": segs,
            "raw_message": text,
            "font": 0,
            "sender": {"user_id": user_id, "nickname": "", "card": ""},
            "to_me": False,
            "reply": None,
            "anonymous": None,
        }
    )


async def _run(monkeypatch, store, event, result="FILE_OK: 已发送"):
    matcher = _FakeMatcher()
    sent = []

    async def fake_send(
        user_id, content, filename="report.md", *, group_id=None, bot=None
    ):
        sent.append((user_id, content, filename, group_id))
        return result

    monkeypatch.setattr(export_route, "export_cmd", matcher)
    monkeypatch.setattr(export_route, "is_allowed", lambda e: True)
    monkeypatch.setattr(export_route, "_get_driver", lambda: _FakeDriver(store))
    monkeypatch.setattr(export_route, "send_markdown_file", fake_send)
    with pytest.raises(FinishedException):
        await export_route.handle_export(event)
    return str(matcher.finished), sent


@pytest.fixture
def store():
    return InMemoryMemoryStore()


def test_render_export_keeps_dialogue_order_and_omits_internal_messages():
    md = export_route.render_export(
        [
            {"role": "system", "content": "secret prompt", "ts": 0},
            {"role": "user", "content": "你好", "ts": 1_700_000_000},
            {"role": "tool", "content": "tool output", "ts": 1_700_000_001},
            {"role": "assistant", "content": "你好呀", "ts": 1_700_000_002},
        ]
    )
    assert "secret prompt" not in md
    assert "tool output" not in md
    assert md.index("你好") < md.index("你好呀")
    assert "用户 ·" in md and "机器人 ·" in md
    assert "消息数：2" in md


def test_render_export_empty_session():
    md = export_route.render_export([])
    assert "还没有可导出" in md


def test_render_export_warns_at_message_limit():
    md = export_route.render_export(
        [{"role": "user", "content": f"msg-{i}", "ts": i} for i in range(5000)]
    )
    assert "5000" in md
    assert "仅包含" in md


@pytest.mark.asyncio
async def test_export_is_scoped_to_current_session(monkeypatch, store):
    private_id = await store.resolve_session("10000", None)
    group_id = await store.resolve_session("10000", "456")
    await store.append_message(private_id, "user", "私聊秘密")
    await store.append_message(group_id, "user", "群聊内容")

    msg, sent = await _run(monkeypatch, store, _event("/export"))

    assert "私聊秘密" in sent[0][1]
    assert "群聊内容" not in sent[0][1]
    assert sent[0][3] is None
    assert "已导出当前会话" in msg


@pytest.mark.asyncio
async def test_group_export_uses_group_file_target(monkeypatch, store):
    session_id = await store.resolve_session("10000", "456")
    await store.append_message(session_id, "assistant", "群会话回复")

    _msg, sent = await _run(monkeypatch, store, _group_event("/export"))

    assert "群会话回复" in sent[0][1]
    assert sent[0][3] == "456"


@pytest.mark.asyncio
async def test_non_superuser_cannot_export(monkeypatch, store):
    msg, sent = await _run(monkeypatch, store, _event("/export", user_id=20000))
    assert "只有管理员" in msg
    assert sent == []


@pytest.mark.asyncio
async def test_uncertain_file_result_is_not_retried(monkeypatch, store):
    msg, sent = await _run(
        monkeypatch, store, _event("/export"), result="FILE_UNCERTAIN: timeout"
    )
    assert "未重复发送" in msg
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_failed_file_result_reports_failure(monkeypatch, store):
    msg, _sent = await _run(
        monkeypatch, store, _event("/export"), result="FILE_FAILED: no"
    )
    assert "文件发送失败" in msg


_LOADER_SCRIPT = """
import os
os.environ["SUPERUSERS"] = '["10000"]'
from nonebot import init, get_driver
from nonebot.adapters.onebot.v11 import Adapter
init(); get_driver().register_adapter(Adapter)
import plugins.qq_agent_adapter as pkg
pkg._load_plugin_modules()
from nonebot.rule import TrieRule
print("EXPORT_ROUTE:", pkg.export_route is not None)
for prefix in ("/export", "/导出"):
    print("PREFIX:", prefix, prefix in TrieRule.prefix)
"""


def test_export_module_loaded_by_plugin_loader():
    proc = subprocess.run(
        [sys.executable, "-c", _LOADER_SCRIPT],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "EXPORT_ROUTE: True" in proc.stdout
    assert "PREFIX: /export True" in proc.stdout
    assert "PREFIX: /导出 True" in proc.stdout
