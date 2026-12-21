"""入口 ACL 与 agent 轮次授权接线集成测试。

确认语义：agent 只面向 SUPERUSERS，不存在普通用户白名单；superuser 私聊
不受 ALLOWED_GROUPS 限制，superuser 群聊必须在现有群白名单内。普通用户
（包括命中群白名单的群成员）私聊/群聊均不得进入 agent。
"""

import asyncio
import importlib
from types import SimpleNamespace

import pytest

acl = importlib.import_module("plugins.qq_agent_adapter.acl")
matcher = importlib.import_module("plugins.qq_agent_adapter.matcher")


def _event(user_id: str, group_id: str | None):
    return SimpleNamespace(
        get_user_id=lambda: user_id,
        group_id=group_id,
        self_id="bot",
    )


@pytest.fixture()
def gate(monkeypatch):
    monkeypatch.setattr(acl, "_get_superusers", lambda: {"10001"})
    monkeypatch.setattr(acl, "BLOCKED_USERS", set())
    monkeypatch.setattr(acl, "ALLOWED_GROUPS", {"20002", "20003"})


class TestEntryAcl:
    def test_superuser_private_needs_no_group_allowlist(self, gate):
        assert matcher.is_allowed(_event("10001", None))

    def test_superuser_group_still_requires_allowlist(self, gate):
        assert matcher.is_allowed(_event("10001", "20002"))
        assert not matcher.is_allowed(_event("10001", "99999"))

    @pytest.mark.parametrize("group_id", ["20002", "99999"])
    def test_ordinary_group_member_never_enters_agent(self, gate, group_id):
        assert not matcher.is_allowed(_event("30003", group_id))

    def test_non_superuser_private_remains_denied(self, gate):
        assert not matcher.is_allowed(_event("30003", None))

    def test_empty_group_allowlist_denies_superuser_group(self, gate, monkeypatch):
        monkeypatch.setattr(acl, "ALLOWED_GROUPS", set())
        assert matcher.is_allowed(_event("10001", None))
        assert not matcher.is_allowed(_event("10001", "20002"))

    def test_blocked_member_denied_in_allowlisted_group(self, gate, monkeypatch):
        monkeypatch.setattr(acl, "BLOCKED_USERS", {"30003"})
        assert not matcher.is_allowed(_event("30003", "20002"))


class TestPolicyWiring:
    @staticmethod
    def _registry(monkeypatch, level):
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
        registry = SkillRegistry(
            PermissionChecker(
                superusers={"10001"},
                allowed_groups={"20002"},
                default_permission="public",
            )
        )

        async def handler(**kwargs):
            return "ok"

        registry.register("read_tool", "读", {}, read_only=True)(handler)
        registry.register("write_tool", "写", {}, min_level="high", read_only=False)(
            handler
        )
        registry.register(
            "command_tool", "命令", {}, min_level="medium", read_only=False
        )(handler)
        registry.register(
            "shell_tool", "任意 shell", {}, min_level="high", read_only=False
        )(handler)
        return registry

    def test_superuser_group_high_read_only_denies_high_commands(self, monkeypatch):
        registry = self._registry(monkeypatch, "high")
        names = {s["function"]["name"] for s in registry.get_schemas("10001", "20002")}
        assert "read_tool" in names
        assert "write_tool" not in names and "shell_tool" not in names
        # high 是只读上限，但仍保留 medium 档命令能力（复审确认口径）。
        assert "command_tool" in names

    def test_superuser_group_medium_allows_command_not_arbitrary_shell(
        self, monkeypatch
    ):
        registry = self._registry(monkeypatch, "medium")
        names = {s["function"]["name"] for s in registry.get_schemas("10001", "20002")}
        assert "read_tool" in names and "command_tool" in names
        assert "shell_tool" not in names

    def test_ordinary_member_gains_no_admin_skill(self, monkeypatch):
        from agentcore.skills.permissions import PermissionChecker

        checker = PermissionChecker(
            superusers={"10001"},
            allowed_groups={"20002"},
            default_permission="public",
        )
        assert not checker.is_allowed(
            "admin_tool",
            "30003",
            "20002",
            skill_permission="superuser",
            read_only=True,
            sessions="private",
            group_extra=True,
        )
        assert not checker.is_allowed(
            "admin_tool",
            "30003",
            "20002",
            skill_permission="superuser",
            min_level="medium",
        )

    def test_extra_skills_cannot_open_non_readonly_private_skill(self, monkeypatch):
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setenv("AGENT_GROUP_EXTRA_SKILLS", "write_tool,missing")
        registry = SkillRegistry(
            PermissionChecker(superusers={"10001"}, allowed_groups={"20002"})
        )

        async def handler(**kwargs):
            return "ok"

        registry.register(
            "write_tool",
            "写",
            {},
            permission="private",
            read_only=False,
            sessions="private",
        )(handler)
        names = {s["function"]["name"] for s in registry.get_schemas("10001", "20002")}
        assert "write_tool" not in names and "missing" not in names


class TestRoundContext:
    @pytest.fixture()
    def wired(self, monkeypatch):
        adapter = importlib.import_module("plugins.qq_agent_adapter")
        agent_management = importlib.import_module(
            "plugins.qq_agent_adapter.agent_management"
        )

        bot = SimpleNamespace(self_id="90001")
        monkeypatch.setattr(matcher, "get_bot", lambda preferred=None: bot)
        monkeypatch.setattr(adapter, "_superuser_ids", lambda: ["10001"])
        monkeypatch.setattr(acl, "_get_superusers", lambda: {"10001"})
        monkeypatch.setattr(acl, "ALLOWED_GROUPS", {"20002"})
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        return agent_management

    @staticmethod
    def _payload(group_id=None):
        return {
            "user_id": "10001",
            "group_id": group_id,
            "self_id": "90001",
            "sender_card": "",
            "chat_target": "test",
        }

    @pytest.mark.asyncio
    async def test_context_installed_for_engine_and_cleared_after(
        self, wired, monkeypatch
    ):
        seen = []

        async def run(context, text, **kwargs):
            seen.append(wired.current_context())
            return "ok"

        monkeypatch.setattr(matcher, "engine", SimpleNamespace(run=run))
        assert await matcher._run_and_format(self._payload(), "hi", [], None) == "ok"
        assert seen[0].user_id == "10001" and seen[0].self_id == "90001"
        assert seen[0].privilege == "private"
        assert wired.current_context() is None

    @pytest.mark.asyncio
    async def test_context_cleared_after_engine_exception(self, wired, monkeypatch):
        async def run(context, text, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(matcher, "engine", SimpleNamespace(run=run))
        await matcher._run_and_format(self._payload(), "hi", [], None)
        assert wired.current_context() is None

    @pytest.mark.asyncio
    async def test_group_high_is_readonly_and_medium_executes(self, wired, monkeypatch):
        seen = []

        async def run(context, text, **kwargs):
            seen.append(wired.current_context().privilege)
            return "ok"

        monkeypatch.setattr(matcher, "engine", SimpleNamespace(run=run))
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        await matcher._run_and_format(self._payload("20002"), "hi", [], None)
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
        await matcher._run_and_format(self._payload("20002"), "hi", [], None)
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        await matcher._run_and_format(self._payload("20002"), "hi", [], None)
        assert seen == ["high_readonly", "medium", "medium"]
        assert wired.current_context() is None

    @pytest.mark.asyncio
    async def test_concurrent_turns_do_not_mix_identity(self, wired, monkeypatch):
        seen = []

        async def run(context, text, **kwargs):
            current = wired.current_context()
            seen.append((current.user_id, current.group_id))
            await asyncio.sleep(0)
            assert wired.current_context() is current
            return "ok"

        monkeypatch.setattr(matcher, "engine", SimpleNamespace(run=run))
        await asyncio.gather(
            matcher._run_and_format(self._payload(), "a", [], None),
            matcher._run_and_format(
                {**self._payload(), "user_id": "30003", "group_id": "20002"},
                "b",
                [],
                None,
            ),
        )
        assert set(seen) == {("10001", None), ("30003", "20002")}
        assert wired.current_context() is None
