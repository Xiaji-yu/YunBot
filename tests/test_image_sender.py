"""文字卡片图片发送：路由、门禁与三态发送纪律。

重点抓「改坏实现必然失败」：
- 私聊/群聊必须发到正确目标，消息段必须是 image
- 超过硬上限不得进入渲染（不是渲染完再拒绝）
- 渲染失败/超时/图片过大必须文本降级，内容不丢
- 超时/断连返回 IMAGE_UNCERTAIN 且**只发一次**（不能重发成两张）
"""

from __future__ import annotations

import asyncio
import base64
import threading
import time

import pytest

from agentcore.render.text_card import TextCardResult
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from plugins.qq_agent_adapter import image_delivery as delivery
from plugins.qq_agent_adapter import text_image as ti
from plugins.qq_agent_adapter.outbound import OutboundThrottle

pytest.importorskip("PIL")


def _throttle() -> OutboundThrottle:
    """测试用零间隔节流：生产默认 1s/会话，别让单测真的等。"""
    return OutboundThrottle(min_interval=0.0, global_min_interval=0.0)


class FakeBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, object]] = []

    async def send_private_msg(self, user_id=0, message=None):
        self.calls.append(("private", user_id, message))

    async def send_group_msg(self, group_id=0, message=None):
        self.calls.append(("group", group_id, message))


@pytest.mark.asyncio
async def test_private_success_sends_png():
    from nonebot.adapters.onebot.v11 import MessageSegment

    bot = FakeBot()
    result = await ti.send_text_image(
        "123", "歌词\n第二行", title="歌名", bot=bot, throttle=_throttle()
    )

    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert len(bot.calls) == 1
    kind, ident, msg = bot.calls[0]
    assert (kind, ident) == ("private", 123)
    assert isinstance(msg, MessageSegment)
    assert msg.type == "image"
    encoded = msg.data["file"].replace("base64://", "")
    assert base64.b64decode(encoded).startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_group_success_routes_to_group():
    bot = FakeBot()
    result = await ti.send_text_image(
        "123", "正文", group_id="456", bot=bot, throttle=_throttle()
    )
    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX)
    assert bot.calls[0][0] == "group"
    assert bot.calls[0][1] == 456


@pytest.mark.asyncio
async def test_hard_limit_rejects_before_render(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("超过硬上限不得进入渲染")

    monkeypatch.setattr(ti, "render_text_card_png", boom)
    body = "字" * (ti.MAX_TEXT_CHARS_HARD + 1)
    result = await ti.send_text_image("123", body, bot=FakeBot())

    assert result.startswith("Error:")
    assert str(ti.MAX_TEXT_CHARS_HARD) in result


@pytest.mark.asyncio
async def test_render_failure_falls_back_to_text(monkeypatch):
    monkeypatch.setattr(
        ti,
        "render_text_card_png",
        lambda *a, **k: TextCardResult(None, reason="no_font"),
    )
    result = await ti.send_text_image("123", "要渲染的正文", bot=FakeBot())
    assert "没有可用的中文字体" in result
    assert "要渲染的正文" in result


@pytest.mark.asyncio
async def test_render_timeout_falls_back_to_text(monkeypatch):
    def slow(*args, **kwargs):
        time.sleep(0.3)
        return TextCardResult(b"x")

    monkeypatch.setattr(ti, "render_text_card_png", slow)
    monkeypatch.setattr(ti, "RENDER_TIMEOUT_S", 0.02)

    result = await ti.send_text_image("123", "正文", bot=FakeBot())
    assert "渲染超时" in result
    assert "正文" in result


@pytest.mark.asyncio
async def test_oversize_png_falls_back_to_text(monkeypatch):
    monkeypatch.setattr(
        ti,
        "render_text_card_png",
        lambda *a, **k: TextCardResult(b"x" * (ti.MAX_PNG_BYTES + 1)),
    )
    result = await ti.send_text_image("123", "正文", bot=FakeBot())
    assert "图片过大" in result
    assert "正文" in result


@pytest.mark.asyncio
async def test_uncertain_send_is_not_retried():
    class BoomBot:
        def __init__(self) -> None:
            self.calls = 0

        async def send_private_msg(self, user_id=0, message=None):
            self.calls += 1
            raise TimeoutError("websocket timed out")

    bot = BoomBot()
    result = await ti.send_text_image("123", "正文", bot=bot, throttle=_throttle())

    assert result.startswith(ti.IMAGE_SEND_UNCERTAIN_PREFIX), result
    assert bot.calls == 1, "结果未知时绝不能重发"
    assert "返回文本内容" not in result


@pytest.mark.asyncio
async def test_no_bot_falls_back_to_text(monkeypatch):
    monkeypatch.setattr(ti, "_first_bot", lambda: None)
    result = await ti.send_text_image("123", "正文")
    assert "没有已连接的 bot" in result
    assert "正文" in result


def test_skill_registered_as_public():
    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)
    skill = registry.skills["render_text_image"]
    assert skill.permission == "public"
    assert skill.read_only is False
    assert skill.group_member_allowed is True
    assert skill.params_schema["required"] == ["content"]
    assert "| --- | --- |" in skill.description


@pytest.mark.asyncio
async def test_ordinary_group_member_can_see_and_send_in_allowed_group(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)

    schemas = registry.get_schemas("222", "456")
    assert [s["function"]["name"] for s in schemas] == ["render_text_image"]
    result = await registry.execute(
        "render_text_image", user_id="222", group_id="456", content="群员群聊正文"
    )

    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert len(bot.calls) == 1
    kind, ident, msg = bot.calls[0]
    assert (kind, ident) == ("group", 456)
    assert msg.type == "image"
    assert registry.get_schemas("222", "999") == []
    assert registry.get_schemas("222", None) == []


@pytest.mark.asyncio
async def test_untrusted_cron_multi_target_can_see_and_render(monkeypatch):
    """线上回归：非 trusted 多目标 cron 必须看到真实注册的渲染工具。"""
    from agentcore.skills.permissions import PermissionChecker
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = SkillRegistry(
        PermissionChecker(superusers={"123"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)

    schemas = registry.get_schemas(user_id="cron:资讯", group_id="__cron_multi_group__")
    assert [s["function"]["name"] for s in schemas] == ["render_text_image"]

    result = await registry.execute(
        "render_text_image",
        user_id="cron:资讯",
        group_id="__cron_multi_group__",
        delivery_group_id="456",
        content="多目标任务正文",
    )
    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert len(bot.calls) == 1
    kind, ident, msg = bot.calls[0]
    assert (kind, ident) == ("group", 456)
    assert msg.type == "image"


@pytest.mark.asyncio
async def test_registry_execute_injects_user_id(monkeypatch):
    """端到端接线：registry 把 user_id 注入 handler，图片真的发到该会话。"""
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)

    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)
    result = await registry.execute(
        "render_text_image", user_id="123", content="端到端正文"
    )

    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert bot.calls[0][0] == "private"
    assert bot.calls[0][1] == 123


@pytest.mark.asyncio
async def test_registry_execute_injects_delivery_target(monkeypatch):
    """无人值守轮次（agent_turn）：delivery_user_id/delivery_group_id 注入后，
    图片发到 job 目标会话而非伪用户 cron:<job_id>（伪 QQ 号投递必然失败）。
    交互轮次不传该参数（engine 传 None → registry 不注入），行为不变。"""
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)

    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)

    result = await registry.execute(
        "render_text_image",
        user_id="cron:j1",
        delivery_user_id="123",
        content="无人值守正文",
    )
    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert bot.calls[0][0] == "private"
    assert bot.calls[0][1] == 123

    bot.calls.clear()
    result = await registry.execute(
        "render_text_image",
        user_id="cron:j1",
        delivery_group_id="456",
        content="群目标正文",
    )
    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert bot.calls[0][0] == "group"
    assert bot.calls[0][1] == 456


# ---- REVIEW-1b16fa7..9c2d3c1 M16/L14/L15 回归 ----


@pytest.mark.asyncio
async def test_m16_long_title_is_truncated_not_o_n_squared(monkeypatch):
    """M16：title 超限必须截断——旧实现 title 直通渲染，_fit 逐字符收缩 O(n²)，
    12000 字 title 实测 27s 单核（6000 字已 6.9s 逼近 10s 超时），且线程无法
    被 wait_for 取消、僵尸线程继续满核跑完。public 技能 + 群聊一句话即可触发。
    """
    seen = {}

    def fake_render(text, title):
        seen["title"] = title
        return TextCardResult(b"\x89PNG-fake")

    monkeypatch.setattr(ti, "render_text_card_png", fake_render)
    result = await ti.send_text_image(
        "123", "正文", title="题" * 5000, bot=FakeBot(), throttle=_throttle()
    )
    assert len(seen["title"]) == ti.MAX_TITLE_CHARS
    assert "标题超" in result and "已截断" in result


@pytest.mark.asyncio
async def test_l14_render_has_concurrency_gate():
    """L14：渲染走专用信号量（不是裸 to_thread）——多会话同时渲染时排队受控，
    且 wait_for 的 10s 计时含排队时间，池满载不会无限堆积。"""
    assert ti._RENDER_SEMAPHORE is delivery.RENDER_SEMAPHORE
    assert isinstance(ti._RENDER_SEMAPHORE, asyncio.Semaphore)
    assert ti._RENDER_SEMAPHORE._value <= 2


@pytest.mark.asyncio
async def test_render_with_gate_timeout_includes_queue_wait():
    """M8：总超时覆盖排队时间，不能等拿到槽位后才重新计时。"""
    gate = asyncio.Semaphore(1)
    await gate.acquire()
    called: list[bool] = []
    started = asyncio.get_running_loop().time()
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                delivery.render_with_gate(
                    lambda: called.append(True),
                    timeout_s=0.05,
                    semaphore=gate,
                ),
                timeout=1.0,
            )
    finally:
        gate.release()
    elapsed = asyncio.get_running_loop().time() - started
    assert called == [], "排队超时不得进入渲染"
    assert elapsed < 0.5, f"排队超时耗时异常：{elapsed:.3f}s"
    assert gate._value == 1


@pytest.mark.asyncio
async def test_render_with_gate_timeout_holds_slot_until_worker_finishes():
    """M8：线程无法被取消；超时后槽位保持到工作线程真正结束才释放。"""
    gate = asyncio.Semaphore(1)
    worker_started = threading.Event()
    worker_release = threading.Event()
    worker_done = threading.Event()

    def blocked_render():
        worker_started.set()
        worker_release.wait(timeout=5.0)
        worker_done.set()
        return "rendered"

    try:
        with pytest.raises(TimeoutError):
            await delivery.render_with_gate(
                blocked_render, timeout_s=0.05, semaphore=gate
            )
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        assert gate._value == 0, "工作线程尚未结束，超时不得释放闸门槽位"
        assert not worker_done.is_set()

        worker_release.set()
        await asyncio.wait_for(gate.acquire(), timeout=1.0)
        assert worker_done.is_set()
        gate.release()
    finally:
        worker_release.set()
        await asyncio.to_thread(worker_done.wait, 1.0)


@pytest.mark.asyncio
async def test_render_with_gate_cancel_holds_slot_until_worker_finishes():
    """M8：取消同样不得提前释放仍在后台运行的渲染槽位。"""
    gate = asyncio.Semaphore(1)
    worker_started = threading.Event()
    worker_release = threading.Event()
    worker_done = threading.Event()

    def blocked_render():
        worker_started.set()
        worker_release.wait(timeout=5.0)
        worker_done.set()
        return "rendered"

    task = asyncio.create_task(
        delivery.render_with_gate(blocked_render, timeout_s=5.0, semaphore=gate)
    )
    try:
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert gate._value == 0, "取消后工作线程尚未结束，不得释放闸门槽位"
        assert not worker_done.is_set()

        worker_release.set()
        await asyncio.wait_for(gate.acquire(), timeout=1.0)
        assert worker_done.is_set()
        gate.release()
    finally:
        worker_release.set()
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await asyncio.to_thread(worker_done.wait, 1.0)


@pytest.mark.asyncio
async def test_l15_definite_failure_falls_back_to_text(monkeypatch):
    """L15：发送「确定失败」（非 uncertain）必须文本降级 + 错误串——
    旧实现该分支无用例（uncertain/no_bot/超时/过大都有，唯独它没有）。"""

    class BoomBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            raise ValueError("send blew up")

    result = await ti.send_text_image(
        "123", "要发送的正文", bot=BoomBot(), throttle=_throttle()
    )
    assert "图片发送失败" in result
    assert "要发送的正文" in result  # 内容不丢


@pytest.mark.asyncio
async def test_m17_soft_limit_annotation_path(monkeypatch):
    """M17 的发送侧可见性：软上限截断时 IMAGE_OK 回执带「已截断」。"""
    monkeypatch.setattr(
        ti,
        "render_text_card_png",
        lambda *a, **k: TextCardResult(b"\x89PNG-fake", truncated=True, chars=7000),
    )
    result = await ti.send_text_image(
        "123", "正文", bot=FakeBot(), throttle=_throttle()
    )
    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX)
    assert "已截断" in result


@pytest.mark.asyncio
async def test_multi_target_renders_once_and_sends_to_each(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    renders = []

    def fake_render(text, title):
        renders.append((text, title))
        return TextCardResult(b"\x89PNG-fake")

    monkeypatch.setattr(ti, "render_text_card_png", fake_render)
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)
    result = await registry.execute(
        "render_text_image",
        user_id="cron:j1",
        delivery_targets=["private:123", "group:456"],
        content="多目标正文",
    )
    assert result.startswith(ti.IMAGE_SEND_OK_PREFIX), result
    assert renders == [("多目标正文", "")]
    assert [(kind, ident) for kind, ident, _msg in bot.calls] == [
        ("private", 123),
        ("group", 456),
    ]


@pytest.mark.asyncio
async def test_multi_target_partial_does_not_retry_success(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    class PartialBot(FakeBot):
        async def send_group_msg(self, group_id=0, message=None):
            self.calls.append(("group", group_id, message))
            raise ValueError("group send failed")

    bot = PartialBot()
    monkeypatch.setattr(
        ti, "render_text_card_png", lambda *a, **k: TextCardResult(b"\x89PNG-fake")
    )
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)
    result = await registry.execute(
        "render_text_image",
        user_id="cron:j1",
        delivery_targets=["private:123", "group:456"],
        content="多目标正文",
    )
    assert result.startswith(ti.IMAGE_SEND_PARTIAL_PREFIX), result
    assert len(bot.calls) == 2
    assert "private:123=sent" in result and "group:456=failed" in result
    assert "多目标正文" not in result and "返回文本内容" not in result


@pytest.mark.asyncio
async def test_multi_target_uncertain_never_retries(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    class UncertainBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            self.calls.append(("private", user_id, message))
            raise TimeoutError("websocket timed out")

        async def send_group_msg(self, group_id=0, message=None):
            self.calls.append(("group", group_id, message))
            raise TimeoutError("websocket timed out")

    bot = UncertainBot()
    monkeypatch.setattr(
        ti, "render_text_card_png", lambda *a, **k: TextCardResult(b"\x89PNG-fake")
    )
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)
    result = await registry.execute(
        "render_text_image",
        user_id="cron:j1",
        delivery_targets=["private:123", "group:456"],
        content="多目标正文",
    )
    assert result.startswith(ti.IMAGE_SEND_UNCERTAIN_PREFIX), result
    assert len(bot.calls) == 2
    assert "多目标正文" not in result and "返回文本内容" not in result


@pytest.mark.asyncio
async def test_multi_target_all_definite_failures_include_fallback_text(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    class AllFailBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            self.calls.append(("private", user_id, message))
            raise ValueError("private send failed")

        async def send_group_msg(self, group_id=0, message=None):
            self.calls.append(("group", group_id, message))
            raise ValueError("group send failed")

    bot = AllFailBot()
    monkeypatch.setattr(
        ti, "render_text_card_png", lambda *a, **k: TextCardResult(b"\x89PNG-fake")
    )
    monkeypatch.setattr(ti, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )
    ti.register_text_image_skill(registry)
    result = await registry.execute(
        "render_text_image",
        user_id="cron:j1",
        delivery_targets=["private:123", "group:456"],
        content="全部失败正文",
    )
    assert result.startswith(ti.IMAGE_SEND_FAILED_PREFIX), result
    assert len(bot.calls) == 2
    assert "private:123=failed" in result and "group:456=failed" in result
    assert "返回文本内容" in result
    assert "全部失败正文" in result
