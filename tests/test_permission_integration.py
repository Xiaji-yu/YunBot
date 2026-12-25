"""入口 ACL 与 agent 轮次授权接线集成测试。

确认语义：superuser 私聊不受 ALLOWED_GROUPS 限制，群聊必须在现有群白名单内；
普通数字用户在白名单群内可进入 agent，但仅获得 public low 只读技能与 low
只读 QQ 命令。普通用户私聊、非白名单群仍不可用，黑名单静默。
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

    def test_ordinary_group_member_enters_only_allowed_group(self, gate):
        assert matcher.is_allowed(_event("30003", "20002"))
        assert not matcher.is_allowed(_event("30003", "99999"))

    @pytest.mark.parametrize("user_id", ["", "cron:j1"])
    def test_non_numeric_identity_never_enters_agent_group(self, gate, user_id):
        assert not matcher.is_allowed(_event(user_id, "20002"))

    def test_non_superuser_private_remains_denied(self, gate):
        assert not matcher.is_allowed(_event("30003", None))

    def test_empty_group_allowlist_denies_superuser_group(self, gate, monkeypatch):
        monkeypatch.setattr(acl, "ALLOWED_GROUPS", set())
        assert matcher.is_allowed(_event("10001", None))
        assert not matcher.is_allowed(_event("10001", "20002"))

    def test_blocked_member_denied_in_allowlisted_group(self, gate, monkeypatch):
        monkeypatch.setattr(acl, "BLOCKED_USERS", {"30003"})
        assert not matcher.is_allowed(_event("30003", "20002"))

    @pytest.mark.asyncio
    async def test_blocked_member_is_silent_before_payload(self, gate, monkeypatch):
        from nonebot.exception import FinishedException

        monkeypatch.setattr(acl, "BLOCKED_USERS", {"30003"})
        finished = []

        class FakeMatcher:
            async def finish(self, message=None):
                finished.append(message)
                raise FinishedException(message)

        monkeypatch.setattr(matcher, "chat_matcher", FakeMatcher())

        def boom(*args, **kwargs):
            raise AssertionError("黑名单消息不得组装 payload")

        monkeypatch.setattr(matcher, "build_payload", boom)
        with pytest.raises(FinishedException):
            await matcher.handle_chat(_event("30003", "20002"))
        assert finished == [None]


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
        registry.register(
            "private_tool", "私聊技能", {}, permission="private", read_only=True
        )(handler)
        registry.register(
            "restricted_tool",
            "受限技能",
            {},
            permission="restricted",
            read_only=True,
        )(handler)
        registry.register(
            "medium_read_tool", "中档只读", {}, min_level="medium", read_only=True
        )(handler)
        registry.register(
            "low_write_tool", "低档写技能", {}, min_level="low", read_only=False
        )(handler)
        registry.register(
            "low_readonly_subset",
            "低档只读子集",
            {},
            min_level="low",
            low_readonly=True,
        )(handler)
        registry.register(
            "run_command",
            "命令执行",
            {},
            permission="superuser",
            min_level="medium",
            read_only=False,
        )(handler)
        return registry

    def test_superuser_group_high_sees_write_and_shell_commands(self, monkeypatch):
        registry = self._registry(monkeypatch, "high")
        names = {s["function"]["name"] for s in registry.get_schemas("10001", "20002")}
        assert "read_tool" in names
        assert "write_tool" in names and "shell_tool" in names
        assert "command_tool" in names

    def test_superuser_group_medium_allows_command_not_arbitrary_shell(
        self, monkeypatch
    ):
        registry = self._registry(monkeypatch, "medium")
        names = {s["function"]["name"] for s in registry.get_schemas("10001", "20002")}
        assert "read_tool" in names and "command_tool" in names
        assert "shell_tool" not in names

    @pytest.mark.asyncio
    async def test_ordinary_member_only_executes_public_low_readonly(self, monkeypatch):
        from agentcore.skills import search as search_mod
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")

        async def fake_search(query: str, max_results: int | None = None) -> str:
            return f"hit:{query}"

        monkeypatch.setattr(search_mod, "search_web", fake_search)
        manifest, _ = search_mod.create_search_skill()
        registry = SkillRegistry(
            PermissionChecker(
                superusers={"10001"},
                allowed_groups={"20002"},
                default_permission="public",
            )
        )
        registry.install(manifest, handler=fake_search)
        registry.mark_read_only("search_web")
        registry.register("public_read", "公开只读", {}, read_only=True)(fake_search)
        registry.register(
            "private_read", "私聊技能", {}, permission="private", read_only=True
        )(fake_search)
        registry.register(
            "restricted_read",
            "受限技能",
            {},
            permission="restricted",
            read_only=True,
        )(fake_search)
        registry.register(
            "superuser_read",
            "管理技能",
            {},
            permission="superuser",
            read_only=True,
        )(fake_search)
        registry.register(
            "medium_read", "中档只读", {}, min_level="medium", read_only=True
        )(fake_search)
        registry.register("public_write", "公开写", {})(fake_search)
        registry.register(
            "run_shell", "任意 shell", {}, min_level="high", read_only=False
        )(fake_search)
        registry.register(
            "run_command",
            "命令执行",
            {},
            permission="superuser",
            min_level="medium",
            read_only=False,
        )(fake_search)
        registry.register(
            "low_readonly_subset",
            "低档只读子集",
            {},
            min_level="low",
            low_readonly=True,
        )(fake_search)

        names = {s["function"]["name"] for s in registry.get_schemas("30003", "20002")}
        assert names == {"search_web", "public_read"}
        assert (
            await registry.execute(
                "search_web", user_id="30003", group_id="20002", query="yunbot"
            )
            == "hit:yunbot"
        )
        assert (
            await registry.execute(
                "public_read", user_id="30003", group_id="20002", query="basic"
            )
            == "hit:basic"
        )
        for name in (
            "private_read",
            "restricted_read",
            "superuser_read",
            "medium_read",
            "public_write",
            "run_shell",
            "run_command",
            "low_readonly_subset",
        ):
            assert (
                await registry.execute(
                    name, user_id="30003", group_id="20002", query="x"
                )
                == f"Error: unknown skill {name}"
            )

    @pytest.mark.asyncio
    async def test_ordinary_member_handler_level_is_low(self, monkeypatch):
        from agentcore.skills.levels import current_level
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        registry = SkillRegistry(
            PermissionChecker(superusers={"10001"}, allowed_groups={"20002"})
        )

        @registry.register("level_probe", "级别探针", {}, read_only=True)
        async def probe() -> str:
            return current_level()

        assert (
            await registry.execute("level_probe", user_id="30003", group_id="20002")
            == "low"
        )
        assert (
            await registry.execute("level_probe", user_id="cron:j1", group_id=None)
            == "low"
        )
        assert current_level() == "high"

    @pytest.mark.asyncio
    async def test_non_trusted_cron_keeps_public_readonly_across_targets(
        self, monkeypatch
    ):
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        registry = SkillRegistry(
            PermissionChecker(superusers={"10001"}, allowed_groups={"20002"})
        )

        async def handler(**kwargs):
            return "ok"

        registry.register("public_read", "公开只读", {}, read_only=True)(handler)
        registry.register("search_web", "网页搜索", {}, read_only=True)(handler)
        registry.register("public_write", "公开写技能", {})(handler)
        registry.register(
            "private_only", "私聊技能", {}, sessions="private", read_only=True
        )(handler)
        for user_id in ("cron:j1", "cron:j2"):
            for group_id in ("20002", None):
                names = {
                    schema["function"]["name"]
                    for schema in registry.get_schemas(user_id, group_id)
                }
                expected = {"public_read", "search_web"}
                if group_id is None:
                    # public + read_only + sessions=private 的技能可在 cron
                    # 私聊目标使用；permission=private 仍由另一条门禁拒绝。
                    expected.add("private_only")
                assert names == expected
                assert (
                    await registry.execute(
                        "public_read", user_id=user_id, group_id=group_id
                    )
                    == "ok"
                )
                assert await registry.execute(
                    "private_only", user_id=user_id, group_id=group_id
                ) == ("ok" if group_id is None else "Error: unknown skill private_only")
                assert (
                    await registry.execute(
                        "public_write", user_id=user_id, group_id=group_id
                    )
                    == "Error: unknown skill public_write"
                )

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
    async def test_group_privileges_follow_real_level(self, wired, monkeypatch):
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
        assert seen == ["high_readonly", "medium", "high"]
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
