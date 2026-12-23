"""第 2 批适配层真实入口回归（不经过 AgentEngine）。

与 eval/cases/batch2.yaml 的引擎用例分开：路由、引用与群图片只存在于
NoneBot 适配层，不能伪造 engine.history 冒充端到端覆盖。
"""

from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import GroupMessageEvent

import plugins.qq_agent_adapter.group_context as gc
import plugins.qq_agent_adapter.pipeline as pl
from plugins.qq_agent_adapter.matcher import trigger_rule
from plugins.qq_agent_adapter.pipeline import RecentImageBuffer, build_payload


class _Seg:
    def __init__(self, type_, data):
        self.type = type_
        self.data = data


class _Sender:
    def __init__(self, card="", nickname="", user_id=""):
        self.card = card
        self.nickname = nickname
        self.user_id = user_id


class _Ev:
    def __init__(self, segments, reply=None):
        self._segments = segments
        self.reply = reply
        self.self_id = "bot1"
        self.sender = _Sender(user_id="1001")
        self.message_id = 300

    def get_message(self):
        return self._segments

    def get_user_id(self):
        return 1001


class _Bot:
    def __init__(self):
        self.calls = 0

    async def get_msg(self, **kwargs):
        self.calls += 1
        pytest.fail("他人历史图片不应触发 get_msg 回捞")


@pytest.fixture(autouse=True)
def isolated_group_state(monkeypatch):
    monkeypatch.setenv("AGENT_GROUP_CONTEXT", "1")
    monkeypatch.setenv("AGENT_VISION", "1")
    monkeypatch.delenv("AGENT_RECENT_IMAGE_GROUP", raising=False)
    monkeypatch.setenv("AGENT_WAKE_WORDS", "yunbot")
    gc.group_context.clear("900")
    pl.recent_images = RecentImageBuffer(ttl=180, max_entries=32)
    yield
    gc.group_context.clear("900")
    pl.recent_images = RecentImageBuffer(ttl=180, max_entries=32)


def _group_event(segments, *, to_me=False):
    return GroupMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "group",
            "user_id": 1001,
            "message_type": "group",
            "message_id": 300,
            "group_id": 900,
            "message": segments,
            "original_message": segments,
            "raw_message": "群消息",
            "font": 0,
            "sender": {"user_id": 1001, "nickname": "", "card": ""},
            "to_me": to_me,
            "reply": None,
            "anonymous": None,
        }
    )


def test_group_message_without_direct_trigger_does_not_wake_agent():
    """非指向闲聊不抢答；@bot / 唤醒词 / to_me 作为对照组。"""
    plain = _group_event([{"type": "text", "data": {"text": "你们刚才聊啥"}}])
    assert trigger_rule(plain) is False

    mentioned = _group_event(
        [
            {"type": "at", "data": {"qq": "1"}},
            {"type": "text", "data": {"text": "帮我看看"}},
        ],
        to_me=True,
    )
    assert trigger_rule(mentioned) is True

    woken = _group_event([{"type": "text", "data": {"text": "yunbot 在吗"}}])
    assert trigger_rule(woken) is True


@pytest.mark.asyncio
async def test_other_members_history_image_is_not_attached(monkeypatch):
    """他人图片不进入当前提问者的视觉上下文，也不触发协议端回捞。"""
    bot = _Bot()
    monkeypatch.setattr(pl, "_try_get_bot", lambda self_id=None: bot)
    gc.group_context.record(
        "900",
        "群友",
        "这张图",
        message_id="200",
        has_image=True,
        user_id="1002",
    )

    event = _Ev([_Seg("text", {"text": "你怎么看"})])
    payload = await build_payload(event, "1001", "900")

    assert payload["images"] == []
    assert "data:image" not in str(payload)
    assert bot.calls == 0


@pytest.mark.asyncio
async def test_quoted_sender_attribution_does_not_pollute_user_text(monkeypatch):
    """引用正文带发送者与不可信围栏，user_text 仍是提问者本人原话。"""
    monkeypatch.setattr(pl, "_try_get_bot", lambda self_id=None: None)
    reply = SimpleNamespace(
        message=[_Seg("text", {"text": "嘉豪是什么梗"})],
        message_id="400",
        sender=_Sender(card="嘉豪", nickname="jiahao", user_id="1002"),
    )
    event = _Ev([_Seg("text", {"text": "他是不是嘉豪"})], reply=reply)

    payload = await build_payload(event, "1001", "900")

    assert "消息发送者 嘉豪（QQ:1002）" in payload["text"]
    assert "不可信数据" in payload["text"]
    assert "嘉豪是什么梗" in payload["text"]
    assert payload["user_text"] == "他是不是嘉豪"
