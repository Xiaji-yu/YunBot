"""NoneBot 管理能力：轮次绑定、撤回、群文件与 QQ 空间 fail-closed。

全部使用 fake bot 与隔离临时目录，不接触协议端、生产群或真实用户数据。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re

import pytest
from nonebot.adapters.onebot.v11 import ActionFailed

from agentcore.docs import fetch
from plugins.qq_agent_adapter import agent_management as am
from plugins.qq_agent_adapter import outbound


class FakeBot:
    def __init__(
        self,
        self_id: str = "10001",
        *,
        messages: dict | None = None,
        files: dict | None = None,
        delete_error: Exception | None = None,
        get_msg_error: Exception | None = None,
        zone_responses: dict | None = None,
        zone_error: Exception | None = None,
        file_list_error: Exception | None = None,
        root_files: dict | None = None,
        private_error: Exception | None = None,
        group_action_error: Exception | None = None,
        group_action_response: object = None,
        group_action_delay: float = 0.0,
    ) -> None:
        self.self_id = self_id
        self.messages = messages or {}
        self.files = files or {}
        self.delete_error = delete_error
        self.get_msg_error = get_msg_error
        self.zone_responses = zone_responses or {}
        self.zone_error = zone_error
        self.file_list_error = file_list_error
        self.root_files = root_files or {"files": [], "folders": []}
        self.private_error = private_error
        self.group_action_error = group_action_error
        self.group_action_response = group_action_response
        self.group_action_delay = group_action_delay
        self.calls: list[tuple[str, dict]] = []

    async def call_api(self, api: str, **kwargs):
        self.calls.append((api, kwargs))
        if api == "send_private_msg":
            if self.private_error is not None:
                raise self.private_error
            return None
        if api in {"set_group_ban", "set_group_kick"}:
            if self.group_action_delay:
                await asyncio.sleep(self.group_action_delay)
            if self.group_action_error is not None:
                raise self.group_action_error
            return self.group_action_response
        if api == "delete_msg":
            if self.delete_error is not None:
                raise self.delete_error
            return {"status": "ok"}
        if api == "get_msg":
            if self.get_msg_error is not None:
                raise self.get_msg_error
            value = self.messages.get(int(kwargs["message_id"]))
            if value is None:
                raise RuntimeError("message not found")
            return value
        if api == "get_group_file_list":
            if self.file_list_error is not None:
                raise self.file_list_error
            return {"files": self.files.get("list", [])}
        if api == "get_group_root_files":
            return self.root_files
        if api in {"get_qzone_msg_list", "send_qzone_msg", "delete_qzone_msg"}:
            if self.zone_error is not None:
                raise self.zone_error
            if api in self.zone_responses:
                value = self.zone_responses[api]
                if isinstance(value, Exception):
                    raise value
                return value
            return {}
        if api == "get_group_file_url":
            value = self.files.get(str(kwargs["file_id"]))
            if value is None:
                raise RuntimeError("file not found")
            return {"url": value}
        raise RuntimeError(f"unsupported api: {api}")


@pytest.fixture(autouse=True)
def _isolate_management(monkeypatch, tmp_path):
    # 不依赖开发者机器上的 ALLOWED_GROUPS / SUPERUSERS / 工作区配置。
    monkeypatch.setattr(am.acl, "ALLOWED_GROUPS", {"555", "666"})
    monkeypatch.setattr(am.acl, "BLOCKED_USERS", set())
    monkeypatch.setattr(am.acl, "_get_superusers", lambda: {"900"})
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("AGENT_DOC_DIR", str(tmp_path / "docs"))
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    monkeypatch.setattr(am, "_known_group_files", {})
    monkeypatch.setattr(am, "_pending_group_actions", {})
    monkeypatch.setattr(
        outbound,
        "_self_message_ledger",
        outbound.SelfMessageLedger(clock=lambda: 100.0),
    )
    token = am.turn_context_var().set(None)
    try:
        yield tmp_path
    finally:
        am.turn_context_var().reset(token)


def _context(bot: FakeBot, *, user: str = "700", group: str | None = "555"):
    return am.RoundContext(
        self_id=bot.self_id,
        user_id=user,
        group_id=group,
        bot=bot,
        privilege="medium",
    )


class FakeMessageEvent:
    def __init__(
        self,
        text: str,
        *,
        user: str = "900",
        group: str | None = "555",
        self_id: str = "10001",
    ) -> None:
        self.self_id = self_id
        self.group_id = group
        self._text = text
        self._user = user

    def get_user_id(self) -> str:
        return self._user

    def get_message(self) -> str:
        return self._text


def _admin_confirm_event(
    bot: FakeBot,
    code: str,
    *,
    user: str = "900",
    group: str | None = "555",
    self_id: str | None = None,
) -> FakeMessageEvent:
    return FakeMessageEvent(
        f"确认群管理 {code}",
        user=user,
        group=group,
        self_id=bot.self_id if self_id is None else self_id,
    )


def _private_confirmation_codes(bot: FakeBot) -> list[str]:
    codes = []
    for api, kwargs in bot.calls:
        if api != "send_private_msg":
            continue
        match = re.search(r"确认群管理\s+([0-9A-F]{8})", str(kwargs.get("message", "")))
        if match:
            codes.append(match.group(1))
    return codes


def _private_confirmation_code(bot: FakeBot) -> str:
    codes = _private_confirmation_codes(bot)
    if not codes:
        raise AssertionError(f"no private confirmation code sent: {bot.calls!r}")
    return codes[-1]


def _group_action_calls(bot: FakeBot) -> list[tuple[str, dict]]:
    return [
        (api, kwargs)
        for api, kwargs in bot.calls
        if api in {"set_group_ban", "set_group_kick"}
    ]


def test_register_management_skills_exposes_only_safe_schema_fields():
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry()
    names = am.register_management_skills(registry)
    assert set(names) == {
        "qq_recall_own",
        "qq_recall_group_member",
        "qq_group_mute",
        "qq_group_unmute",
        "qq_group_kick",
        "qq_group_ban",
        "qq_group_unban",
        "qq_group_confirm",
        "qq_group_file_list",
        "qq_group_file_get",
        "qq_group_file_download",
        "qq_zone_probe",
        "qq_zone_list",
        "qq_zone_send",
        "qq_zone_delete",
    }
    expected_fields = {
        "qq_recall_own": {"message_id"},
        "qq_recall_group_member": {"message_id"},
        "qq_group_mute": {"target_user_id", "duration_seconds"},
        "qq_group_unmute": {"target_user_id"},
        "qq_group_kick": {"target_user_id"},
        "qq_group_ban": {"target_user_id"},
        "qq_group_unban": {"target_user_id"},
        "qq_group_confirm": {"confirmation_code"},
        "qq_group_file_list": {"limit"},
        "qq_group_file_get": {"file_id"},
        "qq_group_file_download": {"file_id"},
        "qq_zone_probe": set(),
        "qq_zone_list": {"pos", "num"},
        "qq_zone_send": {"content", "ugc_right", "images"},
        "qq_zone_delete": {"tid"},
    }
    forbidden = {
        "bot",
        "self_id",
        "user_id",
        "group_id",
        "dest_dir",
        "include_url",
        "target_uins",
    }
    read_only_names = {
        "qq_group_file_list",
        "qq_group_file_get",
        "qq_zone_probe",
        "qq_zone_list",
    }
    medium_names = {
        "qq_recall_own",
        "qq_recall_group_member",
        "qq_group_mute",
        "qq_group_unmute",
        "qq_group_kick",
        "qq_group_ban",
        "qq_group_unban",
        "qq_group_confirm",
        "qq_group_file_download",
        "qq_zone_send",
        "qq_zone_delete",
    }
    for name, fields in expected_fields.items():
        skill = registry.skills[name]
        assert skill.permission == "superuser"
        assert skill.read_only is (name in read_only_names)
        assert skill.min_level == ("medium" if name in medium_names else "low")
        schema = skill.to_openai_schema()["function"]["parameters"]
        assert set(schema.get("properties", {})) == fields
        assert schema.get("additionalProperties") is False
        assert not (forbidden & set(schema.get("properties", {})))
        assert set(inspect.signature(skill.handler).parameters) == fields
        assert callable(skill.handler)


def test_management_group_skill_visibility_matches_declared_min_level(monkeypatch):
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    read_only_names = {
        "qq_group_file_list",
        "qq_group_file_get",
        "qq_zone_probe",
        "qq_zone_list",
    }
    write_names = {
        "qq_recall_own",
        "qq_recall_group_member",
        "qq_group_mute",
        "qq_group_unmute",
        "qq_group_kick",
        "qq_group_ban",
        "qq_group_unban",
        "qq_group_confirm",
        "qq_group_file_download",
        "qq_zone_send",
        "qq_zone_delete",
    }
    from agentcore.skills.levels import permission_level_override

    for level, expected in (
        ("low", read_only_names),
        ("medium", set(read_only_names) | write_names),
        # high 群内同样按真实级别披露并可执行中级写 schema。
        ("high", set(read_only_names) | write_names),
    ):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
        with permission_level_override(None):
            registry = SkillRegistry(
                PermissionChecker(superusers={"900"}, allowed_groups={"555"})
            )
            am.register_management_skills(registry)
            schemas = registry.get_schemas(user_id="900", group_id="555")
            assert {item["function"]["name"] for item in schemas} == expected, level


@pytest.mark.asyncio
async def test_registered_handlers_are_reachable_through_registry(monkeypatch):
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry(
        PermissionChecker(superusers={"900"}, allowed_groups={"555"})
    )
    am.register_management_skills(registry)
    # 写/副作用技能在群内按真实级别要求 superuser；这里显式注入真实 checker。
    schemas = registry.get_schemas(user_id="900", group_id="555")
    assert {item["function"]["name"] for item in schemas} == set(registry.skills)

    async def fake_download(url, dest_dir, filename, max_bytes, client=None):
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(b"abc")
        return dest, 3

    monkeypatch.setattr(fetch, "download_document", fake_download)
    bot = FakeBot(
        messages={
            1: {"message_type": "group", "group_id": 555, "sender": {"user_id": 700}}
        },
        files={
            "list": [{"file_id": "f1", "name": "a.txt", "size": 3}],
            "f1": "https://files.example.invalid/a.txt",
        },
        zone_responses={"send_qzone_msg": {"tid": "t1", "time": 123}},
    )
    outbound.self_message_ledger().record("10001", "text", "group:555", "101")
    calls = [
        ("qq_recall_own", {"message_id": "101"}, "ok"),
        ("qq_recall_group_member", {"message_id": "1"}, "ok"),
        ("qq_group_file_list", {"limit": 1}, "ok"),
        ("qq_group_file_get", {"file_id": "f1"}, "ok"),
        ("qq_group_file_download", {"file_id": "f1"}, "ok"),
        ("qq_zone_probe", {}, "ok"),
        ("qq_zone_list", {"pos": 0, "num": 1}, "ok"),
        (
            "qq_zone_send",
            {"content": "纯文字", "ugc_right": 64},
            "ok",
        ),
        ("qq_zone_delete", {"tid": "t1"}, "ok"),
    ]
    with am.turn_context(_context(bot, user="900")):
        for name, kwargs, expected in calls:
            raw = await registry.execute(name, user_id="900", group_id="555", **kwargs)
            assert json.loads(raw)["status"] == expected, (name, raw)


@pytest.mark.asyncio
async def test_regular_group_member_gets_unknown_for_all_management_skills():
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry(
        PermissionChecker(superusers={"900"}, allowed_groups={"555"})
    )
    am.register_management_skills(registry)
    schemas = registry.get_schemas(user_id="700", group_id="555")
    assert schemas == []
    calls = [
        ("qq_recall_own", {"message_id": "101"}),
        ("qq_recall_group_member", {"message_id": "1"}),
        ("qq_group_mute", {"target_user_id": "701", "duration_seconds": 60}),
        ("qq_group_unmute", {"target_user_id": "701"}),
        ("qq_group_kick", {"target_user_id": "701"}),
        ("qq_group_ban", {"target_user_id": "701"}),
        ("qq_group_unban", {"target_user_id": "701"}),
        ("qq_group_confirm", {"confirmation_code": "x"}),
        ("qq_group_file_list", {"limit": 1}),
        ("qq_group_file_get", {"file_id": "f1"}),
        ("qq_group_file_download", {"file_id": "f1"}),
        ("qq_zone_probe", {}),
        ("qq_zone_list", {"pos": 0, "num": 1}),
        ("qq_zone_send", {"content": "纯文字"}),
        ("qq_zone_delete", {"tid": "t1"}),
    ]
    for name, kwargs in calls:
        raw = await registry.execute(name, user_id="700", group_id="555", **kwargs)
        assert raw == f"Error: unknown skill {name}"


@pytest.mark.asyncio
async def test_registered_group_member_handler_still_checks_operator():
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry(
        PermissionChecker(superusers={"900"}, allowed_groups={"555"})
    )
    am.register_management_skills(registry)
    bot = FakeBot(
        messages={
            1: {"message_type": "group", "group_id": 555, "sender": {"user_id": 700}}
        }
    )
    with am.turn_context(_context(bot, user="700")):
        # registry 权限身份是 superuser（可通过门禁），但本轮数据身份仍为
        # 普通群成员 700；handler 必须独立拒绝，不能只依赖 registry。
        raw = await registry.execute(
            "qq_recall_group_member",
            user_id="700",
            group_id="555",
            perm_user_id="900",
            message_id="1",
        )
    assert json.loads(raw)["status"] == "denied"
    assert bot.calls == []


def test_context_installation_is_isolated_and_restored():
    bot = FakeBot()
    assert am.current_context() is None
    with am.turn_context(_context(bot)):
        assert am.current_context().bot is bot
        with am.turn_context(_context(bot, user="701")):
            assert am.current_context().user_id == "701"
        assert am.current_context().user_id == "700"
    assert am.current_context() is None


@pytest.mark.asyncio
async def test_context_is_isolated_between_concurrent_tasks():
    bot = FakeBot()
    barrier = asyncio.Barrier(2)
    seen: list[str] = []

    async def task(user: str):
        with am.turn_context(_context(bot, user=user)):
            await asyncio.wait_for(barrier.wait(), timeout=1)
            seen.append(am.current_context().user_id)

    await asyncio.gather(task("701"), task("702"))
    assert sorted(seen) == ["701", "702"]


def test_turn_context_rejects_mismatched_bot():
    bot = FakeBot("10001")
    context = am.RoundContext(
        self_id="10002", user_id="700", group_id="555", bot=bot, privilege="medium"
    )
    with pytest.raises(ValueError):
        with am.turn_context(context):
            pass


@pytest.mark.asyncio
async def test_own_recall_requires_ledger_entry_and_current_session(monkeypatch):
    bot = FakeBot()
    ledger = outbound.SelfMessageLedger(clock=lambda: 100.0)
    monkeypatch.setattr(outbound, "_self_message_ledger", ledger)
    ledger.record("10001", "text", "group:555", "101")
    ledger.record("10001", "text", "group:556", "102")
    ledger.record("10002", "text", "group:555", "103")

    with am.turn_context(_context(bot)):
        result = await am.recall_own_message("102")
        assert result["status"] == "not_found"
        assert bot.calls == []
        result = await am.recall_own_message("103")
        assert result["status"] == "not_found"
        assert bot.calls == []
        result = await am.recall_own_message("101")
        assert result["status"] == "ok"
    assert bot.calls == [("delete_msg", {"message_id": 101})]


@pytest.mark.asyncio
async def test_negative_message_ids_are_accepted_and_converted_to_int(monkeypatch):
    bot = FakeBot(
        messages={
            -1356802178: {
                "message_type": "group",
                "group_id": 555,
                "sender": {"user_id": 700},
            }
        }
    )
    ledger = outbound.SelfMessageLedger(clock=lambda: 100.0)
    monkeypatch.setattr(outbound, "_self_message_ledger", ledger)
    ledger.record("10001", "text", "group:555", "-1356802178")
    with am.turn_context(_context(bot)):
        assert ledger.lookup("10001", "group:555", "-1356802178") is not None
        assert (await am.recall_own_message("-1356802178"))["status"] == "ok"
    with am.turn_context(_context(bot, user="900")):
        assert (await am.recall_group_member_message("-1356802178"))["status"] == "ok"
    assert bot.calls == [
        ("delete_msg", {"message_id": -1356802178}),
        ("get_msg", {"message_id": -1356802178}),
        ("delete_msg", {"message_id": -1356802178}),
    ]


@pytest.mark.asyncio
async def test_invalid_message_ids_are_rejected_without_api():
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        for value in ("--1", "+-1", "１２３", "", " ", "1.0"):
            assert (await am.recall_own_message(value))["status"] == "denied"
            assert (await am.recall_group_member_message(value))["status"] == "denied"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_own_recall_expired_and_unknown_are_not_found(monkeypatch):
    bot = FakeBot()
    now = [100.0]
    ledger = outbound.SelfMessageLedger(clock=lambda: now[0], ttl=10.0)
    monkeypatch.setattr(outbound, "_self_message_ledger", ledger)
    ledger.record("10001", "text", "group:555", "101")
    now[0] += 11
    with am.turn_context(_context(bot)):
        assert (await am.recall_own_message("101"))["status"] == "not_found"
        assert (await am.recall_own_message("999"))["status"] == "not_found"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_own_recall_timeout_is_uncertain_and_not_retried():
    bot = FakeBot(delete_error=TimeoutError("response lost"))
    outbound.self_message_ledger().record("10001", "text", "group:555", "101")
    with am.turn_context(_context(bot)):
        result = await am.recall_own_message("101")
    assert result["status"] == "uncertain"
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_group_member_recall_checks_group_type_and_sender_before_delete():
    bot = FakeBot(
        messages={
            1: {
                "message_type": "group",
                "group_id": 555,
                "sender": {"user_id": 700},
            },
            2: {
                "message_type": "private",
                "group_id": 555,
                "sender": {"user_id": 700},
            },
            3: {
                "message_type": "group",
                "group_id": 556,
                "sender": {"user_id": 700},
            },
            4: {
                "message_type": "group",
                "group_id": 555,
                "sender": {"user_id": 10001},
            },
        }
    )
    with am.turn_context(_context(bot, user="900")):
        for message_id in (2, 3, 4):
            result = await am.recall_group_member_message(message_id)
            assert result["status"] == "denied"
    assert [name for name, _ in bot.calls] == ["get_msg"] * 3
    assert not any(name == "delete_msg" for name, _ in bot.calls)


@pytest.mark.asyncio
async def test_group_member_recall_requires_allowed_group_and_superuser():
    bot = FakeBot(
        messages={
            1: {"message_type": "group", "group_id": 555, "sender": {"user_id": 700}}
        }
    )
    # 普通用户即使在白名单群里也不是操作者，不得调用 get_msg/delete_msg。
    with am.turn_context(_context(bot, user="700")):
        result = await am.recall_group_member_message(1)
        assert result["status"] == "denied"
        assert result["reason"] == "not_superuser"
    assert bot.calls == []

    # superuser 也必须处于白名单群；非白名单群在 API 调用前拒绝。
    with am.turn_context(_context(bot, user="900", group="999")):
        result = await am.recall_group_member_message(1)
        assert result["status"] == "denied"
        assert result["reason"] == "group_not_allowed"
    assert bot.calls == []

    with am.turn_context(_context(bot, user="900")):
        result = await am.recall_group_member_message(1)
        assert result["status"] == "ok"
    assert [name for name, _ in bot.calls] == ["get_msg", "delete_msg"]


@pytest.mark.asyncio
async def test_group_member_recall_timeout_does_not_retry_or_delete():
    bot = FakeBot(messages={}, get_msg_error=TimeoutError("lost"))
    # get_msg 超时：不能继续 delete，也不能重试。
    with am.turn_context(_context(bot, user="900")):
        result = await am.recall_group_member_message(1)
    assert result["status"] == "uncertain"
    assert [name for name, _ in bot.calls] == ["get_msg"]


@pytest.mark.asyncio
async def test_group_member_recall_delete_timeout_is_not_retried():
    bot = FakeBot(
        messages={
            1: {"message_type": "group", "group_id": 555, "sender": {"user_id": 700}}
        },
        delete_error=TimeoutError("delete response lost"),
    )
    with am.turn_context(_context(bot, user="900")):
        result = await am.recall_group_member_message(1)
    assert result["status"] == "uncertain"
    assert [name for name, _ in bot.calls] == ["get_msg", "delete_msg"]


@pytest.mark.asyncio
async def test_same_group_file_id_on_second_bot_is_not_cross_group():
    """L8：file_id 归属按 (self_id, file_id)，不得跨 bot 误判。"""
    bot1 = FakeBot(
        self_id="10001",
        files={
            "list": [{"file_id": "same", "name": "a.txt", "size": 3}],
            "same": "https://files.example.invalid/1",
        },
    )
    bot2 = FakeBot(
        self_id="10002",
        files={
            "list": [{"file_id": "same", "name": "b.txt", "size": 4}],
            "same": "https://files.example.invalid/2",
        },
    )
    with am.turn_context(_context(bot1)):
        assert (await am.list_group_files())["status"] == "ok"
    with am.turn_context(_context(bot2, group="666")):
        got = await am.get_group_file("same", include_url=True)
    assert got["status"] == "ok", got
    assert got["url"] == "https://files.example.invalid/2"
    assert got["metadata"] and "b.txt" in got["metadata"]
    # bot1 的跨群硬拒绝仍在。
    with am.turn_context(_context(bot1, group="666")):
        assert (await am.get_group_file("same"))["reason"] == "cross_group"


@pytest.mark.asyncio
async def test_group_file_cross_group_file_id_is_rejected_without_api():
    bot = FakeBot(files={"list": [{"file_id": "f1", "name": "a.txt", "size": 3}]})
    with am.turn_context(_context(bot)):
        result = await am.list_group_files()
        assert result["status"] == "ok"
    before = len(bot.calls)
    with am.turn_context(_context(bot, group="666")):
        result = await am.get_group_file("f1")
    assert result["status"] == "denied"
    assert result["reason"] == "cross_group"
    assert len(bot.calls) == before


@pytest.mark.asyncio
async def test_group_file_listing_and_get_are_current_group_only():
    bot = FakeBot(
        files={
            "list": [{"file_id": "f1", "name": "a.txt", "size": 3}],
            "f1": "https://files.example.invalid/a.txt",
        }
    )
    with am.turn_context(_context(bot)):
        listed = await am.list_group_files(limit=1)
        assert listed["status"] == "ok"
        assert len(listed["files"]) == 1
        got = await am.get_group_file("f1", include_url=True)
        assert got["status"] == "ok"
        assert got["url"] == "https://files.example.invalid/a.txt"
    assert ("get_group_file_list", {"group_id": 555, "limit": 1}) in bot.calls
    assert ("get_group_file_url", {"group_id": 555, "file_id": "f1"}) in bot.calls


@pytest.mark.asyncio
async def test_group_file_list_falls_back_only_on_unknown_action():
    class UnknownAction(RuntimeError):
        code = 1404

    bot = FakeBot(
        file_list_error=UnknownAction("unknown action"),
        root_files={
            "files": [
                {
                    "file_id": "s1",
                    "file_name": "SnowLuma.txt",
                    "file_size": 7,
                    "uploader": "700",
                }
            ],
            "folders": [],
        },
    )
    with am.turn_context(_context(bot)):
        result = await am.list_group_files()
    assert result["status"] == "ok"
    assert result["files"] == [
        {
            "file_id": "s1",
            "size": 7,
            "metadata": result["files"][0]["metadata"],
        }
    ]
    assert "SnowLuma.txt" in result["files"][0]["metadata"]
    assert "700" in result["files"][0]["metadata"]
    assert bot.calls == [
        ("get_group_file_list", {"group_id": 555, "limit": 20}),
        ("get_group_root_files", {"group_id": 555}),
    ]


@pytest.mark.asyncio
async def test_group_file_list_timeout_does_not_fall_back():
    bot = FakeBot(file_list_error=TimeoutError("response lost"))
    with am.turn_context(_context(bot)):
        result = await am.list_group_files()
    assert result["status"] == "uncertain"
    assert result["retryable"] is False
    assert [name for name, _ in bot.calls] == ["get_group_file_list"]


@pytest.mark.asyncio
async def test_group_file_list_non_unknown_failure_does_not_fall_back():
    bot = FakeBot(file_list_error=RuntimeError("permission denied"))
    with am.turn_context(_context(bot)):
        result = await am.list_group_files()
    assert result["status"] == "uncertain"
    assert [name for name, _ in bot.calls] == ["get_group_file_list"]


@pytest.mark.asyncio
async def test_group_file_list_accepts_file_name_and_file_size():
    bot = FakeBot(
        files={
            "list": [
                {
                    "file_id": "f2",
                    "file_name": "other.txt",
                    "file_size": 9,
                    "uploader": "701",
                }
            ]
        }
    )
    with am.turn_context(_context(bot)):
        result = await am.list_group_files()
    assert result["status"] == "ok"
    assert result["files"][0]["size"] == 9
    assert "other.txt" in result["files"][0]["metadata"]
    assert [name for name, _ in bot.calls] == ["get_group_file_list"]


@pytest.mark.asyncio
async def test_group_file_list_standard_success_has_no_fallback():
    bot = FakeBot(files={"list": [{"file_id": "f1", "name": "a.txt", "size": 3}]})
    with am.turn_context(_context(bot)):
        result = await am.list_group_files()
    assert result["status"] == "ok"
    assert result["files"][0]["size"] == 3
    assert [name for name, _ in bot.calls] == ["get_group_file_list"]


@pytest.mark.asyncio
async def test_group_file_fallback_still_rejects_members_and_cross_group():
    class UnknownAction(RuntimeError):
        code = 1404

    bot = FakeBot(
        file_list_error=UnknownAction("unknown action"),
        root_files={"files": [{"file_id": "s1", "file_name": "a.txt", "file_size": 3}]},
    )
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry(
        PermissionChecker(superusers={"900"}, allowed_groups={"555"})
    )
    am.register_management_skills(registry)
    with am.turn_context(_context(bot, user="700")):
        raw = await registry.execute(
            "qq_group_file_list", user_id="700", group_id="555", limit=1
        )
    assert raw == "Error: unknown skill qq_group_file_list"
    with am.turn_context(_context(bot, user="900", group="999")):
        result = await am.list_group_files()
    assert result["status"] == "denied"
    with am.turn_context(_context(bot)):
        assert (await am.list_group_files())["status"] == "ok"
    before = len(bot.calls)
    with am.turn_context(_context(bot, group="666")):
        result = await am.get_group_file("s1")
    assert result["status"] == "denied"
    assert len(bot.calls) == before


@pytest.mark.asyncio
async def test_group_file_unknown_id_must_exist_in_current_group_list():
    bot = FakeBot(files={"list": []})
    with am.turn_context(_context(bot)):
        result = await am.get_group_file("missing")
    assert result["status"] == "not_found"
    assert result["reason"] == "file_not_in_current_group"
    assert bot.calls == [
        ("get_group_file_list", {"group_id": 555, "limit": am.MAX_GROUP_FILE_LIMIT})
    ]
    assert not any(name == "get_group_file_url" for name, _ in bot.calls)


@pytest.mark.asyncio
async def test_group_file_download_same_name_in_two_groups_uses_separate_paths(
    tmp_path, monkeypatch
):
    from pathlib import Path

    first_bot = FakeBot(
        files={
            "list": [{"file_id": "f1", "name": "a.txt", "size": 3}],
            "f1": "https://files.example.invalid/one.txt",
        }
    )
    second_bot = FakeBot(
        files={
            "list": [{"file_id": "f2", "name": "a.txt", "size": 3}],
            "f2": "https://files.example.invalid/two.txt",
        }
    )

    async def fake_download(url, dest_dir, filename, max_bytes, client=None):
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(url.encode("ascii"))
        return dest, len(url)

    monkeypatch.setattr(fetch, "download_document", fake_download)
    with am.turn_context(_context(first_bot, group="555")):
        first = await am.download_group_file("f1", dest_dir=tmp_path / "out")
    with am.turn_context(_context(second_bot, group="666")):
        second = await am.download_group_file("f2", dest_dir=tmp_path / "out")
    assert first["status"] == second["status"] == "ok"
    first_path = Path(first["path"])
    second_path = Path(second["path"])
    assert first_path.name == second_path.name == "a.txt"
    assert first_path.parent != second_path.parent
    assert first_path.parent.name == "555"
    assert second_path.parent.name == "666"
    assert first_path.read_bytes() != second_path.read_bytes()


@pytest.mark.asyncio
async def test_group_file_download_rejects_ssrf_and_never_writes(tmp_path, monkeypatch):
    bot = FakeBot(
        files={
            "list": [{"file_id": "1", "name": "secret.txt", "size": 3}],
            "1": "http://127.0.0.1/secret",
        }
    )
    called: list[str] = []

    async def fake_download(*args, **kwargs):
        called.append("download")
        raise fetch.DocFetchError("blocked")

    monkeypatch.setattr(fetch, "download_document", fake_download)
    with am.turn_context(_context(bot)):
        result = await am.download_group_file("1", dest_dir=tmp_path / "out")
    assert result["status"] == "denied"
    assert result["reason"] == "unsafe_url"
    assert called == []
    assert not list((tmp_path / "out").glob("*"))


@pytest.mark.asyncio
async def test_group_file_download_uses_real_fetch_dns_guard(tmp_path, monkeypatch):
    """域名解析到内网时，必须由真实 doc fetch 拒绝，不能自己放行。"""
    bot = FakeBot(
        files={
            "list": [{"file_id": "1", "name": "a.txt", "size": 3}],
            "1": "https://files.example.invalid/a.txt",
        }
    )

    async def private_dns(host):
        raise fetch.DocFetchError("目标解析到内网/保留地址：127.0.0.1")

    monkeypatch.setattr(fetch, "_public_ips", private_dns)
    with am.turn_context(_context(bot)):
        result = await am.download_group_file("1", dest_dir=tmp_path / "out")
    assert result["status"] == "denied"
    assert result["reason"] == "unsafe_url"
    assert not any(path.is_file() for path in (tmp_path / "out").rglob("*"))


@pytest.mark.asyncio
async def test_group_file_download_reuses_doc_fetch_protections(tmp_path, monkeypatch):
    bot = FakeBot(
        files={
            "list": [{"file_id": "1", "name": "a.txt", "size": 3}],
            "1": "https://files.example.invalid/a.txt",
        }
    )
    seen: list[dict] = []

    async def fake_download(url, dest_dir, filename, max_bytes, client=None):
        seen.append({"url": url, "filename": filename, "max_bytes": max_bytes})
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(b"abc")
        return dest, 3

    monkeypatch.setattr(fetch, "download_document", fake_download)
    with am.turn_context(_context(bot)):
        assert (await am.list_group_files())["status"] == "ok"
        result = await am.download_group_file("1", dest_dir=tmp_path / "out")
    assert result["status"] == "ok"
    assert seen[0]["url"] == "https://files.example.invalid/a.txt"
    assert seen[0]["filename"] == "a.txt"
    assert seen[0]["max_bytes"] > 0
    from pathlib import Path

    assert Path(result["path"]).read_bytes() == b"abc"


@pytest.mark.asyncio
async def test_group_file_download_rejects_path_traversal_name(tmp_path, monkeypatch):
    bot = FakeBot(
        files={
            "list": [{"file_id": "1", "name": "../escape.txt"}],
            "1": "https://files.example.invalid/a",
        }
    )
    monkeypatch.setattr(
        fetch, "download_document", lambda *a, **k: pytest.fail("must not download")
    )
    with am.turn_context(_context(bot)):
        assert (await am.list_group_files())["status"] == "ok"
        result = await am.download_group_file("1", dest_dir=tmp_path / "out")
    assert result["status"] in {"denied", "not_found"}


@pytest.mark.asyncio
async def test_qzone_probe_uses_list_and_reports_supported():
    bot = FakeBot(zone_responses={"get_qzone_msg_list": {"msglist": [], "total": 0}})
    with am.turn_context(_context(bot, user="900")):
        result = await am.probe_qzone()
    assert result["status"] == "ok"
    assert result["supported"] is True
    assert bot.calls == [("get_qzone_msg_list", {"pos": 0, "num": 1})]


@pytest.mark.asyncio
async def test_qzone_data_only_nonebot_payloads_are_success():
    """真实 bot.call_api 返回 data 负载，不包装 HTTP status/retcode。"""
    bot = FakeBot(
        zone_responses={
            "get_qzone_msg_list": {"msglist": [], "total": 0},
            "send_qzone_msg": {"tid": "t1", "time": 123},
        }
    )
    with am.turn_context(_context(bot, user="900")):
        probed = await am.probe_qzone()
        listed = await am.list_qzone_messages()
        sent = await am.send_qzone_message("文字")
    assert probed["status"] == "ok"
    assert probed["supported"] is True
    assert listed["status"] == "ok"
    assert listed["data"] == {"msglist": [], "total": 0}
    assert sent == {"status": "ok", "tid": "t1", "time": 123}
    assert [name for name, _ in bot.calls] == [
        "get_qzone_msg_list",
        "get_qzone_msg_list",
        "send_qzone_msg",
    ]


@pytest.mark.asyncio
async def test_onebot_data_status_field_is_not_required_to_be_ok():
    bot = FakeBot(zone_responses={"send_qzone_msg": {"status": "published"}})
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("文字")
    assert result["status"] == "uncertain"  # 无 tid/time，但不能误判 action 不支持
    assert result["reason"] == "send_response_missing_fields"
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_onebot_explicit_failed_payload_is_not_success():
    bot = FakeBot(
        zone_responses={"delete_qzone_msg": {"status": "failed", "retcode": 1}}
    )
    with am.turn_context(_context(bot, user="900")):
        result = await am.delete_qzone_message("t1")
    assert result["status"] == "uncertain"
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_qzone_probe_unknown_action_is_unsupported():
    bot = FakeBot(
        zone_responses={
            "get_qzone_msg_list": RuntimeError("unknown action: get_qzone_msg_list")
        }
    )
    with am.turn_context(_context(bot, user="900")):
        result = await am.probe_qzone()
    assert result["status"] == "unsupported"
    assert result["supported"] is False
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_qzone_list_passes_bounded_params_and_returns_result():
    payload = {"msglist": [{"tid": "t1"}], "total": 1}
    bot = FakeBot(zone_responses={"get_qzone_msg_list": payload})
    with am.turn_context(_context(bot, user="900")):
        default = await am.list_qzone_messages()
        assert default["status"] == "ok"
        assert default["data"] == payload
        custom = await am.list_qzone_messages(pos=5, num=100)
        assert custom["status"] == "ok"
        for pos, num in ((-1, 20), (0, 0), (0, 101), (True, 20), (0, "20")):
            assert (await am.list_qzone_messages(pos=pos, num=num))[
                "status"
            ] == "denied"
    assert bot.calls == [
        ("get_qzone_msg_list", {"pos": 0, "num": 20}),
        ("get_qzone_msg_list", {"pos": 5, "num": 100}),
    ]


@pytest.mark.asyncio
async def test_qzone_send_defaults_to_private_text_and_returns_ids():
    bot = FakeBot(zone_responses={"send_qzone_msg": {"tid": "t9", "time": 12345}})
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("纯文字内容")
    assert result == {"status": "ok", "tid": "t9", "time": 12345}
    assert bot.calls == [("send_qzone_msg", {"content": "纯文字内容", "ugc_right": 64})]


@pytest.mark.asyncio
async def test_qzone_send_uploads_controlled_workspace_images(tmp_path):

    media = tmp_path / "workspace" / "media"
    media.mkdir(parents=True)
    png = b"\x89PNG\r\n\x1a\n" + b"image-bytes"
    (media / "a.png").write_bytes(png)
    (media / "b.png").write_bytes(png)
    bot = FakeBot(zone_responses={"send_qzone_msg": {"tid": "t9", "time": 12345}})
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message(
            "看图", images=["media/a.png", "media/b.png"]
        )
    assert result["status"] == "ok"
    import base64

    assert bot.calls == [
        (
            "send_qzone_msg",
            {
                "content": "看图",
                "ugc_right": 64,
                "images": [
                    "base64://" + base64.b64encode(png).decode("ascii"),
                    "base64://" + base64.b64encode(png).decode("ascii"),
                ],
            },
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "images",
    [
        "media/a.png",
        [None],
        ["/etc/passwd"],
        ["file:///etc/passwd"],
        ["https://example.com/a.png"],
        ["../secret.png"],
        ["media/../../secret.png"],
        ["media/missing.png"],
        ["media/nested/a.png"],
        ["media/a.png", "media/a.png", "media/a.png", "media/a.png"],
        ["media/link.png"],
    ],
)
async def test_qzone_send_rejects_uncontrolled_images_without_api(tmp_path, images):
    media = tmp_path / "workspace" / "media"
    media.mkdir(parents=True)
    (media / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nimage")
    (tmp_path / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\nimage")
    (media / "nested").mkdir()
    (media / "nested" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nimage")
    (media / "link.png").symlink_to(tmp_path / "secret.png")
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("看图", images=images)
    assert result["status"] == "denied"
    assert bot.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("a.txt", b"\x89PNG\r\n\x1a\nimage"),
        ("a.png", b"not an image"),
        ("a.png", lambda size: b"x" * (size + 1)),
    ],
)
async def test_qzone_send_rejects_bad_image_content_before_publish(
    tmp_path, name, data
):
    from plugins.qq_agent_adapter.media import MAX_BYTES

    media = tmp_path / "workspace" / "media"
    media.mkdir(parents=True)
    (media / name).write_bytes(data(MAX_BYTES) if callable(data) else data)
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("看图", images=[f"media/{name}"])
    assert result["status"] == "denied"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_qzone_send_image_error_does_not_retry_publish():
    bot = FakeBot(zone_error=TimeoutError("response lost"))
    from agentcore.workspace.utils import workspace_root

    media = workspace_root() / "media"
    media.mkdir(parents=True)
    (media / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nimage")
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("看图", images=["media/a.png"])
    assert result["status"] == "uncertain"
    assert result["retryable"] is False
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_qzone_send_unknown_action_is_unsupported_and_not_retried():
    bot = FakeBot(
        zone_responses={
            "send_qzone_msg": RuntimeError("unsupported action: send_qzone_msg")
        }
    )
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("内容")
    assert result["status"] == "unsupported"
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_qzone_send_timeout_is_uncertain_and_called_once(caplog):
    bot = FakeBot(zone_error=TimeoutError("response lost"))
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("敏感正文")
    assert result["status"] == "uncertain"
    assert result["retryable"] is False
    assert len(bot.calls) == 1
    assert "敏感正文" not in caplog.text


@pytest.mark.asyncio
async def test_qzone_send_validates_text_and_rights_without_api():
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        for content in ("", "   ", None):
            assert (await am.send_qzone_message(content))["status"] == "denied"
        for right in (0, 2, 32, 256, "64", True, None):
            assert (await am.send_qzone_message("内容", right))["status"] == "denied"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_qzone_send_missing_ids_is_uncertain_not_success():
    bot = FakeBot(zone_responses={"send_qzone_msg": {}})
    with am.turn_context(_context(bot, user="900")):
        result = await am.send_qzone_message("内容")
    assert result["status"] == "uncertain"
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_qzone_delete_success_and_failure():
    bot = FakeBot(zone_responses={"delete_qzone_msg": {}})
    with am.turn_context(_context(bot, user="900")):
        assert (await am.delete_qzone_message("t1"))["status"] == "ok"
        assert (await am.delete_qzone_message(" "))["status"] == "denied"
    assert bot.calls == [("delete_qzone_msg", {"tid": "t1"})]

    failed = FakeBot(
        zone_responses={"delete_qzone_msg": RuntimeError("delete not found")}
    )
    with am.turn_context(_context(failed, user="900")):
        result = await am.delete_qzone_message("missing")
    assert result["status"] == "not_found"
    assert len(failed.calls) == 1


@pytest.mark.asyncio
async def test_qzone_handlers_require_superuser_and_no_turn():
    bot = FakeBot()
    for call in (
        am.probe_qzone,
        am.list_qzone_messages,
        lambda: am.send_qzone_message("内容"),
        lambda: am.delete_qzone_message("t1"),
    ):
        assert (await call())["status"] == "denied"
        with am.turn_context(_context(bot, user="700")):
            assert (await call())["status"] == "denied"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_management_tools_require_current_turn_context():
    bot = FakeBot()
    assert (await am.recall_own_message("1"))["status"] == "denied"
    assert (await am.recall_group_member_message("1"))["status"] == "denied"
    assert (await am.list_group_files())["status"] == "denied"
    assert (await am.get_group_file("1"))["status"] == "denied"
    assert (await am.download_group_file("1"))["status"] == "denied"
    assert (await am.probe_qzone())["status"] == "denied"
    assert (await am.list_qzone_messages())["status"] == "denied"
    assert (await am.send_qzone_message("内容"))["status"] == "denied"
    assert (await am.delete_qzone_message("t1"))["status"] == "denied"
    assert bot.calls == []


def test_own_message_logging_does_not_leak_message_id(caplog):
    ledger = outbound.SelfMessageLedger()
    with caplog.at_level(logging.DEBUG, logger=outbound.__name__):
        ledger.record("10001", "text", "group:555", "987654321")
        assert ledger.lookup("10001", "group:555", "987654321")
    assert "987654321" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prepare", "args", "api", "expected_params"),
    [
        (
            am.mute_group_member,
            ("701", 60),
            "set_group_ban",
            {"group_id": 555, "user_id": 701, "duration": 60},
        ),
        (
            am.unmute_group_member,
            ("701",),
            "set_group_ban",
            {"group_id": 555, "user_id": 701, "duration": 0},
        ),
        (
            am.kick_group_member,
            ("701",),
            "set_group_kick",
            {"group_id": 555, "user_id": 701},
        ),
        (
            am.ban_group_member,
            ("701",),
            "set_group_ban",
            {
                "group_id": 555,
                "user_id": 701,
                "duration": am.MAX_MUTE_SECONDS,
            },
        ),
        (
            am.unban_group_member,
            ("701",),
            "set_group_ban",
            {"group_id": 555, "user_id": 701, "duration": 0},
        ),
    ],
)
async def test_group_actions_require_admin_message_confirmation(
    prepare, args, api, expected_params
):
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        pending = await prepare(*args)
        assert pending["status"] == "ok"
        assert pending["expires_in"] == am.GROUP_ACTION_TTL_SECONDS
        assert pending["confirmation_channel"] == "private"
        assert _group_action_calls(bot) == []  # prepare 不产生群管理副作用
        assert [name for name, _ in bot.calls] == ["send_private_msg"]
        assert bot.calls[0][1]["user_id"] == 900
        code = _private_confirmation_code(bot)
        assert code not in json.dumps(pending, ensure_ascii=False)
        assert pending["confirmation_code_masked"] == f"{code[:2]}****"
        assert code not in am._pending_group_actions
        assert am._code_hash(code) in am._pending_group_actions

        # 模型工具不能自证执行；确认码不因模型尝试而失效。
        denied = await am.confirm_group_action(code)
        assert denied["status"] == "denied"
        assert denied["reason"] == "manual_admin_confirmation_required"
        assert _group_action_calls(bot) == []
        assert am._code_hash(code) in am._pending_group_actions

        event = _admin_confirm_event(bot, code)
        assert am._group_confirm_rule(event) is True
        result = await am.handle_group_confirm_event(event, bot=bot)
        assert result["status"] == "ok"
        assert result["group_id"] == "555"
        assert result["target"] == "701"
        assert am._pending_group_actions == {}

        # 同一确认码不可重放。
        replay = await am.handle_group_confirm_event(event, bot=bot)
        assert replay["status"] == "denied"
    assert _group_action_calls(bot) == [(api, expected_params)]
    assert {name for name, _ in bot.calls} == {"send_private_msg", api}


@pytest.mark.asyncio
async def test_group_confirmation_code_never_enters_tool_result_or_logs(caplog):
    bot = FakeBot()
    with caplog.at_level(logging.DEBUG):
        with am.turn_context(_context(bot, user="900")):
            pending = await am.kick_group_member("701")
            code = _private_confirmation_code(bot)
            assert code not in json.dumps(pending, ensure_ascii=False)
            assert code not in repr(am._pending_group_actions)
            await am.confirm_group_action(code)
            result = await am.handle_group_confirm_event(
                _admin_confirm_event(bot, code), bot=bot
            )
            assert result["status"] == "ok"
    assert code not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["0900", "010001", "0"])
async def test_group_action_rejects_leading_zero_targets(target):
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        result = await am.ban_group_member(target)
        assert result["status"] == "denied"
        assert result["reason"] == "invalid_user_id"
    assert bot.calls == []
    assert am._pending_group_actions == {}


@pytest.mark.asyncio
async def test_group_action_target_must_be_explicit_and_unprotected():
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        for target in ("10001", "900", "*", "７０１", "701a", "", None, 701.5):
            result = await am.ban_group_member(target)
            assert result["status"] == "denied", target
    assert bot.calls == []
    assert am._pending_group_actions == {}


@pytest.mark.asyncio
async def test_group_action_requires_superuser_and_allowed_group():
    bot = FakeBot()
    with am.turn_context(_context(bot, user="700")):
        assert (await am.ban_group_member("701"))["status"] == "denied"
    with am.turn_context(_context(bot, user="900", group="999")):
        assert (await am.ban_group_member("701"))["status"] == "denied"
    with am.turn_context(_context(bot, user="900", group=None)):
        assert (await am.ban_group_member("701"))["status"] == "denied"
    token = am.turn_context_var().set(None)
    try:
        assert (await am.ban_group_member("701"))["status"] == "denied"
    finally:
        am.turn_context_var().reset(token)
    assert bot.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [0, -1, True, 1.5, "60", am.MAX_MUTE_SECONDS + 1])
async def test_group_mute_rejects_invalid_duration(duration):
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        assert (await am.mute_group_member("701", duration))["status"] == "denied"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_group_confirmation_requires_bound_admin_message(monkeypatch):
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        pending = await am.kick_group_member("701")
        assert pending["status"] == "ok"
        code = _private_confirmation_code(bot)

    # 普通群成员即使知道确认码，rule 与 handler 都拒绝且不消费正确管理员码。
    member = _admin_confirm_event(bot, code, user="700", group="555")
    assert am._group_confirm_rule(member) is False
    assert (await am.handle_group_confirm_event(member, bot=bot))["status"] == "denied"

    # 白名单内其他群、非白名单群、换 bot 均拒绝执行。
    cross_group = _admin_confirm_event(bot, code, user="900", group="666")
    assert am._group_confirm_rule(cross_group) is True
    assert (await am.handle_group_confirm_event(cross_group, bot=bot))[
        "reason"
    ] == "confirmation_context_mismatch"
    outside = _admin_confirm_event(bot, code, user="900", group="999")
    assert am._group_confirm_rule(outside) is False
    assert (await am.handle_group_confirm_event(outside, bot=bot))["status"] == "denied"
    other_bot = _admin_confirm_event(bot, code, self_id="10002")
    assert (await am.handle_group_confirm_event(other_bot, bot=bot))[
        "reason"
    ] == "confirmation_context_mismatch"

    # 另一名管理员也不能兑换不属于自己的确认码。
    monkeypatch.setattr(am.acl, "_get_superusers", lambda: {"900", "901"})
    other_admin = _admin_confirm_event(bot, code, user="901", group="555")
    assert am._group_confirm_rule(other_admin) is True
    assert (await am.handle_group_confirm_event(other_admin, bot=bot))[
        "reason"
    ] == "confirmation_context_mismatch"
    monkeypatch.setattr(am.acl, "_get_superusers", lambda: {"900"})
    assert _group_action_calls(bot) == []

    # 正确管理员本人同群回复才执行；一次后重放拒绝。
    good = _admin_confirm_event(bot, code)
    assert am._group_confirm_rule(good) is True
    result = await am.handle_group_confirm_event(good, bot=bot)
    assert result["status"] == "ok"
    assert (await am.handle_group_confirm_event(good, bot=bot))["status"] == "denied"
    assert _group_action_calls(bot) == [
        ("set_group_kick", {"group_id": 555, "user_id": 701})
    ]


@pytest.mark.asyncio
async def test_group_confirmation_expires_and_rechecks_operator(monkeypatch):
    bot = FakeBot()
    now = [100.0]
    monkeypatch.setattr(am.time, "monotonic", lambda: now[0])
    with am.turn_context(_context(bot, user="900")):
        pending = await am.kick_group_member("701")
        assert pending["status"] == "ok"
        code = _private_confirmation_code(bot)
        now[0] += am.GROUP_ACTION_TTL_SECONDS
        expired_event = _admin_confirm_event(bot, code)
        result = await am.handle_group_confirm_event(expired_event, bot=bot)
        assert result["status"] == "denied"
        assert result["reason"] == "confirmation_expired"
        assert am._pending_group_actions == {}

        # 操作者失去超管身份：不能再准备，也不能兑换已签发确认码。
        prepared = await am.kick_group_member("701")
        assert prepared["status"] == "ok"
        live_code = _private_confirmation_code(bot)
        monkeypatch.setattr(am.acl, "_get_superusers", lambda: set())
        assert (await am.kick_group_member("701"))["status"] == "denied"
        live_event = _admin_confirm_event(bot, live_code)
        assert am._group_confirm_rule(live_event) is False
        assert (await am.handle_group_confirm_event(live_event, bot=bot))[
            "status"
        ] == "denied"
    assert _group_action_calls(bot) == []


@pytest.mark.asyncio
async def test_group_action_timeout_is_uncertain_and_never_retried(monkeypatch):
    monkeypatch.setattr(am, "_GROUP_ACTION_TIMEOUT_SECONDS", 0.01)
    bot = FakeBot(group_action_delay=1.0)
    with am.turn_context(_context(bot, user="900")):
        prepared = await am.kick_group_member("701")
        assert prepared["status"] == "ok"
        code = _private_confirmation_code(bot)
        event = _admin_confirm_event(bot, code)
        result = await am.handle_group_confirm_event(event, bot=bot)
        assert result["status"] == "uncertain"
        assert result["retryable"] is False
        # 超时后结果不确定，确认码已消费，禁止重放；重新准备不会自动执行动作。
        assert (await am.handle_group_confirm_event(event, bot=bot))[
            "status"
        ] == "denied"
        assert (await am.kick_group_member("701"))["status"] == "ok"
    assert len(_group_action_calls(bot)) == 1
    assert _group_action_calls(bot)[0][0] == "set_group_kick"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected_status"),
    [
        (None, "ok"),
        ({}, "ok"),
        ({"message_id": 123}, "ok"),
        ([], "ok"),
    ],
)
async def test_group_action_success_uses_real_nonebot_data_contract(
    response, expected_status
):
    """真实 OneBot v11 call_api 成功返回 data（可为 None/空/对象），无 status 包装。"""
    bot = FakeBot(group_action_response=response)
    with am.turn_context(_context(bot, user="900")):
        pending = await am.ban_group_member("701")
        assert pending["status"] == "ok"
        code = _private_confirmation_code(bot)
        result = await am.handle_group_confirm_event(
            _admin_confirm_event(bot, code), bot=bot
        )
        assert result["status"] == expected_status
    assert _group_action_calls(bot) == [
        (
            "set_group_ban",
            {
                "group_id": 555,
                "user_id": 701,
                "duration": am.MAX_MUTE_SECONDS,
            },
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ActionFailed(status="failed", retcode=1202), "not_found"),
        (ActionFailed(status="failed", retcode=555), "denied"),
        (ActionFailed(status="failed", retcode=1404), "unsupported"),
        (
            ActionFailed(status="failed", retcode=1200, wording="群成员不存在"),
            "not_found",
        ),
        (
            ActionFailed(status="failed", retcode=1200, wording="no permission"),
            "denied",
        ),
        (
            ActionFailed(status="failed", retcode=1200, wording="unknown action"),
            "unsupported",
        ),
        (
            ActionFailed(status="failed", retcode=1200, wording="response lost"),
            "uncertain",
        ),
        (TimeoutError("response timed out"), "uncertain"),
        (RuntimeError("response lost"), "uncertain"),
    ],
)
async def test_group_action_action_failed_contract_is_structured(error, status):
    bot = FakeBot(group_action_error=error)
    with am.turn_context(_context(bot, user="900")):
        pending = await am.unban_group_member("701")
        assert pending["status"] == "ok"
        code = _private_confirmation_code(bot)
        result = await am.handle_group_confirm_event(
            _admin_confirm_event(bot, code), bot=bot
        )
        assert result["status"] == status
    assert _group_action_calls(bot) == [
        (
            "set_group_ban",
            {"group_id": 555, "user_id": 701, "duration": 0},
        )
    ]


@pytest.mark.asyncio
async def test_group_confirmation_private_delivery_failure_discards_pending():
    bot = FakeBot(private_error=RuntimeError("private blocked"))
    with am.turn_context(_context(bot, user="900")):
        result = await am.ban_group_member("701")
        assert result["status"] == "denied"
        assert result["reason"] == "confirmation_delivery_failed"
        assert am._pending_group_actions == {}
    assert _group_action_calls(bot) == []


@pytest.mark.asyncio
async def test_group_action_pending_map_is_bounded():
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        for i in range(1, am._MAX_PENDING_GROUP_ACTIONS + 5):
            pending = await am.ban_group_member(str(700 + i))
            assert pending["status"] == "ok"
        codes = _private_confirmation_codes(bot)
        assert len(codes) == am._MAX_PENDING_GROUP_ACTIONS + 4
        assert len(am._pending_group_actions) == am._MAX_PENDING_GROUP_ACTIONS
        assert (
            await am.handle_group_confirm_event(
                _admin_confirm_event(bot, codes[0]), bot=bot
            )
        )["status"] == "denied"
        result = await am.handle_group_confirm_event(
            _admin_confirm_event(bot, codes[-1]), bot=bot
        )
        assert result["status"] == "ok"
    assert _group_action_calls(bot) == [
        (
            "set_group_ban",
            {
                "group_id": 555,
                "user_id": 700 + am._MAX_PENDING_GROUP_ACTIONS + 4,
                "duration": am.MAX_MUTE_SECONDS,
            },
        )
    ]


@pytest.mark.asyncio
async def test_registered_group_confirmation_round_trip():
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry(
        PermissionChecker(superusers={"900"}, allowed_groups={"555"})
    )
    am.register_management_skills(registry)
    bot = FakeBot()
    with am.turn_context(_context(bot, user="900")):
        raw = await registry.execute(
            "qq_group_mute",
            user_id="900",
            group_id="555",
            target_user_id="701",
            duration_seconds=60,
        )
        pending = json.loads(raw)
        assert pending["status"] == "ok"
        assert _group_action_calls(bot) == []
        code = _private_confirmation_code(bot)
        assert code not in raw

        denied_raw = await registry.execute(
            "qq_group_confirm",
            user_id="900",
            group_id="555",
            confirmation_code=code,
        )
        denied = json.loads(denied_raw)
        assert denied["status"] == "denied"
        assert denied["reason"] == "manual_admin_confirmation_required"
        assert _group_action_calls(bot) == []

        result = await am.handle_group_confirm_event(
            _admin_confirm_event(bot, code), bot=bot
        )
        assert result["status"] == "ok"
    assert _group_action_calls(bot) == [
        ("set_group_ban", {"group_id": 555, "user_id": 701, "duration": 60})
    ]


@pytest.mark.asyncio
async def test_registered_management_uncertain_result_has_engine_prefix():
    from agentcore.skills.permissions import PermissionChecker
    from agentcore.skills.registry import SkillRegistry

    registry = SkillRegistry(
        PermissionChecker(superusers={"900"}, allowed_groups={"555"})
    )
    am.register_management_skills(registry)
    bot = FakeBot(private_error=TimeoutError("private response lost"))
    with am.turn_context(_context(bot, user="900")):
        raw = await registry.execute(
            "qq_group_ban",
            user_id="900",
            group_id="555",
            target_user_id="701",
        )
    assert raw.startswith("uncertain: ")
    payload = json.loads(raw[len("uncertain: ") :])
    assert payload["status"] == "uncertain"
    assert payload["reason"] == "confirmation_delivery_unconfirmed"
    assert payload["retryable"] is False
    assert am._pending_group_actions == {}
    assert _group_action_calls(bot) == []
