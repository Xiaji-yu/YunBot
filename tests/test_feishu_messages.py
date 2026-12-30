"""飞书入站/出站/防抖/引擎调用行为测试（全 FakeChannel，不访问真实飞书）。"""

from __future__ import annotations

import asyncio
import importlib
import json
from types import SimpleNamespace

import pytest

from plugins.agent_runtime.acl_common import DENY_MESSAGE
from plugins.agent_runtime.group_context import group_context
from plugins.feishu_agent_adapter import acl as feishu_acl_mod
from plugins.feishu_agent_adapter import handler as handler_mod
from plugins.feishu_agent_adapter import inbound as inbound_mod
from plugins.feishu_agent_adapter import outbound as outbound_mod


class _FakeChannel:
    def __init__(self):
        self.sent: list[tuple] = []
        self.download_calls: list[tuple] = []
        self.fetch_calls: list[str] = []
        self.download_result = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        self.download_error: Exception | None = None
        self.download_delay = 0.0
        self.fetch_result = {
            "data": {
                "items": [
                    {
                        "body": {"content": json.dumps({"text": "回源文本"})},
                        "sender": {"id": "ou_src"},
                    }
                ]
            }
        }
        self.fetch_error: Exception | None = None
        self.send_result = SimpleNamespace(
            success=True, message_id="m1", chunk_ids=None
        )
        self.send_error: Exception | None = None

    async def download_resource(self, file_key, resource_type="image", message_id=None):
        self.download_calls.append((file_key, resource_type, message_id))
        if self.download_delay:
            await asyncio.sleep(self.download_delay)
        if self.download_error is not None:
            raise self.download_error
        return self.download_result

    async def fetch_message(self, message_id):
        self.fetch_calls.append(message_id)
        if self.fetch_error is not None:
            raise self.fetch_error
        return self.fetch_result

    async def send(self, receive_id, message, opts=None):
        self.sent.append((receive_id, message, opts))
        if self.send_error is not None:
            raise self.send_error
        return self.send_result


class _FakeEngine:
    def __init__(self, reply="回答", *, exc=None, delay=0.0):
        self.calls: list[dict] = []
        self.reply = reply
        self.exc = exc
        self.delay = delay

    async def run(self, context, text, extra_images=None, extraction_text=None):
        self.calls.append(
            {
                "context": dict(context),
                "text": text,
                "extra_images": extra_images,
                "extraction_text": extraction_text,
            }
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc is not None:
            raise self.exc
        return self.reply


def _inbound(
    text="你好",
    *,
    user="ou_member",
    chat="oc_ok",
    chat_type="p2p",
    mentions=None,
    content_text=None,
    resources=None,
    reply=None,
    sender_name="张三",
    sender_is_bot=False,
    mentioned_bot=False,
    mentioned_all=False,
    msg_id="m1",
):
    return SimpleNamespace(
        id=msg_id,
        create_time=1_700_000_000_000,
        conversation=SimpleNamespace(chat_id=chat, chat_type=chat_type),
        sender=SimpleNamespace(
            open_id=user,
            display_name=sender_name,
            is_bot=sender_is_bot,
        ),
        mentions=list(mentions or []),
        mentioned_bot=mentioned_bot,
        mentioned_all=mentioned_all,
        reply=reply,
        content=SimpleNamespace(kind="text", text=text),
        content_text=text if content_text is None else content_text,
        resources=list(resources or []),
    )


def _mention(key, open_id, name="", is_bot=False):
    return SimpleNamespace(key=key, open_id=open_id, name=name, is_bot=is_bot)


@pytest.fixture
def feishu_env(monkeypatch, tmp_path):
    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_su")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_ok")
    monkeypatch.setenv("FEISHU_BLOCKED_USERS", "ou_bad")
    monkeypatch.setenv("AGENT_WAKE_WORDS", "yunbot")
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    monkeypatch.setenv("AGENT_GROUP_CONTEXT", "1")
    monkeypatch.setenv("AGENT_GROUP_CONTEXT_LINES", "10")
    monkeypatch.setenv("AGENT_OUTBOX_FILE", str(tmp_path / "outbox.jsonl"))
    monkeypatch.setenv("AGENT_VISION", "1")
    monkeypatch.setenv("AGENT_VISION_MAX_IMAGE_KB", "64")
    monkeypatch.setenv("AGENT_VISION_TOTAL_KB", "128")
    # 清理隔离的群上下文键
    for key in ("feishu-group:oc_ok", "feishu-group:oc_other", "feishu-group:oc_ctx"):
        group_context.clear(key)
    return importlib.reload(feishu_acl_mod)


def _make_handler(monkeypatch, engine, channel, **kw):
    return handler_mod.FeishuMessageHandler(
        engine=engine,
        channel=channel,
        bot_open_id_getter=lambda: "ou_bot",
        **kw,
    )


@pytest.mark.asyncio
async def test_private_superuser_context_and_deny_semantics(feishu_env, monkeypatch):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    inbound = _inbound(
        "@_user_1 你好",
        user="ou_su",
        chat="p_chat",
        chat_type="p2p",
        mentions=[
            _mention("@_user_1", "ou_bot", "云崽", is_bot=True),
            _mention("@_user_2", "ou_friend", "李四"),
        ],
        sender_name="超管",
    )
    # mention key 拼接用真实两个 key
    inbound.content_text = "@_user_1 @_user_2 你好"
    await handler.handle_message(inbound)
    assert len(engine.calls) == 1
    call = engine.calls[0]
    ctx = call["context"]
    assert ctx == {
        "platform": "feishu",
        "user_id": "feishu:ou_su",
        "group_id": None,
        "self_id": "feishu:ou_bot",
        "sender_card": "超管",
        "is_superuser": True,
        "trusted_channel": True,
    }
    assert call["extraction_text"] == "@李四 你好"
    assert "@_user" not in call["text"]
    receive_id, message, opts = channel.sent[0]
    assert receive_id == "ou_su"
    assert opts.receive_id_type == "open_id"
    assert opts.reply_target_gone == "fresh"
    assert opts.reply_to == "m1"
    assert message.text == "回答"

    # 未授权私聊 -> 统一 deny 文案
    channel.sent.clear()
    engine.calls.clear()
    await handler.handle_message(_inbound("你好", user="ou_member", chat="p_m"))
    assert engine.calls == []
    assert len(channel.sent) == 1
    assert channel.sent[0][1].text == DENY_MESSAGE

    # 黑名单普通用户 -> 静默
    channel.sent.clear()
    await handler.handle_message(_inbound("你好", user="ou_bad", chat="p_b"))
    assert channel.sent == []


@pytest.mark.asyncio
async def test_group_context_recorded_before_acl_and_trigger_rules(
    feishu_env, monkeypatch, caplog
):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)

    # 非白名单群普通消息：先记录群上下文，不触发、不回复
    await handler.handle_message(
        _inbound("大家下午好", user="ou_member", chat="oc_other", chat_type="group")
    )
    assert engine.calls == [] and channel.sent == []
    rows = group_context.snapshot("feishu-group:oc_other")
    assert rows and rows[-1]["text"] == "大家下午好"

    # 非白名单群 @bot -> 统一 deny
    await handler.handle_message(
        _inbound(
            "@_user_1 在吗",
            user="ou_member",
            chat="oc_other",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", "机器人", is_bot=True)],
        )
    )
    assert engine.calls == []
    assert channel.sent and channel.sent[-1][1].text == DENY_MESSAGE

    # 黑名单用户 @bot：静默但已入群上下文
    channel.sent.clear()
    await handler.handle_message(
        _inbound(
            "@_user_1 你好",
            user="ou_bad",
            chat="oc_ok",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", "机器人", is_bot=True)],
        )
    )
    assert channel.sent == []
    rows = group_context.snapshot("feishu-group:oc_ok")
    assert any(r["text"] == "你好" for r in rows)

    # 白名单群普通成员 @bot -> 触发
    inbound = _inbound(
        "@_user_1 帮我看一下",
        user="ou_member",
        chat="oc_ok",
        chat_type="group",
        mentions=[_mention("@_user_1", "ou_bot", "机器人", is_bot=True)],
    )
    await handler.handle_message(inbound)
    assert len(engine.calls) == 1
    ctx = engine.calls[0]["context"]
    assert ctx["user_id"] == "feishu:ou_member"
    assert ctx["group_id"] == "feishu-group:oc_ok"
    assert ctx["is_superuser"] is False
    assert ctx["trusted_channel"] is False
    receive_id, _message, opts = channel.sent[-1]
    assert receive_id == "oc_ok" and opts.receive_id_type == "chat_id"

    # 唤醒词触发（普通成员）
    channel.sent.clear()
    engine.calls.clear()
    await handler.handle_message(
        _inbound("yunbot 今天天气", user="ou_member", chat="oc_ok", chat_type="group")
    )
    assert len(engine.calls) == 1
    assert engine.calls[0]["extraction_text"] == "今天天气"
    # 未授权群/黑名单日志不含正文
    assert "大家下午好" not in caplog.text


def _reaction_channel(monkeypatch, channel, *, remove_gate=None):
    adds: list[tuple[str, str]] = []
    removes: list[tuple[str, str]] = []

    async def add_reaction(message_id, emoji_type):
        adds.append((message_id, emoji_type))
        return SimpleNamespace(
            success=True, raw={"code": 0, "data": {"reaction_id": f"r_{len(adds)}"}}
        )

    async def remove_reaction(message_id, reaction_id):
        removes.append((message_id, reaction_id))
        if remove_gate is not None:
            await remove_gate.wait()

    monkeypatch.setattr(channel, "add_reaction", add_reaction, raising=False)
    monkeypatch.setattr(channel, "remove_reaction", remove_reaction, raising=False)
    return adds, removes


@pytest.mark.asyncio
async def test_presence_uses_final_merged_anchor_and_acl_gates(feishu_env, monkeypatch):
    monkeypatch.setenv("FEISHU_PRESENCE", "1")
    monkeypatch.setenv("AGENT_GROUP_CONTEXT", "0")
    monkeypatch.setenv("AGENT_DEBOUNCE", "0.02")
    channel = _FakeChannel()
    adds, removes = _reaction_channel(monkeypatch, channel)
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)

    await handler.handle_message(
        _inbound(
            "@_user_1 你好",
            user="ou_member",
            chat="oc_ok",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", is_bot=True)],
        )
    )
    await handler.handle_message(
        _inbound(
            "@_user_1 世界",
            user="ou_member",
            chat="oc_ok",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", is_bot=True)],
            msg_id="m2",
        )
    )
    for _ in range(100):
        if channel.sent:
            break
        await asyncio.sleep(0.005)
    assert adds == [("m2", "TERMINATING")]
    assert removes == [("m2", "r_1")]
    assert engine.calls[0]["text"] == "你好\n世界"

    # ACL 拒绝、非触发群消息、空消息均不占用处理中表情。
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    await handler.handle_message(_inbound("被拒绝", user="ou_bad", chat="oc_ok"))
    await handler.handle_message(
        _inbound("闲聊", user="ou_member", chat="oc_ok", chat_type="group")
    )
    await handler.handle_message(_inbound("   ", chat="p_empty"))
    assert adds == [("m2", "TERMINATING")]


@pytest.mark.asyncio
async def test_presence_resolves_channel_from_production_getter(
    feishu_env, monkeypatch
):
    monkeypatch.setenv("FEISHU_PRESENCE", "1")
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    channel = _FakeChannel()
    adds, removes = _reaction_channel(monkeypatch, channel)
    handler = _make_handler(
        monkeypatch, _FakeEngine(), None, channel_getter=lambda: channel
    )
    await handler.handle_message(_inbound(user="ou_su"))
    assert adds == [("m1", "TERMINATING")]
    assert removes == [("m1", "r_1")]


@pytest.mark.asyncio
async def test_presence_disabled_makes_no_reaction_calls(feishu_env, monkeypatch):
    monkeypatch.setenv("FEISHU_PRESENCE", "0")
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    channel = _FakeChannel()
    adds, removes = _reaction_channel(monkeypatch, channel)
    handler = _make_handler(monkeypatch, _FakeEngine(), channel)
    await handler.handle_message(_inbound())
    assert channel.sent
    assert adds == removes == []


@pytest.mark.asyncio
async def test_presence_cleanup_does_not_extend_turn_timeout_and_close_drains(
    feishu_env, monkeypatch
):
    monkeypatch.setenv("FEISHU_PRESENCE", "1")
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    monkeypatch.setenv("AGENT_TURN_TIMEOUT", "0.1")
    channel = _FakeChannel()
    remove_gate = asyncio.Event()
    adds, removes = _reaction_channel(monkeypatch, channel, remove_gate=remove_gate)

    class SlowEngine:
        entered = False

        async def run(self, *args, **kwargs):
            self.entered = True
            await asyncio.sleep(10)

    engine = SlowEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    # 生产环境 transport 启动时已导入 SDK；此处预热，避免把首次同步导入
    # lark_oapi.channel 的耗时误算成表情清理延长了回合时限。
    import lark_oapi.channel  # noqa: F401

    loop = asyncio.get_running_loop()
    started = loop.time()
    await asyncio.wait_for(handler.handle_message(_inbound(user="ou_su")), timeout=0.5)
    assert loop.time() - started < 0.3
    assert adds == [("m1", "TERMINATING")]
    assert removes == [("m1", "r_1")]  # 已发起，不必等 SDK 返回
    assert channel.sent and "[echo] 你好" in channel.sent[-1][1].text

    remove_gate.set()
    assert await handler.close(timeout=1)


@pytest.mark.asyncio
async def test_group_empty_ping_and_private_empty_reply(feishu_env, monkeypatch):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    await handler.handle_message(
        _inbound(
            "@_user_1",
            user="ou_member",
            chat="oc_ok",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", "机器人", is_bot=True)],
        )
    )
    assert engine.calls == []
    assert channel.sent[-1][1].text == handler_mod.PING_REPLY

    channel.sent.clear()
    await handler.handle_message(_inbound("", user="ou_su", chat="p_su"))
    assert engine.calls == []
    assert channel.sent[-1][1].text == handler_mod.EMPTY_REPLY


@pytest.mark.asyncio
async def test_ignore_self_bot_and_non_chat_conversations(feishu_env, monkeypatch):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    await handler.handle_message(_inbound("hi", user="ou_bot", chat="p"))
    await handler.handle_message(
        _inbound("hi", user="ou_x", chat="p", sender_is_bot=True)
    )
    await handler.handle_message(
        _inbound("hi", user="ou_member", chat="topic1", chat_type="topic")
    )
    await handler.handle_message(
        _inbound("hi", user="ou_member", chat="unknown", chat_type="unknown")
    )
    assert engine.calls == [] and channel.sent == []


@pytest.mark.asyncio
async def test_images_download_validation_and_failure_degrade(
    feishu_env, monkeypatch, caplog
):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    resources = [
        SimpleNamespace(type="image", file_key="img_ok"),
        SimpleNamespace(type="file", file_key="file_no", file_name="a.pdf"),
        SimpleNamespace(type="audio", file_key="audio_no"),
    ]
    inbound = _inbound(
        '看图 <file key="file_no" name="a.pdf"/>',
        user="ou_su",
        chat="p",
        chat_type="p2p",
        resources=resources,
    )
    await handler.handle_message(inbound)
    assert channel.download_calls == [("img_ok", "image", "m1")]
    call = engine.calls[-1]
    assert call["extra_images"] and call["extra_images"][0].startswith(
        "data:image/png;base64,"
    )
    assert "已随消息发送给模型识图" in call["text"]
    assert "<file" not in call["text"]

    # 下载失败 → 降级文本回合（不因空文本误判 EMPTY_REPLY）
    channel.download_calls.clear()
    channel.download_error = RuntimeError("bearer secret=xyz")
    engine.calls.clear()
    channel.sent.clear()
    await handler.handle_message(
        _inbound(
            "",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            resources=[SimpleNamespace(type="image", file_key="img_fail")],
        )
    )
    assert len(engine.calls) == 1
    assert engine.calls[0]["extra_images"] is None
    assert "下载失败" in engine.calls[0]["text"]
    assert "secret=xyz" not in caplog.text

    # 魔数不合法
    channel.download_error = None
    channel.download_result = b"not an image"
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "看",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            resources=[SimpleNamespace(type="image", file_key="img_bad")],
        )
    )
    assert engine.calls[0]["extra_images"] is None
    assert "不是可识别的图片格式" in engine.calls[0]["text"]

    # 超出单图预算
    channel.download_result = b"\x89PNG\r\n\x1a\n" + b"x" * (70 * 1024)
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "看大图",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            resources=[SimpleNamespace(type="image", file_key="img_big")],
        )
    )
    assert engine.calls[0]["extra_images"] is None
    assert "超出识图大小预算" in engine.calls[0]["text"]

    # 下载超时
    monkeypatch.setattr(inbound_mod, "DOWNLOAD_TIMEOUT_SECONDS", 0.02)
    channel.download_result = b"\x89PNG\r\n\x1a\n" + b"0" * 16
    channel.download_delay = 0.2
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "看慢图",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            resources=[SimpleNamespace(type="image", file_key="img_slow")],
        )
    )
    assert engine.calls[0]["extra_images"] is None


@pytest.mark.asyncio
async def test_images_are_not_downloaded_when_vision_disabled(feishu_env, monkeypatch):
    monkeypatch.setenv("AGENT_VISION", "0")
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    await handler.handle_message(
        _inbound(
            "看",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            resources=[SimpleNamespace(type="image", file_key="img_off")],
        )
    )
    assert channel.download_calls == []
    assert engine.calls[0]["extra_images"] is None
    assert "识图功能未开启" in engine.calls[0]["text"]


@pytest.mark.asyncio
async def test_sync_image_download_is_called_once(feishu_env):
    class _SyncChannel:
        def __init__(self):
            self.calls = 0

        def download_resource(self, file_key, resource_type="image", message_id=None):
            self.calls += 1
            return b"\x89PNG\r\n\x1a\n" + b"0" * 16

    channel = _SyncChannel()
    notes: list[str] = []
    images = await inbound_mod.download_images(
        _inbound(resources=[SimpleNamespace(type="image", file_key="img_sync")]),
        [SimpleNamespace(type="image", file_key="img_sync")],
        channel,
        notes,
    )
    assert channel.calls == 1
    assert images and images[0].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_quote_text_fetch_truncate_self_anchor_and_extraction(
    feishu_env, monkeypatch
):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    long_quote = "引" * 350
    await handler.handle_message(
        _inbound(
            "你怎么看",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            reply=SimpleNamespace(message_id="q1", text=long_quote, sender_id="ou_src"),
        )
    )
    call = engine.calls[-1]
    assert "----- 引用消息开始" in call["text"]
    assert "引" * 300 in call["text"]
    assert "引" * 301 not in call["text"]
    assert "ou_src" in call["text"]
    assert "引用" not in call["extraction_text"]
    assert call["extraction_text"] == "你怎么看"

    # 缺文本时 fetch_message 限时补取
    channel.fetch_calls.clear()
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "解读一下",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            reply=SimpleNamespace(message_id="q2", text=None, sender_id=None),
        )
    )
    assert channel.fetch_calls == ["q2"]
    call = engine.calls[-1]
    assert "回源文本" in call["text"] and "ou_src" in call["text"]
    assert "回源文本" not in call["extraction_text"]

    # 自身消息锚点
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "你刚才说的",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            reply=SimpleNamespace(
                message_id="q3", text="我之前的回答", sender_id="ou_bot"
            ),
        )
    )
    assert "这条是你自己之前发的" in engine.calls[-1]["text"]

    # 回源失败忽略引用继续
    channel.fetch_error = RuntimeError("network down")
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "继续问",
            user="ou_su",
            chat="p",
            chat_type="p2p",
            reply=SimpleNamespace(message_id="q4", text="", sender_id="ou_src"),
        )
    )
    assert "引用消息开始" not in engine.calls[-1]["text"]
    assert engine.calls[-1]["extraction_text"] == "继续问"


@pytest.mark.asyncio
async def test_group_context_injected_only_without_reply_and_excluded_from_extraction(
    feishu_env, monkeypatch
):
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    await handler.handle_message(
        _inbound(
            "群友刚才说的话",
            user="ou_member",
            chat="oc_ok",
            chat_type="group",
            msg_id="ctx1",
        )
    )
    # 群聊未触发只记录
    await handler.handle_message(
        _inbound(
            "@_user_1 他们刚才聊了什么",
            user="ou_member",
            chat="oc_ok",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", "机器人", is_bot=True)],
        )
    )
    call = engine.calls[-1]
    assert "最近的群聊消息" in call["text"]
    assert "群友刚才说的话" in call["text"]
    assert "群友刚才说的话" not in call["extraction_text"]
    assert call["extraction_text"] == "他们刚才聊了什么"

    # 带引用时不注入群上下文
    engine.calls.clear()
    await handler.handle_message(
        _inbound(
            "@_user_1 解释下",
            user="ou_member",
            chat="oc_ok",
            chat_type="group",
            mentions=[_mention("@_user_1", "ou_bot", "机器人", is_bot=True)],
            reply=SimpleNamespace(
                message_id="q9", text="被引用内容", sender_id="ou_src"
            ),
        )
    )
    assert "引用消息开始" in engine.calls[-1]["text"]
    assert "最近的群聊消息" not in engine.calls[-1]["text"]


@pytest.mark.asyncio
async def test_zero_debounce_serializes_same_session(feishu_env, monkeypatch):
    """飞书入口在 AGENT_DEBOUNCE=0 时仍经过共享 Debouncer 的会话锁。"""
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    channel = _FakeChannel()
    order: list[tuple[str, str]] = []
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()

    class BlockingEngine:
        async def run(self, context, text, extra_images=None, extraction_text=None):
            order.append(("start", text))
            if text == "第一句":
                first_started.set()
                await release_first.wait()
            else:
                second_started.set()
            order.append(("done", text))
            return "回答"

    handler = _make_handler(monkeypatch, BlockingEngine(), channel)
    first = asyncio.create_task(
        handler.handle_message(_inbound("第一句", user="ou_su", msg_id="m1"))
    )
    await asyncio.wait_for(first_started.wait(), timeout=1)
    second = asyncio.create_task(
        handler.handle_message(_inbound("第二句", user="ou_su", msg_id="m2"))
    )
    try:
        await asyncio.sleep(0)
        assert second_started.is_set() is False
        assert order == [("start", "第一句")]
    finally:
        release_first.set()
        await asyncio.gather(first, second, return_exceptions=True)

    assert order == [
        ("start", "第一句"),
        ("done", "第一句"),
        ("start", "第二句"),
        ("done", "第二句"),
    ]


@pytest.mark.asyncio
async def test_close_waits_for_in_flight_and_rejects_late_message(
    feishu_env, monkeypatch
):
    """飞书 close 必须等待在飞回合；停机期间晚到消息不得进入引擎。"""
    monkeypatch.setenv("AGENT_DEBOUNCE", "0")
    channel = _FakeChannel()
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    calls: list[str] = []

    class BlockingEngine:
        async def run(self, context, text, extra_images=None, extraction_text=None):
            calls.append(text)
            if text == "第一句":
                started.set()
                await release.wait()
                finished.set()
            return "回答"

    handler = _make_handler(monkeypatch, BlockingEngine(), channel)
    first = asyncio.create_task(
        handler.handle_message(_inbound("第一句", user="ou_su", msg_id="m1"))
    )
    await asyncio.wait_for(started.wait(), timeout=1)
    close_task = asyncio.create_task(handler.close(timeout=1))
    try:
        for _ in range(10):
            if close_task.done():
                break
            await asyncio.sleep(0)
        assert close_task.done() is False
        assert finished.is_set() is False

        await handler.handle_message(_inbound("晚到", user="ou_su", msg_id="m2"))
        assert calls == ["第一句"]
    finally:
        release.set()
        await first
        await close_task

    assert finished.is_set()
    assert calls == ["第一句"]


@pytest.mark.asyncio
async def test_debounce_merges_text_images_latest_metadata(feishu_env, monkeypatch):
    monkeypatch.setenv("AGENT_DEBOUNCE", "0.1")
    channel = _FakeChannel()
    engine = _FakeEngine()
    handler = _make_handler(monkeypatch, engine, channel)
    done = asyncio.Event()

    orig_send = channel.send

    async def _send(receive_id, message, opts=None):
        result = await orig_send(receive_id, message, opts)
        done.set()
        return result

    channel.send = _send
    await handler.handle_message(
        _inbound("第一句", user="ou_su", chat="p", msg_id="m1")
    )
    await handler.handle_message(
        _inbound("第二句", user="ou_su", chat="p", msg_id="m2", sender_name="新名片")
    )
    await asyncio.wait_for(done.wait(), timeout=2.0)
    assert len(engine.calls) == 1
    call = engine.calls[0]
    assert "第一句" in call["text"] and "第二句" in call["text"]
    assert call["extraction_text"] == "第一句\n第二句"
    assert call["context"]["sender_card"] == "新名片"
    assert channel.sent[0][2].reply_to == "m2"
    assert handler_mod.chat_key("feishu:ou_su", None).startswith("feishu:")
    assert handler_mod.chat_key(
        "feishu:ou_1", "feishu-group:oc"
    ) != handler_mod.chat_key("feishu:ou_1", None)


@pytest.mark.asyncio
async def test_engine_timeout_exception_empty_fallback(monkeypatch):
    channel = _FakeChannel()
    monkeypatch.setenv("AGENT_TURN_TIMEOUT", "0.02")
    handler = handler_mod.FeishuMessageHandler(
        engine=_FakeEngine(delay=0.2), channel=channel
    )
    payload = {
        "user_id": "feishu:ou_1",
        "group_id": None,
        "chat_target": "feishu-private:ou_1",
    }
    reply = await handler._run_and_format(payload, "原话", [], "原话")
    assert reply == "[echo] 原话"

    handler2 = handler_mod.FeishuMessageHandler(
        engine=_FakeEngine(exc=RuntimeError("boom")), channel=channel
    )
    assert await handler2._run_and_format(payload, "原话", [], "原话") == "[echo] 原话"

    handler3 = handler_mod.FeishuMessageHandler(
        engine=_FakeEngine(reply=""), channel=channel
    )
    assert await handler3._run_and_format(payload, "原话", [], "原话") == "[echo] 原话"


# ------------------------------ 出站 ------------------------------


@pytest.mark.asyncio
async def test_outbound_three_states_outbox_and_no_resend(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_OUTBOX_FILE", str(tmp_path / "outbox.jsonl"))
    channel = _FakeChannel()
    # sent + 分块 ID 记录
    channel.send_result = SimpleNamespace(
        success=True, message_id="m1", chunk_ids=["m1", "m2"]
    )
    outcome = await outbound_mod.send_text(
        channel, user_id="feishu:ou_1", text="敏感正文", reply_to="in1"
    )
    assert outcome.outcome == "sent" and outcome.ref == "m1,m2" and outcome.sent
    assert channel.sent[0][0] == "ou_1"
    assert channel.sent[0][2].receive_id_type == "open_id"
    assert channel.sent[0][2].reply_to == "in1"
    assert channel.sent[0][2].reply_target_gone == "fresh"
    assert channel.sent[0][1].kind == "text"

    # 确定性失败
    channel.send_result = SimpleNamespace(
        success=False,
        message_id=None,
        chunk_ids=None,
        error=SimpleNamespace(
            code=SimpleNamespace(value="format_error"), retryable=False, hint="bad"
        ),
    )
    failed = await outbound_mod.send_text(
        channel, user_id="feishu:ou_1", group_id="feishu-group:oc_1", text="坏格式"
    )
    assert failed.outcome == "failed" and failed.failed
    assert channel.sent[-1][0] == "oc_1"
    assert channel.sent[-1][2].receive_id_type == "chat_id"

    # 部分分块成功 -> uncertain 且只调用一次
    calls_before = len(channel.sent)
    channel.send_result = SimpleNamespace(
        success=True, message_id="m3", chunk_ids=["m3", None]
    )
    partial = await outbound_mod.send_text(
        channel, user_id="feishu:ou_1", text="分块内容"
    )
    assert partial.outcome == "uncertain" and partial.uncertain
    assert partial.ref == "m3"
    assert len(channel.sent) == calls_before + 1

    # 异常：超时/RuntimeError -> uncertain；ValueError -> failed；均不重发
    calls_before = len(channel.sent)
    channel.send_result = None
    channel.send_error = TimeoutError("timeout")
    uncertain = await outbound_mod.send_text(
        channel, user_id="feishu:ou_1", text="网络超时"
    )
    assert uncertain.outcome == "uncertain"
    channel.send_error = ValueError("invalid")
    bad = await outbound_mod.send_text(channel, user_id="feishu:ou_1", text="校验失败")
    assert bad.outcome == "failed"
    assert len(channel.sent) == calls_before + 2

    # outbox 不存正文；target/outcome/ref 落账
    lines = [
        json.loads(line)
        for line in (tmp_path / "outbox.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert lines and all(
        "敏感正文" not in json.dumps(x, ensure_ascii=False) for x in lines
    )
    assert any(
        x.get("target") == "feishu-group:oc_1" and x.get("outcome") == "failed"
        for x in lines
    )
    assert any(
        x.get("target") == "feishu-private:ou_1"
        and x.get("outcome") == "sent"
        and x.get("ref") == "m1,m2"
        for x in lines
    )


@pytest.mark.asyncio
async def test_outbound_timeout_is_uncertain_and_not_retried(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_OUTBOX_FILE", str(tmp_path / "outbox.jsonl"))
    monkeypatch.setattr(outbound_mod, "FEISHU_SEND_TIMEOUT_SECONDS", 0.02)
    channel = _FakeChannel()
    calls = 0

    async def slow_send(receive_id, message, opts=None):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.2)
        return SimpleNamespace(success=True, message_id="late", chunk_ids=None)

    channel.send = slow_send
    outcome = await outbound_mod.send_text(
        channel, user_id="feishu:ou_1", text="可能已送达"
    )
    assert outcome.outcome == "uncertain"
    assert outcome.detail == "exception:TimeoutError"
    assert calls == 1


@pytest.mark.asyncio
async def test_outbound_precheck_failed_without_sending(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_OUTBOX_FILE", str(tmp_path / "outbox.jsonl"))
    channel = _FakeChannel()
    empty = await outbound_mod.send_text(channel, user_id="ou_1", text="   ")
    assert empty.outcome == "failed" and channel.sent == []
    none_channel = await outbound_mod.send_text(None, user_id="ou_1", text="hi")
    assert none_channel.outcome == "failed"
