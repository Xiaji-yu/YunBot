"""跨平台身份、ACL、技能平台门禁与会话身份回归。"""

from __future__ import annotations

import asyncio
import importlib

import pytest

from agentcore.platform_ids import (
    load_feishu_allowed_groups,
    load_feishu_superusers,
    normalize_feishu_group,
    normalize_feishu_user,
)
from agentcore.skills.access import AccessPolicy, env_allowed_groups
from agentcore.skills.registry import SkillRegistry
from agentcore.workspace.utils import load_superusers


def test_normalize_platform_id_or_raise():
    from agentcore.platform_ids import normalize_platform_id

    assert normalize_platform_id("ou_123", platform="feishu") == "feishu:ou_123"
    assert normalize_platform_id("feishu:ou_123", platform="feishu") == "feishu:ou_123"
    assert (
        normalize_platform_id("oc_123", platform="feishu", kind="group")
        == "feishu-group:oc_123"
    )
    assert normalize_platform_id("123", platform="qq") == "123"
    for value, platform, kind in [
        ("", "feishu", "user"),
        ("feishu:a:b", "feishu", "user"),
        ("feishu-group:oc_1", "feishu", "user"),
        ("ou_1", "qq", "user"),
        ("ou_1", "slack", "user"),
    ]:
        with pytest.raises(ValueError):
            normalize_platform_id(value, platform=platform, kind=kind)


def test_feishu_id_normalization_accepts_bare_and_prefixed_and_rejects_bad():
    assert normalize_feishu_user("ou_123") == "feishu:ou_123"
    assert normalize_feishu_user("feishu:ou_123") == "feishu:ou_123"
    assert normalize_feishu_group("oc_abc") == "feishu-group:oc_abc"
    assert normalize_feishu_group("feishu-group:oc_abc") == "feishu-group:oc_abc"
    for bad in [
        "",
        "  ",
        "feishu:",
        "feishu-group:",
        "feishu:a:b",
        "qq:123",
        "feishu:feishu:ou",
    ]:
        assert normalize_feishu_user(bad) is None
    for bad in ["", "feishu:", "feishu:oc_abc", "feishu-group:a:b", "a b"]:
        assert normalize_feishu_group(bad) is None


def test_env_loaders_union_and_drop_invalid(monkeypatch, caplog):
    monkeypatch.setenv("SUPERUSERS", "111,222")
    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_a, feishu:ou_b, feishu:bad:colon, ")
    monkeypatch.setenv("ALLOWED_GROUPS", "333")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_a, feishu-group:oc_b, qq:bad")
    assert load_feishu_superusers() == {"feishu:ou_a", "feishu:ou_b"}
    assert load_superusers() == {"111", "222", "feishu:ou_a", "feishu:ou_b"}
    assert load_feishu_allowed_groups() == {
        "feishu-group:oc_a",
        "feishu-group:oc_b",
    }
    assert env_allowed_groups() == {"333", "feishu-group:oc_a", "feishu-group:oc_b"}
    assert "FEISHU_SUPERUSERS" in caplog.text


def test_access_policy_platform_pairing_and_private_semantics():
    policy = AccessPolicy(
        superusers={"111", "feishu:ou_su"},
        allowed_groups={"123", "feishu-group:oc_ok"},
        level="medium",
    )
    # QQ 数字用户只能配 QQ 数字群；飞书用户只能配飞书群
    assert policy.evaluate("111", "123").identity_allowed is True
    assert (
        policy.evaluate("feishu:ou_su", "feishu-group:oc_ok").identity_allowed is True
    )
    assert (
        policy.evaluate("feishu:ou_member", "feishu-group:oc_ok").identity_allowed
        is True
    )
    assert policy.evaluate("111", "feishu-group:oc_ok").identity_allowed is False
    assert policy.evaluate("feishu:ou_su", "123").identity_allowed is False
    assert policy.evaluate("222", "feishu-group:oc_ok").identity_allowed is False
    assert policy.evaluate("feishu:ou_member", "123").identity_allowed is False
    # 私聊仅 superuser
    assert policy.evaluate("111", None).identity_allowed is True
    assert policy.evaluate("feishu:ou_su", None).identity_allowed is True
    assert policy.evaluate("feishu:ou_member", None).identity_allowed is False
    # superuser 群聊也必须在白名单内
    assert (
        policy.evaluate("feishu:ou_su", "feishu-group:oc_other").identity_allowed
        is False
    )
    # 未知前缀/混杂身份不得借普通成员路径放行
    assert policy.evaluate("slack:u1", "123").identity_allowed is False
    assert policy.evaluate("111", "slack-group:g1").identity_allowed is False
    assert policy.evaluate("111", "feishu-group:oc_ok").identity_allowed is False


@pytest.fixture
def feishu_acl(monkeypatch):
    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_su")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_ok")
    monkeypatch.setenv("FEISHU_BLOCKED_USERS", "ou_bad, ou_su")
    import plugins.feishu_agent_adapter.acl as mod

    return importlib.reload(mod)


def test_feishu_acl_reads_environment_at_call_time(monkeypatch):
    import plugins.feishu_agent_adapter.acl as acl

    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_first")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_first")
    monkeypatch.setenv("FEISHU_BLOCKED_USERS", "ou_blocked")
    assert acl.is_allowed("ou_first", None) is True
    assert acl.group_allowed("oc_first") is True
    assert acl.is_blocked("ou_blocked") is True

    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_second")
    monkeypatch.setenv("FEISHU_ALLOWED_GROUPS", "oc_second")
    monkeypatch.setenv("FEISHU_BLOCKED_USERS", "")
    assert acl.is_allowed("ou_first", None) is False
    assert acl.is_allowed("ou_second", None) is True
    assert acl.group_allowed("oc_first") is False
    assert acl.group_allowed("oc_second") is True
    assert acl.is_blocked("ou_blocked") is False


def test_feishu_acl_and_deny_semantics(feishu_acl, caplog):
    acl = feishu_acl
    assert acl.FEISHU_SUPERUSERS == {"feishu:ou_su"}
    assert acl.FEISHU_ALLOWED_GROUPS == {"feishu-group:oc_ok"}
    assert acl.FEISHU_BLOCKED_USERS == {"feishu:ou_bad", "feishu:ou_su"}
    assert acl.is_allowed("ou_su", None) is True
    assert acl.is_allowed("ou_su", "oc_ok") is True
    assert acl.is_allowed("ou_su", "oc_other") is False
    assert acl.is_allowed("ou_member", "oc_ok") is True
    assert acl.is_allowed("ou_member", "oc_other") is False
    assert acl.is_allowed("ou_member", None) is False
    assert acl.is_blocked("ou_su") is False  # superuser 豁免
    assert acl.is_blocked("ou_bad") is True
    assert acl.is_allowed("ou_bad", "oc_ok") is False

    sent: list[str] = []

    async def _send(text: str):
        sent.append(text)

    import asyncio

    asyncio.run(acl.deny(_send, "ou_bad", "oc_ok"))
    assert sent == [] and "黑名单" in caplog.text
    caplog.clear()
    asyncio.run(acl.deny(_send, "ou_member", None))
    assert sent and len(sent) == 1


def test_registry_platform_filtering_schema_and_execute():
    from agentcore.skills.permissions import PermissionChecker

    reg = SkillRegistry(PermissionChecker(superusers={"111", "feishu:ou_1"}))
    calls: list[str] = []

    @reg.register("neutral_tool", "中性", {"type": "object", "properties": {}})
    async def neutral():
        calls.append("neutral")
        return "ok"

    @reg.register(
        "qq_only",
        "QQ only",
        {"type": "object", "properties": {}},
        platforms=frozenset({"qq"}),
    )
    async def qq_only():
        calls.append("qq")
        return "ok"

    assert "qq_only" in {s["function"]["name"] for s in reg.get_schemas("111")}
    assert "qq_only" in {
        s["function"]["name"] for s in reg.get_schemas("111", platform="qq")
    }
    names_feishu = {
        s["function"]["name"] for s in reg.get_schemas("feishu:ou_1", platform="feishu")
    }
    assert "qq_only" not in names_feishu
    assert "neutral_tool" in names_feishu

    import asyncio

    async def _run():
        denied = await reg.execute("qq_only", user_id="feishu:ou_1", platform="feishu")
        ok = await reg.execute("qq_only", user_id="111", platform="qq")
        neutral_ok = await reg.execute(
            "neutral_tool", user_id="feishu:ou_1", platform="feishu"
        )
        assert denied == "Error: unknown skill qq_only"
        assert ok == "ok" and neutral_ok == "ok"

    asyncio.run(_run())
    assert calls == ["qq", "neutral"]


@pytest.mark.asyncio
async def test_in_memory_session_identity_with_colons_and_legacy_qq_fallback():
    from agentcore.memory.store import InMemoryMemoryStore

    store = InMemoryMemoryStore()
    uid = "feishu:ou_123"
    gid = "feishu-group:oc_456"
    sid_p = await store.resolve_session(uid, None)
    sid_g = await store.resolve_session(uid, gid)
    assert await store.get_session_identity(sid_p) == (uid, None)
    assert await store.get_session_identity(sid_g) == (uid, gid)
    assert await store.resolve_session(uid, gid) == sid_g
    # 旧 QQ 未登记映射的会话仍可按旧 key 解析；坏冒号 key 返回空
    store.sessions["p:98765"] = "9001"
    store.sessions["g:32222:98765"] = "9002"
    store.sessions["g:feishu-group:oc:feishu:ou"] = "9003"
    assert await store.get_session_identity("9001") == ("98765", None)
    assert await store.get_session_identity("9002") == ("98765", "32222")
    assert await store.get_session_identity("9003") == ("", None)


def test_feishu_engine_prompt_identity_and_qq_unchanged():
    from agentcore.loop.engine import AgentEngine
    from agentcore.memory.store import InMemoryMemoryStore
    from agentcore.skills.registry import SkillRegistry
    from tests.engine_support import FakeLLM

    engine = AgentEngine(FakeLLM([]), SkillRegistry(), InMemoryMemoryStore())
    qq_prompt = engine._build_system_prompt(
        {"user_id": "111", "group_id": "222", "self_id": "333", "sender_card": "小明"}
    )
    assert "当前提问者：QQ:111" in qq_prompt
    assert "你自己的身份：你的 QQ 号是 333" in qq_prompt
    assert "消息里的 [@名字(QQ:数字)]" in qq_prompt

    fs_prompt = engine._build_system_prompt(
        {
            "platform": "feishu",
            "user_id": "feishu:ou_user",
            "group_id": "feishu-group:oc_1",
            "self_id": "feishu:ou_bot",
            "sender_card": "张三",
        }
    )
    assert "当前提问者：飞书:ou_user" in fs_prompt
    assert "你自己的身份：你的飞书 open_id 是 ou_bot" in fs_prompt
    assert "feishu:feishu:" not in fs_prompt
    assert "当前提问者：QQ:" not in fs_prompt
    assert "消息里的 @名字" in fs_prompt
    assert "[@名字(QQ:数字)]" not in fs_prompt
    # trusted_channel block still only governed by context flag (caller sets it)
    assert "当前在群聊中" in fs_prompt


def test_skill_registration_audit_tags_qq_only_skills():
    """扫描技能注册点：依赖 OneBot/QQ 投递、文件/图片发送、语音、提醒/定时、
    群统计、文档读取的技能必须显式标 {"qq"}，防止新增漏标。"""
    import ast
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    qq_only_files = [
        repo / "agentcore/skills/cron_skills.py",
        repo / "agentcore/skills/doc_skills.py",
        repo / "agentcore/skills/file_sender.py",
        repo / "agentcore/skills/reminder_skills.py",
        repo / "plugins/qq_agent_adapter/text_image.py",
        repo / "plugins/qq_agent_adapter/pivot_image.py",
        repo / "plugins/qq_agent_adapter/stats_route.py",
        repo / "plugins/qq_agent_adapter/music_route.py",
        repo / "plugins/qq_agent_adapter/tts_route.py",
    ]
    found: set[str] = set()
    for path in qq_only_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "register"
                and "registry" in ast.unparse(node.func.value)
            ):
                continue
            platforms = next(
                (k.value for k in node.keywords if k.arg == "platforms"), None
            )
            assert platforms is not None and "'qq'" in ast.unparse(platforms), (
                f"{path}:{node.lineno} 注册的技能缺少 platforms={{'qq'}} 标注"
            )
            if node.args:
                try:
                    found.add(ast.literal_eval(node.args[0]))
                except Exception:
                    pass
    expected = {
        "cron_job_add",
        "cron_job_list",
        "cron_job_update",
        "cron_job_cancel",
        "doc_list",
        "doc_read",
        "send_markdown_file",
        "reminder_add",
        "reminder_list",
        "reminder_cancel",
        "render_text_image",
        "render_pivot_image",
        "my_group_review",
    }
    assert expected <= found
    for rel in (
        "plugins/qq_agent_adapter/music_route.py",
        "plugins/qq_agent_adapter/tts_route.py",
    ):
        assert 'platforms=frozenset({"qq"})' in (repo / rel).read_text(
            encoding="utf-8"
        ), rel
    # 动态注册点（workspace send_workspace_file / agent_management specs）也须带标注
    for rel in (
        "agentcore/skills/workspace_skills.py",
        "plugins/qq_agent_adapter/agent_management.py",
    ):
        text = (repo / rel).read_text(encoding="utf-8")
        assert 'platforms=frozenset({"qq"})' in text, rel
    # 插件内所有 OneBot 依赖模块不得存在未标注的平台专属技能
    for path in (repo / "plugins/qq_agent_adapter").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "nonebot" not in text or "@registry.register" not in text:
            continue
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "register"
                and "registry" in ast.unparse(node.func.value)
            ):
                platforms = next(
                    (k.value for k in node.keywords if k.arg == "platforms"), None
                )
                assert platforms is not None and "'qq'" in ast.unparse(platforms), (
                    f"{path}:{node.lineno} OneBot 模块注册技能未标 qq"
                )


@pytest.mark.asyncio
async def test_feishu_platform_notifier_only_feishu_superusers_and_isolated(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    import plugins.feishu_agent_adapter as fs
    import plugins.feishu_agent_adapter.transport as transport_mod
    from plugins.feishu_agent_adapter.config import FeishuConfig

    monkeypatch.setenv("AGENT_OUTBOX_FILE", str(tmp_path / "outbox.jsonl"))

    class _FakeChannel:
        def __init__(self):
            self.sent = []

        async def send(self, receive_id, message, opts=None):
            self.sent.append((receive_id, message, opts))
            return SimpleNamespace(success=True, message_id="n1", chunk_ids=None)

    class _FakeTransport:
        def __init__(self, config, on_message, **kw):
            self.channel = _FakeChannel()
            self.quiesced = False
            self.stopped = False
            self.bot_open_id = "ou_bot"

        async def start(self):
            return True

        @property
        def available(self):
            return True

        def quiesce(self):
            self.quiesced = True

        async def stop(self):
            self.stopped = True

    monkeypatch.setattr(transport_mod, "FeishuTransport", _FakeTransport)
    runtime = SimpleNamespace(services={})
    controller = fs.FeishuPlatform(
        runtime, FeishuConfig(app_id="cli_x", app_secret="sec_x")
    )
    assert await controller.start() is True
    assert controller.available is True
    monkeypatch.setenv("FEISHU_SUPERUSERS", "ou_su")
    await controller.notify_superusers("通知")
    assert controller.transport.channel.sent
    assert controller.transport.channel.sent[0][0] == "ou_su"
    assert controller.transport.channel.sent[0][2].receive_id_type == "open_id"
    records = []
    monkeypatch.setattr(
        "agentcore.outbox.record", lambda *a, **kw: records.append((a, kw))
    )
    from plugins.feishu_agent_adapter.outbound_queue import OutboundQueueFull

    async def _queue_full(*args, **kwargs):
        raise OutboundQueueFull("test full")

    monkeypatch.setattr(controller.handler.outbound_queue, "submit", _queue_full)
    await controller.notify_superusers("第二次通知")
    assert records == [
        (
            ("feishu:ou_su", "failed"),
            {"ref": "feishu:superusers", "detail": "outbox_queue_full"},
        )
    ]
    await controller.quiesce()
    assert controller.transport.quiesced is True
    await controller.close()
    assert controller.transport.stopped is True


@pytest.mark.asyncio
async def test_feishu_platform_close_stops_transport_when_handler_cancelled():
    from types import SimpleNamespace

    import plugins.feishu_agent_adapter as fs

    class _Handler:
        async def close(self, timeout=None):
            await asyncio.Event().wait()

    class _Transport:
        async def stop(self):
            self.stopped = True

    transport = _Transport()
    controller = fs.FeishuPlatform(SimpleNamespace(), SimpleNamespace(enabled=True))
    controller.handler = _Handler()
    controller.transport = transport
    task = asyncio.create_task(controller.close())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert transport.stopped is True
    assert controller.available is False


@pytest.mark.asyncio
async def test_feishu_platform_start_failure_can_be_retried(monkeypatch):
    from types import SimpleNamespace

    import plugins.feishu_agent_adapter as fs
    import plugins.feishu_agent_adapter.transport as transport_mod
    from plugins.feishu_agent_adapter.config import FeishuConfig

    attempts = 0

    class _FakeChannel:
        pass

    class _FakeTransport:
        def __init__(self, config, on_message, **kw):
            self.channel = _FakeChannel()
            self.bot_open_id = "ou_bot"
            self.available = False

        async def start(self):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary")
            self.available = True
            return True

        def quiesce(self):
            return None

        async def stop(self):
            return None

    monkeypatch.setattr(transport_mod, "FeishuTransport", _FakeTransport)
    runtime = SimpleNamespace(services={})
    controller = fs.FeishuPlatform(
        runtime, FeishuConfig(app_id="cli_x", app_secret="sec_x")
    )
    assert await controller.start() is False
    assert await controller.start() is True
    assert attempts == 2
    await controller.close()
