"""飞书图片渲染 skill：平台分发、渲染门禁与发送三态（全替身）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agentcore.render.pivot_report import PivotRenderResult
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from plugins.feishu_agent_adapter import image_render


class _Channel:
    def __init__(self):
        self.sent = []

    async def send(self, receive_id, message, opts=None):
        self.sent.append((receive_id, message, opts))
        return SimpleNamespace(success=True, message_id="m1", chunk_ids=None)


def _registry() -> SkillRegistry:
    return SkillRegistry(
        permission_checker=PermissionChecker(
            superusers={"feishu:ou_owner"},
            allowed_groups={"feishu-group:oc_ok"},
            default_permission="public",
        )
    )


def _names(registry: SkillRegistry, platform: str) -> set[str]:
    return {
        item["function"]["name"]
        for item in registry.get_schemas(
            user_id="feishu:ou_member",
            group_id="feishu-group:oc_ok",
            platform=platform,
        )
    }


@pytest.mark.asyncio
async def test_render_skills_keep_qq_handler_and_add_feishu(monkeypatch):
    registry = _registry()
    channel = _Channel()
    calls = []

    monkeypatch.setattr(
        image_render,
        "render_text_card_png",
        lambda text, title: SimpleNamespace(
            png=b"png", reason="", chars=len(text), truncated=False
        ),
    )

    async def send_image(channel_arg, **kwargs):
        calls.append(("feishu", kwargs))
        return SimpleNamespace(sent=True, uncertain=False, detail="")

    monkeypatch.setattr(image_render.outbound, "send_image", send_image)
    image_render.register_feishu_image_skills(registry, lambda: channel)

    @registry.register(
        "render_text_image",
        registry.skills["render_text_image"].description,
        registry.skills["render_text_image"].params_schema,
        permission=registry.skills["render_text_image"].permission,
        platforms=frozenset({"qq"}),
        merge_platforms=True,
        group_member_allowed=True,
    )
    async def qq_handler(content: str = "", user_id: str = "", group_id: str = ""):
        calls.append("qq")
        return "qq"

    assert {"render_text_image", "render_pivot_image"} <= _names(registry, "feishu")
    assert "render_text_image" in _names(registry, "qq")
    assert (
        await registry.execute(
            "render_text_image",
            user_id="feishu:ou_member",
            group_id="feishu-group:oc_ok",
            platform="qq",
            content="hello",
        )
        == "qq"
    )
    out = await registry.execute(
        "render_text_image",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
        content="hello",
    )
    assert out.startswith("IMAGE_OK:")
    assert calls == [
        "qq",
        (
            "feishu",
            {
                "user_id": "feishu:ou_member",
                "group_id": "feishu-group:oc_ok",
                "image": b"png",
            },
        ),
    ]


@pytest.mark.asyncio
async def test_text_render_failure_falls_back_without_send(monkeypatch):
    registry = _registry()
    sent = []

    async def send_image(*args, **kwargs):
        sent.append((args, kwargs))
        return SimpleNamespace(sent=True, uncertain=False, detail="")

    monkeypatch.setattr(image_render.outbound, "send_image", send_image)
    monkeypatch.setattr(
        image_render,
        "render_text_card_png",
        lambda text, title: SimpleNamespace(png=None, reason="no_font"),
    )
    image_render.register_feishu_image_skills(registry, lambda: _Channel())
    out = await registry.execute(
        "render_text_image",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
        content="保留文本",
    )
    assert "没有可用的中文字体" in out
    assert "保留文本" in out
    assert sent == []


@pytest.mark.asyncio
async def test_text_send_uncertain_is_not_retried(monkeypatch):
    registry = _registry()
    calls = []

    async def send_image(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(
            sent=False, uncertain=True, detail="exception:TimeoutError"
        )

    monkeypatch.setattr(image_render.outbound, "send_image", send_image)
    monkeypatch.setattr(
        image_render,
        "render_text_card_png",
        lambda text, title: SimpleNamespace(
            png=b"png", reason="", chars=len(text), truncated=False
        ),
    )
    image_render.register_feishu_image_skills(registry, lambda: _Channel())
    out = await registry.execute(
        "render_text_image",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
        content="hello",
    )
    assert out.startswith("IMAGE_UNCERTAIN:")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_pivot_render_uses_feishu_channel(monkeypatch):
    registry = _registry()
    sent = []

    async def send_image(channel_arg, **kwargs):
        sent.append((channel_arg, kwargs))
        return SimpleNamespace(sent=True, uncertain=False, detail="")

    monkeypatch.setattr(image_render.outbound, "send_image", send_image)
    monkeypatch.setattr(
        image_render,
        "render_pivot_report",
        lambda result: PivotRenderResult(png=b"pivot-png"),
    )
    image_render.register_feishu_image_skills(registry, lambda: _Channel())
    out = await registry.execute(
        "render_pivot_image",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
        columns=["城市", "人数"],
        rows=[["杭州", 3], ["上海", 2]],
        row_fields=["城市"],
        values=[{"field": "人数", "agg": "sum"}],
    )
    assert out.startswith("IMAGE_OK:")
    assert len(sent) == 1
    assert sent[0][1]["image"] == b"pivot-png"
    assert sent[0][1]["group_id"] == "feishu-group:oc_ok"


@pytest.mark.asyncio
async def test_image_send_waits_behind_same_chat_text(monkeypatch):
    from plugins.feishu_agent_adapter.outbound_queue import OutboundQueue

    registry = _registry()
    queue = OutboundQueue()
    started = asyncio.Event()
    release = asyncio.Event()
    order = []

    async def blocking_text():
        order.append("text:start")
        started.set()
        await release.wait()
        order.append("text:end")

    async def send_image(*args, **kwargs):
        order.append("image")
        return SimpleNamespace(sent=True, uncertain=False, detail="")

    monkeypatch.setattr(image_render.outbound, "send_image", send_image)
    monkeypatch.setattr(
        image_render,
        "render_text_card_png",
        lambda text, title: SimpleNamespace(
            png=b"png", reason="", chars=len(text), truncated=False
        ),
    )
    image_render.register_feishu_image_skills(
        registry, lambda: _Channel(), outbound_queue=queue
    )
    text_task = asyncio.create_task(
        queue.submit("feishu:g:feishu-group:oc_ok:feishu:ou_member", blocking_text)
    )
    await started.wait()
    image_task = asyncio.create_task(
        registry.execute(
            "render_text_image",
            user_id="feishu:ou_member",
            group_id="feishu-group:oc_ok",
            platform="feishu",
            content="hello",
        )
    )
    await asyncio.sleep(0.02)
    assert order == ["text:start"]
    assert queue.pending("feishu:g:feishu-group:oc_ok:feishu:ou_member") == 2
    release.set()
    await asyncio.wait_for(asyncio.gather(text_task, image_task), 1)
    assert order == ["text:start", "text:end", "image"]
    await queue.close()


@pytest.mark.asyncio
async def test_missing_channel_falls_back_to_text(monkeypatch):
    registry = _registry()
    monkeypatch.setattr(
        image_render,
        "render_text_card_png",
        lambda text, title: SimpleNamespace(
            png=b"png", reason="", chars=len(text), truncated=False
        ),
    )
    image_render.register_feishu_image_skills(registry, lambda: None)
    out = await registry.execute(
        "render_text_image",
        user_id="feishu:ou_member",
        group_id="feishu-group:oc_ok",
        platform="feishu",
        content="保留文本",
    )
    assert "返回文本内容" in out
    assert "保留文本" in out
