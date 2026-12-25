"""飞书群统计采集、群命令与个人点评测试（全替身，不访问真实飞书）。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from agentcore import groupstats
from agentcore.groupstats import ranking
from agentcore.groupstats.config import allowed_groups, blocked_users
from agentcore.groupstats.store import InMemoryStatsStore
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from plugins.feishu_agent_adapter import group_stats as feishu_stats
from plugins.feishu_agent_adapter import inbound as inbound_mod
from plugins.feishu_agent_adapter.handler import FeishuMessageHandler, chat_key


class _FakeChannel:
    def __init__(self, *, raises=False):
        self.sent: list[tuple] = []
        self.raises = raises

    async def send(self, receive_id, message, opts=None):
        self.sent.append((receive_id, message, opts))
        if self.raises:
            raise TimeoutError("send timeout")
        return SimpleNamespace(success=True, message_id="m1", chunk_ids=None)


class _FakeLLM:
    def __init__(self):
        self.calls = []

    async def chat(self, messages, max_tokens=None):
        self.calls.append(messages)
        return {"choices": [{"message": {"content": "锐评内容"}}]}


def _inbound(
    text: str,
    *,
    user: str = "ou_member",
    chat: str = "oc_ok",
    msg_id: str = "m1",
    mentions=None,
    content_text: str | None = None,
):
    return SimpleNamespace(
        id=msg_id,
        create_time=1_700_000_000_000,
        conversation=SimpleNamespace(chat_id=chat, chat_type="group"),
        sender=SimpleNamespace(
            open_id=user,
            display_name="群友",
            is_bot=False,
        ),
        mentions=list(mentions or []),
        mentioned_bot=False,
        mentioned_all=False,
        reply=None,
        content=SimpleNamespace(kind="text", text=text),
        content_text=text if content_text is None else content_text,
        resources=[],
    )


@pytest.fixture
def store():
    value = InMemoryStatsStore()
    return value


@pytest.fixture(autouse=True)
def _stats_env(monkeypatch):
    monkeypatch.setenv("AGENT_GROUP_STATS", "1")
    monkeypatch.setenv("ALLOWED_GROUPS", "")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_ok")
    monkeypatch.setenv("AGENT_GROUP_STATS_ALLOWED_GROUPS", "")
    monkeypatch.setenv("AGENT_GROUP_STATS_BLOCKED_USERS", "")
    monkeypatch.setenv("AGENT_GROUP_STATS_CMD_COOLDOWN", "0")
    monkeypatch.setenv("AGENT_GROUP_STATS_REVIEW_COOLDOWN", "0")
    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_owner")
    monkeypatch.setenv("FEISHU_BLOCKED_USERS", "")
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    monkeypatch.setattr(groupstats, "_collector", None)


def test_allowed_groups_unions_feishu_and_can_narrow(monkeypatch):
    monkeypatch.setenv("ALLOWED_GROUPS", "111,222")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_ok,oc_other")
    assert allowed_groups() == frozenset(
        {"111", "222", "feishu-group:oc_ok", "feishu-group:oc_other"}
    )
    monkeypatch.setenv(
        "AGENT_GROUP_STATS_ALLOWED_GROUPS", "111,feishu-group:oc_ok,oc_escape"
    )
    assert allowed_groups() == frozenset({"111", "feishu-group:oc_ok"})


def test_blocked_users_accepts_feishu_ids(monkeypatch):
    monkeypatch.setenv("AGENT_GROUP_STATS_BLOCKED_USERS", "90001,feishu:ou_bot,１２３")
    assert blocked_users() == frozenset({"90001", "feishu:ou_bot"})


@pytest.mark.asyncio
async def test_group_message_is_collected_into_feishu_stats(store):
    collector = groupstats.configure(store)
    assert collector is not None
    inbound = _inbound("今天聊聊服务器")
    inbound.create_time = int(time.time() * 1000)
    parsed = inbound_mod.analyze_inbound(inbound, bot_open_id="ou_bot")
    assert parsed is not None
    await inbound_mod.record_group_context(parsed)
    await collector.flush()
    rows = await store.user_ranking("feishu-group:oc_ok", *ranking.rolling_7d(), 5)
    assert [(row["user_id"], row["msgs"]) for row in rows] == [("feishu:ou_member", 1)]


@pytest.mark.asyncio
async def test_forwarded_message_is_not_collected(store):
    collector = groupstats.configure(store)
    raw = "<forwarded_messages>历史内容</forwarded_messages> 转发注解"
    parsed = inbound_mod.analyze_inbound(
        _inbound(raw, content_text=raw), bot_open_id="ou_bot"
    )
    await inbound_mod.record_group_context(parsed)
    await collector.flush()
    rows = await store.user_ranking("feishu-group:oc_ok", *ranking.rolling_7d(), 5)
    assert rows == []


def test_group_stats_command_triggers_without_mention():
    parsed = inbound_mod.analyze_inbound(_inbound("/发言榜"), bot_open_id="ou_bot")
    assert parsed is not None
    assert parsed.trigger is True
    assert parsed.command == "/发言榜"
    parsed2 = inbound_mod.analyze_inbound(_inbound("/词云 本周"), bot_open_id="ou_bot")
    assert parsed2 is not None and parsed2.command == "/词云"


async def _seed_rank(store):
    start, end = ranking.previous_week()
    day = start
    await store.upsert_daily(
        [
            {
                "group_id": "feishu-group:oc_ok",
                "user_id": f"feishu:u{index}",
                "day": day,
                "nickname": f"群友{index}",
                "msgs": msgs,
                "chars": msgs * 8,
                "hours": {20: msgs},
            }
            for index, msgs in enumerate((10, 5, 2), 1)
        ]
    )
    await store.upsert_words(
        [
            {
                "group_id": "feishu-group:oc_ok",
                "day": day,
                "word": "服务器",
                "count": 9,
            }
        ]
    )
    return start


@pytest.mark.asyncio
async def test_handler_sends_rank_image_without_at(store):
    await _seed_rank(store)
    channel = _FakeChannel()
    runtime = SimpleNamespace(stats_store=store, engine=None)
    handler = FeishuMessageHandler(runtime, channel=channel)
    await handler.handle_message(_inbound("/发言榜"))
    assert len(channel.sent) == 1
    assert getattr(channel.sent[0][1], "kind", "") == "image"


@pytest.mark.asyncio
async def test_handler_rank_image_waits_behind_same_chat_queue(store):
    await _seed_rank(store)
    channel = _FakeChannel()
    runtime = SimpleNamespace(stats_store=store, engine=None)
    handler = FeishuMessageHandler(runtime, channel=channel)
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_text():
        started.set()
        await release.wait()
        return None

    queue = handler.outbound_queue
    blocker = asyncio.create_task(
        queue.submit(chat_key("feishu:ou_member", "feishu-group:oc_ok"), blocking_text)
    )
    await started.wait()
    task = asyncio.create_task(handler.handle_message(_inbound("/发言榜")))
    try:
        await asyncio.sleep(0.02)
        assert channel.sent == []
    finally:
        release.set()
        await blocker
        await task
    assert len(channel.sent) == 1
    assert getattr(channel.sent[0][1], "kind", "") == "image"


@pytest.mark.asyncio
async def test_handler_rank_uncertain_image_is_not_retried(store):
    await _seed_rank(store)
    channel = _FakeChannel(raises=True)
    runtime = SimpleNamespace(stats_store=store, engine=None)
    handler = FeishuMessageHandler(runtime, channel=channel)
    await handler.handle_message(_inbound("/发言榜"))
    assert len(channel.sent) == 1


@pytest.mark.asyncio
async def test_cloud_text_fallback_reuses_filtered_words(store, monkeypatch):
    """L2（REVIEW-fe52b46..workdir）：图片失败降级不得输出虚词。"""
    start, _ = ranking.rolling_7d()
    await store.upsert_words(
        [
            {
                "group_id": "feishu-group:oc_ok",
                "day": start,
                "word": "服务器",
                "count": 9,
            },
            {
                "group_id": "feishu-group:oc_ok",
                "day": start,
                "word": "的",
                "count": 20,
            },
        ]
    )
    monkeypatch.setattr(feishu_stats, "render_cloud_png", lambda *args, **kwargs: None)
    parsed = inbound_mod.analyze_inbound(_inbound("/词云"), bot_open_id="ou_bot")
    result = await feishu_stats.handle_command(
        parsed, channel=_FakeChannel(), store=store
    )
    assert "服务器" in result
    assert "的(" not in result


@pytest.mark.asyncio
async def test_feishu_review_skill_self_only_and_card(store):
    start, _ = ranking.previous_week()
    await store.upsert_daily(
        [
            {
                "group_id": "feishu-group:oc_ok",
                "user_id": "feishu:ou_member",
                "day": start,
                "nickname": "群友",
                "msgs": 15,
                "chars": 120,
                "hours": {20: 15},
            }
        ]
    )
    registry = SkillRegistry(
        permission_checker=PermissionChecker(
            superusers={"feishu:ou_owner"},
            allowed_groups={"feishu-group:oc_ok"},
            default_permission="public",
        )
    )
    channel = _FakeChannel()
    llm = _FakeLLM()
    feishu_stats.register_review_skill(registry, store, llm, lambda: channel)
    schemas = registry.get_schemas(
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
    )
    assert "my_group_review" in {item["function"]["name"] for item in schemas}
    out = await registry.execute(
        "my_group_review",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
    )
    assert "看图" in out
    assert len(llm.calls) == 1
    assert len(channel.sent) == 1
    assert getattr(channel.sent[0][1], "kind", "") == "image"


@pytest.mark.asyncio
async def test_same_review_skill_keeps_both_platform_handlers(store):
    registry = SkillRegistry(
        permission_checker=PermissionChecker(
            superusers={"u1"},
            allowed_groups={"456"},
            default_permission="public",
        )
    )

    @registry.register(
        "my_group_review",
        "platform dispatch test",
        {"type": "object", "properties": {}},
        platforms=frozenset({"feishu"}),
        merge_platforms=True,
    )
    async def feishu_handler(**kwargs):
        return "feishu"

    @registry.register(
        "my_group_review",
        "platform dispatch test",
        {"type": "object", "properties": {}},
        platforms=frozenset({"qq"}),
        merge_platforms=True,
    )
    async def qq_handler(**kwargs):
        return "qq"

    assert (
        await registry.execute(
            "my_group_review", user_id="u1", group_id="456", platform="feishu"
        )
        == "feishu"
    )
    assert (
        await registry.execute(
            "my_group_review", user_id="u1", group_id="456", platform="qq"
        )
        == "qq"
    )


@pytest.mark.asyncio
async def test_review_insufficient_data_does_not_call_llm(store):
    registry = SkillRegistry(
        permission_checker=PermissionChecker(
            superusers={"feishu:ou_owner"},
            allowed_groups={"feishu-group:oc_ok"},
            default_permission="public",
        )
    )
    channel = _FakeChannel()
    llm = _FakeLLM()
    feishu_stats.register_review_skill(registry, store, llm, lambda: channel)
    out = await registry.execute(
        "my_group_review",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
    )
    assert "发言较少" in out
    assert llm.calls == [] and channel.sent == []
