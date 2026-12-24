"""数据透视表图片 skill：schema、发送纪律、降级与日志隐私。"""

from __future__ import annotations

import asyncio
import base64
import time

import pytest

from agentcore.render.pivot_report import PivotRenderResult
from agentcore.skills.delivery_receipts import DeliverySession
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from plugins.qq_agent_adapter import image_delivery as delivery
from plugins.qq_agent_adapter import pivot_image as pi
from plugins.qq_agent_adapter import text_image as ti
from plugins.qq_agent_adapter.outbound import OutboundThrottle

pytest.importorskip("PIL")


def _throttle() -> OutboundThrottle:
    return OutboundThrottle(min_interval=0.0, global_min_interval=0.0)


class FakeBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, object]] = []

    async def send_private_msg(self, user_id=0, message=None):
        self.calls.append(("private", user_id, message))

    async def send_group_msg(self, group_id=0, message=None):
        self.calls.append(("group", group_id, message))


def _args(**overrides):
    args = {
        "title": "测试透视",
        "columns": ["日期", "渠道", "金额"],
        "rows": [
            ["12-01", "A", 100],
            ["12-01", "B", 50],
            ["12-02", "A", 30],
        ],
        "row_fields": ["日期"],
        "column_field": None,
        "values": [{"field": "金额", "agg": "sum"}],
        "chart_type": "line",
    }
    args.update(overrides)
    return args


def _registry() -> SkillRegistry:
    return SkillRegistry(
        PermissionChecker(superusers={"123", "cron:j1"}, allowed_groups={"456"})
    )


def test_skill_registered_as_public_with_structured_schema():
    registry = _registry()
    pi.register_pivot_image_skill(registry)
    skill = registry.skills["render_pivot_image"]
    assert skill.permission == "public"
    assert skill.params_schema["required"] == [
        "columns",
        "rows",
        "row_fields",
        "values",
    ]
    props = skill.params_schema["properties"]
    assert props["chart_type"]["enum"] == ["line", "bar", "pie"]
    assert props["values"]["items"]["properties"]["agg"]["enum"] == [
        "sum",
        "avg",
        "count",
        "min",
        "max",
    ]
    assert "render_text_image" in skill.description
    assert skill.read_only is False
    assert skill.group_member_allowed is True


@pytest.mark.asyncio
async def test_ordinary_group_member_can_see_and_send_in_allowed_group(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(pi, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = _registry()
    pi.register_pivot_image_skill(registry)

    schemas = registry.get_schemas("222", "456")
    assert [s["function"]["name"] for s in schemas] == ["render_pivot_image"]
    result = await registry.execute(
        "render_pivot_image", user_id="222", group_id="456", **_args()
    )

    assert result.startswith(pi.IMAGE_SEND_OK_PREFIX), result
    assert len(bot.calls) == 1
    kind, ident, msg = bot.calls[0]
    assert (kind, ident) == ("group", 456)
    assert msg.type == "image"
    assert registry.get_schemas("222", "999") == []
    assert registry.get_schemas("222", None) == []


@pytest.mark.asyncio
async def test_registry_execute_sends_png(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(pi, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = _registry()
    pi.register_pivot_image_skill(registry)

    result = await registry.execute("render_pivot_image", user_id="123", **_args())

    assert result.startswith(pi.IMAGE_SEND_OK_PREFIX), result
    assert len(bot.calls) == 1
    kind, ident, msg = bot.calls[0]
    assert (kind, ident) == ("private", 123)
    assert msg.type == "image"
    encoded = msg.data["file"].replace("base64://", "")
    assert base64.b64decode(encoded).startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_invalid_pivot_returns_error_before_render(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("非法输入不得进入渲染")

    monkeypatch.setattr(pi, "render_pivot_report", boom)
    result = await pi.send_pivot_image(
        "123", bot=FakeBot(), **_args(row_fields=["不存在的列"])
    )
    assert result.startswith("Error:")
    assert "row_fields" in result


@pytest.mark.asyncio
async def test_invalid_targets_rejected_before_render(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("非法 targets 不得进入渲染")

    monkeypatch.setattr(pi, "render_pivot_report", boom)
    result = await pi.send_pivot_image("123", bot=FakeBot(), targets=[], **_args())
    assert result == "Error: targets 必须是非空数组"


@pytest.mark.asyncio
async def test_no_font_falls_back_to_text_table(monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(
        pi, "render_pivot_report", lambda *a, **k: PivotRenderResult(reason="no_font")
    )
    result = await pi.send_pivot_image("123", bot=bot, **_args())
    assert "没有可用的中文字体" in result
    assert "返回文本表格" in result
    assert "| 日期 | 金额(sum) |" in result
    assert "| 12-01 | 150 |" in result
    assert bot.calls == []


@pytest.mark.asyncio
async def test_render_exception_falls_back_without_logging_cells(monkeypatch, caplog):
    bot = FakeBot()
    marker = "LEAK-MARKER-731"

    def boom(*args, **kwargs):
        raise RuntimeError(f"failed {marker}")

    monkeypatch.setattr(pi, "render_pivot_report", boom)
    with caplog.at_level("DEBUG"):
        result = await pi.send_pivot_image(
            "123",
            bot=bot,
            **_args(rows=[[marker, "A", 100]]),
        )
    assert "渲染异常" in result
    assert marker in result  # 降级文本保留数据
    assert marker not in caplog.text
    assert bot.calls == []


@pytest.mark.asyncio
async def test_render_timeout_falls_back_to_text(monkeypatch):
    bot = FakeBot()

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return PivotRenderResult(png=b"x")

    monkeypatch.setattr(pi, "render_pivot_report", slow)
    monkeypatch.setattr(pi, "RENDER_TIMEOUT_S", 0.02)
    result = await pi.send_pivot_image("123", bot=bot, **_args())
    assert "渲染超时" in result
    assert "返回文本表格" in result
    assert "12-01" in result
    assert bot.calls == []


@pytest.mark.asyncio
async def test_oversize_png_falls_back_to_text(monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(
        pi,
        "render_pivot_report",
        lambda *a, **k: PivotRenderResult(
            png=b"x" * (pi.MAX_PNG_BYTES + 1), width=900, height=100
        ),
    )
    result = await pi.send_pivot_image("123", bot=bot, **_args())
    assert "图片过大" in result
    assert "返回文本表格" in result
    assert bot.calls == []


@pytest.mark.asyncio
async def test_no_bot_falls_back_to_text(monkeypatch):
    monkeypatch.setattr(pi, "_first_bot", lambda: None)
    result = await pi.send_pivot_image("123", **_args())
    assert "没有已连接的 bot" in result
    assert "| 12-02 | 30 |" in result


@pytest.mark.asyncio
async def test_uncertain_send_is_not_retried():
    class TimeoutBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            self.calls.append(("private", user_id, message))
            raise TimeoutError("websocket timed out")

    bot = TimeoutBot()
    result = await pi.send_pivot_image("123", bot=bot, throttle=_throttle(), **_args())
    assert result.startswith(pi.IMAGE_SEND_UNCERTAIN_PREFIX), result
    assert len(bot.calls) == 1
    assert "返回文本表格" not in result


@pytest.mark.asyncio
async def test_definite_send_failure_falls_back_to_text_table():
    class BoomBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            self.calls.append(("private", user_id, message))
            raise ValueError("send blew up")

    bot = BoomBot()
    result = await pi.send_pivot_image("123", bot=bot, throttle=_throttle(), **_args())
    assert "图片发送失败" in result
    assert "返回文本表格" in result
    assert "| 12-01 | 150 |" in result
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_multi_target_renders_once_and_sends_to_each(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    renders = []

    def fake_render(result):
        renders.append(result.title)
        return PivotRenderResult(png=b"\x89PNG-fake", width=900, height=100)

    monkeypatch.setattr(pi, "render_pivot_report", fake_render)
    monkeypatch.setattr(pi, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = _registry()
    pi.register_pivot_image_skill(registry)

    result = await registry.execute(
        "render_pivot_image",
        user_id="cron:j1",
        delivery_targets=["private:123", "group:456"],
        **_args(),
    )
    assert result.startswith(pi.IMAGE_SEND_OK_PREFIX), result
    assert renders == ["测试透视"]
    assert [(kind, ident) for kind, ident, _msg in bot.calls] == [
        ("private", 123),
        ("group", 456),
    ]


@pytest.mark.asyncio
async def test_multi_target_revoked_target_is_skipped_and_recorded(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(
        pi,
        "render_pivot_report",
        lambda *a, **k: PivotRenderResult(png=b"\x89PNG-fake", width=900, height=100),
    )
    monkeypatch.setattr(pi, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = _registry()
    pi.register_pivot_image_skill(registry)

    session = DeliverySession(
        ["private:123", "group:456"], lambda target: target != "group:456"
    )
    with session:
        result = await registry.execute(
            "render_pivot_image",
            user_id="cron:j1",
            delivery_targets=["private:123", "group:456"],
            **_args(),
        )
    assert result.startswith(pi.IMAGE_SEND_PARTIAL_PREFIX), result
    assert "group:456=blocked" in result
    assert "返回文本表格" not in result
    assert [(kind, ident) for kind, ident, _msg in bot.calls] == [("private", 123)]
    assert session.collect() == {
        "private:123": {"status": "sent"},
        "group:456": {"status": "blocked", "errorType": "target_revoked"},
    }


@pytest.mark.asyncio
async def test_multi_target_uncertain_never_retries(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    class TimeoutBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            self.calls.append(("private", user_id, message))
            raise TimeoutError("websocket timed out")

        async def send_group_msg(self, group_id=0, message=None):
            self.calls.append(("group", group_id, message))
            raise TimeoutError("websocket timed out")

    bot = TimeoutBot()
    monkeypatch.setattr(
        pi,
        "render_pivot_report",
        lambda *a, **k: PivotRenderResult(png=b"\x89PNG-fake", width=900, height=100),
    )
    monkeypatch.setattr(pi, "_first_bot", lambda: bot)
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = _registry()
    pi.register_pivot_image_skill(registry)

    result = await registry.execute(
        "render_pivot_image",
        user_id="cron:j1",
        delivery_targets=["private:123", "group:456"],
        **_args(),
    )
    assert result.startswith(pi.IMAGE_SEND_UNCERTAIN_PREFIX), result
    assert len(bot.calls) == 2


@pytest.mark.asyncio
async def test_multi_target_all_failed_includes_table_fallback(monkeypatch):
    class AllFailBot(FakeBot):
        async def send_private_msg(self, user_id=0, message=None):
            self.calls.append(("private", user_id, message))
            raise ValueError("private send failed")

        async def send_group_msg(self, group_id=0, message=None):
            self.calls.append(("group", group_id, message))
            raise ValueError("group send failed")

    bot = AllFailBot()
    monkeypatch.setattr(
        pi,
        "render_pivot_report",
        lambda *a, **k: PivotRenderResult(png=b"\x89PNG-fake", width=900, height=100),
    )
    result = await pi.send_pivot_image(
        "cron:j1",
        bot=bot,
        targets=["private:123", "group:456"],
        throttle=_throttle(),
        **_args(),
    )
    assert result.startswith(pi.IMAGE_SEND_FAILED_PREFIX), result
    assert "private:123=failed" in result and "group:456=failed" in result
    assert "返回文本表格" in result
    assert "| 日期 | 金额(sum) |" in result
    assert len(bot.calls) == 2


@pytest.mark.asyncio
async def test_title_truncation_note_reaches_receipt(monkeypatch):
    bot = FakeBot()
    seen = {}

    def fake_render(result):
        seen["title"] = result.title
        seen["notes"] = result.notes
        return PivotRenderResult(png=b"\x89PNG-fake", width=900, height=100)

    monkeypatch.setattr(pi, "render_pivot_report", fake_render)
    result = await pi.send_pivot_image(
        "123",
        bot=bot,
        throttle=_throttle(),
        **_args(title="题" * 120),
    )
    assert result.startswith(pi.IMAGE_SEND_OK_PREFIX), result
    assert "标题超 100 字已截断" in result
    assert len(seen["title"]) == 100
    assert seen["notes"]


@pytest.mark.asyncio
async def test_fallback_text_is_length_limited(monkeypatch):
    rows = [[f"{index:02d}" + "维" * 48, "类" * 48, index + 1] for index in range(30)]
    monkeypatch.setattr(
        pi, "render_pivot_report", lambda *a, **k: PivotRenderResult(reason="no_font")
    )
    result = await pi.send_pivot_image(
        "123",
        bot=FakeBot(),
        **_args(
            columns=["维度甲", "维度乙", "金额"],
            rows=rows,
            row_fields=["维度甲", "维度乙"],
        ),
    )
    assert "内容过长，已截断" in result
    assert len(result) <= 2200


@pytest.mark.asyncio
async def test_fallback_keeps_title_note_when_table_truncated(monkeypatch):
    rows = [[f"{index:02d}" + "维" * 48, "类" * 48, index + 1] for index in range(30)]
    monkeypatch.setattr(
        pi, "render_pivot_report", lambda *a, **k: PivotRenderResult(reason="no_font")
    )
    result = await pi.send_pivot_image(
        "123",
        bot=FakeBot(),
        **_args(
            title="题" * 120,
            columns=["维度甲", "维度乙", "金额"],
            rows=rows,
            row_fields=["维度甲", "维度乙"],
        ),
    )
    assert "内容过长，已截断" in result
    assert "标题超 100 字已截断" in result
    assert result.rstrip().endswith("（标题超 100 字已截断）")
    assert len(result) <= 2200


def test_render_semaphore_is_shared_with_text_image():
    assert pi.RENDER_SEMAPHORE is ti._RENDER_SEMAPHORE
    assert pi.RENDER_SEMAPHORE is delivery.RENDER_SEMAPHORE
    assert isinstance(pi.RENDER_SEMAPHORE, asyncio.Semaphore)
    assert pi.RENDER_SEMAPHORE._value <= 2


@pytest.mark.asyncio
async def test_delivery_group_injection_routes_to_group(monkeypatch):
    from plugins.qq_agent_adapter import outbound

    bot = FakeBot()
    monkeypatch.setattr(pi, "_first_bot", lambda: bot)
    monkeypatch.setattr(
        pi,
        "render_pivot_report",
        lambda *a, **k: PivotRenderResult(png=b"\x89PNG-fake", width=900, height=100),
    )
    monkeypatch.setattr(outbound, "default_throttle", _throttle)
    registry = _registry()
    pi.register_pivot_image_skill(registry)

    result = await registry.execute(
        "render_pivot_image",
        user_id="cron:j1",
        delivery_group_id="456",
        **_args(),
    )
    assert result.startswith(pi.IMAGE_SEND_OK_PREFIX), result
    assert [(kind, ident) for kind, ident, _msg in bot.calls] == [("group", 456)]
