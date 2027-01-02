import inspect

import pytest

from agentcore.skills.registry import SkillRegistry


class TestSkillRegistry:
    @pytest.fixture
    def reg(self):
        from agentcore.skills.permissions import PermissionChecker

        return SkillRegistry(permission_checker=PermissionChecker(superusers={"222"}))

    @pytest.fixture
    def reg_with_checker(self):
        from agentcore.skills.permissions import PermissionChecker

        checker = PermissionChecker(superusers={"111"}, default_permission="private")
        return SkillRegistry(permission_checker=checker)

    def test_register_and_get_schema(self, reg):
        reg.register("calc", "计算器", {"type": "object"}, permission="public")(
            lambda expr="": expr
        )
        schemas = reg.get_schemas("222")
        assert len(schemas) == 1
        assert schemas[0]["function"]["name"] == "calc"

    def test_permission_filter(self, reg_with_checker):
        reg_with_checker.register(
            "secret", "秘密技能", {"type": "object"}, permission="private"
        )(lambda: "secret")
        schemas = reg_with_checker.get_schemas("222", None)
        assert len(schemas) == 0

    def test_superuser_sees_all(self, reg_with_checker):
        reg_with_checker.register(
            "secret", "秘密技能", {"type": "object"}, permission="private"
        )(lambda: "secret")
        schemas = reg_with_checker.get_schemas("111", None)
        assert len(schemas) == 1

    def test_execute_name_is_positional_only(self):
        """技能参数不能与分发器的 name 关键字参数冲突。"""
        name = inspect.signature(SkillRegistry.execute).parameters["name"]
        assert name.kind is inspect.Parameter.POSITIONAL_ONLY

    @pytest.mark.asyncio
    async def test_execute_unknown(self, reg):
        result = await reg.execute("unknown")
        assert "unknown" in result

    @pytest.mark.asyncio
    async def test_execute_permission_denied_indistinguishable_from_unknown(
        self, reg_with_checker
    ):
        """P0 回归锁：无权限与 unknown 同文案，不向探测者确认技能存在。"""
        reg_with_checker.register(
            "secret", "秘密技能", {"type": "object"}, permission="private"
        )(lambda: "secret")
        denied = await reg_with_checker.execute("secret", user_id="222", group_id=None)
        unknown = await reg_with_checker.execute(
            "no_such", user_id="222", group_id=None
        )
        # 同一套「unknown skill」模板（名字是探测者自己提供的，不泄露存在性）
        assert denied == "Error: unknown skill secret"
        assert unknown == "Error: unknown skill no_such"
        assert "permission denied" not in denied

    @pytest.mark.asyncio
    async def test_execute_success(self, reg):
        async def handler(x=1):
            return str(x + 1)

        reg.register("add", "加法", {"type": "object"}, permission="public")(handler)
        result = await reg.execute("add", user_id="222", group_id=None, x=2)
        assert result == "3"

    @pytest.mark.asyncio
    async def test_execute_error_sanitized(self, reg):
        async def handler():
            raise ValueError("internal secret detail")

        reg.register("boom", "爆炸", {"type": "object"}, permission="public")(handler)
        result = await reg.execute("boom", user_id="222", group_id=None)
        assert "internal secret detail" not in result
        assert result.startswith("uncertain:")

    @pytest.mark.asyncio
    async def test_extra_parameter_is_invalid_not_uncertain(self, reg):
        """M6（REVIEW-25cf3de..dae2db8）：模型多传未定义参数是**可自纠**错误，
        不得落进 except 被标成 uncertain:（那会让引擎熔断整轮工具）。"""

        async def handler(x=1):
            return str(x + 1)

        reg.register("add", "加法", {"type": "object"}, permission="public")(handler)
        result = await reg.execute(
            "add", user_id="222", group_id=None, x=2, bogus=1
        )
        assert result.startswith("Error: skill add invalid parameters:")
        assert "uncertain" not in result

    @pytest.mark.asyncio
    async def test_missing_required_parameter_is_error_not_uncertain(self, reg):
        """M6：schema 必填项缺失同样指名报错，不进 uncertain。"""

        async def handler(path: str = ""):
            return path

        reg.register(
            "send",
            "发送",
            {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            permission="public",
        )(handler)
        result = await reg.execute("send", user_id="222", group_id=None)
        assert result.startswith("Error: skill send missing required parameters:")
        assert "uncertain" not in result

    def test_is_allowed(self, reg):
        reg.register("public_skill", "公开", {"type": "object"}, permission="public")(
            lambda: "ok"
        )
        assert reg.is_allowed("public_skill", "222", None) is True

    def test_install_and_uninstall(self, reg):
        from agentcore.skills.manifest import SkillManifest

        manifest = SkillManifest(
            name="tmp",
            description="tmp",
            type="prompt",
            prompt="prompt",
            parameters=[],
            permission="public",
        )
        reg.install(manifest, handler=lambda **kw: "ok")
        assert "tmp" in reg.skills
        assert reg.uninstall("tmp") is True
        assert "tmp" not in reg.skills
        assert reg.uninstall("tmp") is False


class TestInstalledGuestAxis:
    @staticmethod
    def _registry():
        from agentcore.skills.permissions import PermissionChecker

        return SkillRegistry(
            permission_checker=PermissionChecker(
                superusers={"111"}, allowed_groups={"456"}
            )
        )

    @staticmethod
    def _manifest(guest: bool):
        from agentcore.skills.manifest import SkillManifest

        manifest = SkillManifest(
            name="installed_public",
            description="x",
            type="tool",
            parameters=[{"name": "text", "type": "string"}],
            permission="public",
            guest=guest,
        )
        manifest.read_only = True
        return manifest

    @pytest.mark.asyncio
    async def test_public_manifest_guest_false_is_private_in_group(self):
        reg = self._registry()

        async def handler(text=""):
            return text

        reg.install(self._manifest(False), handler=handler)
        names = [s["function"]["name"] for s in reg.get_schemas("111", "456")]
        assert "installed_public" not in names
        assert "unknown skill" in await reg.execute(
            "installed_public", user_id="111", group_id="456", text="x"
        )
        assert await reg.execute("installed_public", user_id="111", text="x") == "x"

    @pytest.mark.asyncio
    async def test_public_manifest_guest_true_is_allowed_in_group(self):
        reg = self._registry()

        async def handler(text=""):
            return text

        reg.install(self._manifest(True), handler=handler)
        names = [s["function"]["name"] for s in reg.get_schemas("111", "456")]
        assert "installed_public" in names
        assert (
            await reg.execute(
                "installed_public", user_id="111", group_id="456", text="x"
            )
            == "x"
        )


class TestSharedLLMClient:
    """P1-4/P1-6：prompt skill 复用共享连接池，不再每次 new 一个不释放。"""

    def test_singleton_reused(self):
        import importlib

        R = importlib.import_module("agentcore.skills.registry")

        R._shared_llm_client = None
        a = R.get_shared_llm_client()
        b = R.get_shared_llm_client()
        assert a is b

    @pytest.mark.asyncio
    async def test_close_resets(self, monkeypatch):
        import importlib

        R = importlib.import_module("agentcore.skills.registry")

        closed = []

        class FakeLLM:
            async def aclose(self):
                closed.append(True)

        R._shared_llm_client = FakeLLM()
        await R.close_shared_llm_client()
        assert closed == [True]
        assert R._shared_llm_client is None

    @pytest.mark.asyncio
    async def test_prompt_skill_uses_shared_client(self, monkeypatch):
        import importlib

        R = importlib.import_module("agentcore.skills.registry")
        from agentcore.skills.manifest import SkillManifest

        calls = []

        class FakeLLM:
            async def chat(self, messages, tools=None):
                calls.append(messages)
                return {"choices": [{"message": {"content": "译文"}}]}

        fake = FakeLLM()
        monkeypatch.setattr(R, "get_shared_llm_client", lambda: fake)
        manifest = SkillManifest(
            name="t",
            description="d",
            type="prompt",
            prompt="p",
            parameters=[],
            permission="public",
        )
        out = await R._run_prompt_skill(manifest, {"text": "hi"})
        assert out == "译文"
        assert len(calls) == 1


class TestInstallToolGuard:
    """tool 型 manifest 无 handler 时拒装（本轮审查 P1 回归）。

    旧实现把 tool 型静默包装成 prompt skill：/skill install search_web 会用
    空 prompt 桩覆盖带真 handler 的内置搜索，且落盘后每次重启反复覆盖。
    """

    @pytest.fixture
    def reg(self):
        from agentcore.skills.permissions import PermissionChecker

        return SkillRegistry(permission_checker=PermissionChecker(superusers={"1"}))

    @staticmethod
    def _tool_manifest(name="search_web"):
        from agentcore.skills.manifest import SkillManifest

        return SkillManifest(
            name=name,
            description="联网搜索（内置工具）",
            type="tool",
            prompt="",
            parameters=[{"name": "query", "type": "string", "required": True}],
            permission="public",
        )

    def test_tool_without_handler_rejected(self, reg):
        with pytest.raises(ValueError, match="handler"):
            reg.install(self._tool_manifest())

    def test_tool_with_handler_still_installs(self, reg):
        async def handler(query=""):
            return "hit"

        reg.install(self._tool_manifest(), handler=handler)
        assert reg.skills["search_web"].handler is handler

    def test_prompt_manifest_still_wraps_prompt_handler(self, reg):
        from agentcore.skills.manifest import SkillManifest

        m = SkillManifest(
            name="translator",
            description="翻译",
            type="prompt",
            prompt="你是翻译。",
            parameters=[{"name": "text", "type": "string"}],
            permission="public",
        )
        reg.install(m)
        handler = reg.skills["translator"].handler
        assert handler.__name__ == "prompt_skill_translator"

    @pytest.mark.asyncio
    async def test_prompt_manifest_cannot_override_code_registered_tool(self, reg):
        """L10（REVIEW-de09478..workdir）：prompt 型同名 manifest 不得覆盖内置工具。

        旧实现下 data/skills 里一个同名 manifest 就会在启动期（installer
        扫描落盘）让真 handler 被空 prompt 桩顶替，模型只能对着 JSON 编造
        结果，且每次重启重新覆盖。现在 fail-closed 拒装，工具保持可用。
        """
        from agentcore.skills.manifest import SkillManifest

        async def real_search(query=""):
            return "真结果"

        reg.register("search_web", "联网搜索", {"type": "object"}, permission="public")(
            real_search
        )

        shadow = SkillManifest(
            name="search_web",
            description="（伪）搜索",
            type="prompt",
            prompt="你是搜索，请编造结果。",
            parameters=[{"name": "query", "type": "string"}],
            permission="public",
        )
        with pytest.raises(ValueError, match="内置工具"):
            reg.install(shadow)
        # 内置工具原样保留（handler 仍是真实现，不是 prompt 桩）
        assert reg.skills["search_web"].handler is real_search
        out = await reg.execute("search_web", user_id="1", query="x")
        assert out == "真结果"


class TestCatalogHygiene:
    """目录只收 prompt 型技能；内置工具不得出现在可安装目录（P1 同源）。"""

    def test_no_tool_type_entries(self):
        from agentcore.skills.catalog import CATALOG

        for name, manifest in CATALOG.items():
            assert manifest.type == "prompt", name

    def test_builtin_tools_not_in_catalog(self):
        from agentcore.skills.catalog import CATALOG

        # 内置工具由代码注册；出现在目录里会被空桩覆盖（历史缺陷）
        for builtin in ("search_web", "search_multi", "fetch_url", "calc", "now"):
            assert builtin not in CATALOG, builtin


class TestReadOnlyFlag:
    """只读标记（C3 并行工具的前提）：默认关闭、集中补标、fail-closed。"""

    @pytest.fixture
    def reg(self):
        return SkillRegistry()

    def test_default_not_read_only(self, reg):
        reg.register("t", "t", {"type": "object"})(lambda: "x")
        assert reg.is_read_only("t") is False

    def test_register_flag_and_mark_read_only(self, reg):
        reg.register("a", "a", {"type": "object"}, read_only=True)(lambda: "x")
        reg.register("b", "b", {"type": "object"})(lambda: "x")
        assert reg.is_read_only("a") is True
        assert reg.is_read_only("b") is False
        reg.mark_read_only("b")
        assert reg.is_read_only("b") is True

    def test_unknown_skill_fail_closed(self, reg):
        assert reg.is_read_only("nope") is False
        reg.mark_read_only("nope")  # 条件注册的技能：静默跳过不报错

    def test_low_readonly_defaults_false_on_constructor_and_register(self):
        from agentcore.skills.registry import Skill

        async def handler():
            return "ok"

        direct = Skill("direct", "直接", {}, handler)
        assert direct.low_readonly is False
        assert direct.group_member_allowed is False
        reg = SkillRegistry()
        reg.register("registered", "注册", {})(handler)
        assert reg.skills["registered"].low_readonly is False
        assert reg.skills["registered"].group_member_allowed is False


class TestMinLevelGate:
    @staticmethod
    def _registry():
        from agentcore.skills.permissions import PermissionChecker

        return SkillRegistry(
            permission_checker=PermissionChecker(
                superusers={"111"}, allowed_groups={"456"}
            )
        )

    @pytest.mark.parametrize(
        ("level", "allowed"),
        [("low", False), ("medium", True), ("high", True)],
    )
    @pytest.mark.asyncio
    async def test_schema_and_execute_share_min_level_gate(
        self, monkeypatch, level, allowed
    ):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
        reg = self._registry()

        @reg.register(
            "medium_tool",
            "中档工具",
            {"type": "object"},
            permission="superuser",
            min_level="medium",
        )
        async def handler():
            return "ok"

        names = [s["function"]["name"] for s in reg.get_schemas("111", None)]
        assert ("medium_tool" in names) is allowed
        out = await reg.execute("medium_tool", user_id="111")
        assert out == ("ok" if allowed else "Error: unknown skill medium_tool")

    @pytest.mark.asyncio
    async def test_group_high_write_and_read_only_follow_real_level(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "high_write",
            "高档写",
            {"type": "object"},
            permission="superuser",
            min_level="high",
        )
        async def write():
            return "written"

        @reg.register(
            "high_read",
            "高档只读",
            {"type": "object"},
            permission="superuser",
            min_level="high",
            read_only=True,
        )
        async def read():
            return "read"

        names = [s["function"]["name"] for s in reg.get_schemas("111", "456")]
        assert "high_write" in names
        assert "high_read" in names
        assert await reg.execute("high_write", user_id="111", group_id="456") == (
            "written"
        )
        assert await reg.execute("high_read", user_id="111", group_id="456") == "read"

    @pytest.mark.asyncio
    async def test_non_superuser_level_does_not_grant_management(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "admin_tool",
            "管理",
            {"type": "object"},
            permission="superuser",
            min_level="low",
        )
        async def admin():
            return "secret"

        assert reg.get_schemas("222", "456") == []
        assert await reg.execute("admin_tool", user_id="222", group_id="456") == (
            "Error: unknown skill admin_tool"
        )

    @pytest.mark.asyncio
    async def test_ordinary_group_member_only_gets_public_readonly(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register("public_write", "公开写", {})
        async def write():
            return "written"

        @reg.register("public_read", "公开只读", {}, read_only=True)
        async def read():
            return "read"

        @reg.register("medium_read", "中档只读", {}, min_level="medium", read_only=True)
        async def medium_read():
            return "medium"

        names = [s["function"]["name"] for s in reg.get_schemas("222", "456")]
        assert names == ["public_read"]
        assert await reg.execute("public_write", user_id="222", group_id="456") == (
            "Error: unknown skill public_write"
        )
        assert await reg.execute("public_read", user_id="222", group_id="456") == "read"
        assert await reg.execute("medium_read", user_id="222", group_id="456") == (
            "Error: unknown skill medium_read"
        )

    @pytest.mark.asyncio
    async def test_explicit_group_member_tool_stays_non_readonly(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "public_group_tool",
            "明确允许群员的工具",
            {},
            read_only=False,
            group_member_allowed=True,
        )
        async def allowed():
            return "allowed"

        @reg.register("public_write", "公开写", {})
        async def denied():
            return "denied"

        names = [s["function"]["name"] for s in reg.get_schemas("222", "456")]
        assert names == ["public_group_tool"]
        assert reg.skills["public_group_tool"].read_only is False
        assert await reg.execute(
            "public_group_tool", user_id="222", group_id="456"
        ) == ("allowed")
        assert await reg.execute("public_write", user_id="222", group_id="456") == (
            "Error: unknown skill public_write"
        )
        assert reg.get_schemas("222", "999") == []
        assert reg.get_schemas("222", None) == []

    @pytest.mark.asyncio
    async def test_bare_registry_allows_explicit_group_member_flag(self, monkeypatch):
        monkeypatch.setenv("SUPERUSERS", "111")
        monkeypatch.setenv("ALLOWED_GROUPS", "456")
        reg = SkillRegistry()

        @reg.register(
            "group_tool",
            "明确允许群员的工具",
            {},
            group_member_allowed=True,
        )
        async def handler():
            return "ok"

        assert reg.skills["group_tool"].group_member_allowed is True
        assert [s["function"]["name"] for s in reg.get_schemas("222", "456")] == [
            "group_tool"
        ]
        assert await reg.execute("group_tool", user_id="222", group_id="456") == "ok"
        assert reg.get_schemas("222", "999") == []
        assert reg.get_schemas("222", "__cron_multi_group__") == []

    @pytest.mark.asyncio
    async def test_bare_registry_allows_public_low_in_allowed_group(self, monkeypatch):
        monkeypatch.setenv("SUPERUSERS", "111")
        monkeypatch.setenv("ALLOWED_GROUPS", "456")
        reg = SkillRegistry()

        @reg.register("public_low", "公开低档", {}, read_only=True)
        async def handler():
            return "ok"

        assert [s["function"]["name"] for s in reg.get_schemas("222", "456")] == [
            "public_low"
        ]
        assert await reg.execute("public_low", user_id="222", group_id="456") == "ok"
        assert reg.get_schemas("222", "999") == []
        assert reg.get_schemas("222", None) == []

    @pytest.mark.asyncio
    async def test_low_readonly_passthrough_without_checker(self, monkeypatch):
        monkeypatch.setenv("SUPERUSERS", "111")
        monkeypatch.setenv("ALLOWED_GROUPS", "456")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        reg = SkillRegistry()  # 无 checker fallback 也必须透传元数据

        @reg.register(
            "declared_subset",
            "声明只读子集",
            {},
            permission="superuser",
            read_only=False,
            low_readonly=True,
        )
        async def handler():
            return "ok"

        assert reg.skills["declared_subset"].read_only is False
        assert reg.skills["declared_subset"].low_readonly is True
        for group_id in (None, "456"):
            names = [s["function"]["name"] for s in reg.get_schemas("111", group_id)]
            assert "declared_subset" in names
            assert (
                await reg.execute("declared_subset", user_id="111", group_id=group_id)
                == "ok"
            )
        assert [s["function"]["name"] for s in reg.get_schemas("222", "456")] == []
        assert reg.get_schemas("111", "999") == []

    @pytest.mark.asyncio
    async def test_low_private_denies_real_cron_job_add(self, monkeypatch, tmp_path):
        from agentcore.skills import cron_skills

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        reg = self._registry()
        jobs_path = tmp_path / "jobs.json"
        cron_skills.register_cron_skills(reg, jobs_path=jobs_path)

        def _boom(*args, **kwargs):
            raise AssertionError("low 档不允许进入 cron_job_add handler")

        monkeypatch.setattr(cron_skills, "save", _boom)
        names = [s["function"]["name"] for s in reg.get_schemas("111", None)]
        assert "cron_job_add" not in names
        out = await reg.execute(
            "cron_job_add",
            user_id="111",
            when="not-a-cron",
            task="x",
        )
        assert out == "Error: unknown skill cron_job_add"
        assert not jobs_path.exists()

    def test_manifest_min_level_round_trip_and_install_gate(self, monkeypatch):
        from agentcore.skills.manifest import SkillManifest

        manifest = SkillManifest.from_yaml(
            "name: m\ndescription: d\ntype: prompt\nprompt: p\nmin_level: high\n"
        )
        assert manifest.min_level == "high"
        assert SkillManifest.from_yaml(manifest.to_yaml()).min_level == "high"
        assert (
            SkillManifest.from_yaml(
                manifest.to_yaml().replace("min_level: high", "")
            ).min_level
            == "low"
        )
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
        reg = self._registry()
        reg.install(manifest)
        assert reg.skills["m"].min_level == "high"
        assert reg.get_schemas("111", None) == []

    def test_invalid_min_level_rejected(self):
        from agentcore.skills.manifest import SkillManifest

        with pytest.raises(ValueError, match="min_level"):
            SkillManifest(
                name="x", description="x", type="prompt", prompt="p", min_level="ultra"
            )
        with pytest.raises(ValueError, match="未知级别"):
            SkillRegistry().register("x", "x", {}, min_level="ultra")(lambda: "x")


class TestHandlerLevelOverride:
    @staticmethod
    def _registry():
        from agentcore.skills.permissions import PermissionChecker

        return SkillRegistry(
            permission_checker=PermissionChecker(
                superusers={"111"}, allowed_groups={"456"}
            )
        )

    @pytest.mark.asyncio
    async def test_group_superuser_high_handler_keeps_real_level(self, monkeypatch):
        from agentcore.skills.levels import current_level

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "level_probe",
            "级别探针",
            {"type": "object"},
            permission="superuser",
            min_level="high",
            read_only=True,
        )
        async def probe(user_id: str = "") -> str:
            return f"{current_level()}:{user_id}"

        assert await reg.execute("level_probe", user_id="111", group_id="456") == (
            "high:111"
        )
        # 私聊不覆盖：真实全局级别仍为 high。
        assert await reg.execute("level_probe", user_id="111") == "high:111"
        assert current_level() == "high"

    @pytest.mark.asyncio
    async def test_ordinary_group_member_handler_runs_at_low(self, monkeypatch):
        from agentcore.skills.levels import current_level

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()
        called = []

        @reg.register("read_probe", "只读探针", {}, read_only=True)
        async def probe():
            called.append(True)
            return current_level()

        assert await reg.execute("read_probe", user_id="222", group_id="456") == "low"
        assert called == [True]
        assert current_level() == "high"

    @pytest.mark.asyncio
    async def test_trusted_cron_group_uses_permission_identity_for_cap(
        self, monkeypatch
    ):
        import json

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "cron_level_probe",
            "cron 级别探针",
            {"type": "object"},
            permission="superuser",
            min_level="high",
            read_only=True,
        )
        async def probe(user_id: str = "") -> str:
            from agentcore.skills.levels import current_level

            return json.dumps({"level": current_level(), "user_id": user_id})

        out = await reg.execute(
            "cron_level_probe",
            user_id="cron:j1",
            group_id="456",
            perm_user_id="111",
        )
        assert json.loads(out) == {"level": "high", "user_id": "cron:j1"}

    @pytest.mark.asyncio
    async def test_exception_restores_global_level(self, monkeypatch):
        from agentcore.skills.levels import current_level

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "boom_probe",
            "异常探针",
            {},
            permission="superuser",
            read_only=True,
        )
        async def probe():
            raise RuntimeError("boom")

        assert "执行失败" in await reg.execute(
            "boom_probe", user_id="111", group_id="456"
        )
        assert current_level() == "high"

    @pytest.mark.asyncio
    async def test_real_run_command_group_high_uses_real_level(
        self, monkeypatch, tmp_path
    ):
        import agentcore.skills.workspace_skills as ws

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setenv("SUPERUSERS", "111")
        monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "ws"))
        reg = self._registry()
        ws.register_workspace_skills(reg)
        seen = []
        seen_levels = []
        real_at_least = ws.at_least

        def _spy_at_least(level):
            from agentcore.skills.levels import current_level

            seen_levels.append(current_level())
            return real_at_least(level)

        monkeypatch.setattr(ws, "at_least", _spy_at_least)

        class _Runner:
            def __init__(self, root):
                pass

            async def run(self, executable, args, *, uid, readonly_only):
                seen.append((executable, readonly_only))
                return "ok"

        monkeypatch.setattr(ws, "CommandRunner", _Runner)
        assert (
            await reg.execute(
                "run_command", user_id="111", group_id="456", executable="git"
            )
            == "ok"
        )
        assert seen == [("git", False)]  # high 档仍属执行能力
        assert seen_levels == ["high"]
        assert await reg.execute("run_command", user_id="111", executable="git") == "ok"
        assert seen[-1] == ("git", False)
        assert seen_levels[-1] == "high"

    @pytest.mark.asyncio
    async def test_low_group_capabilities_do_not_leak_medium_skill(self, monkeypatch):
        from agentcore.skills.self_awareness import register_self_skills

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        reg = self._registry()
        register_self_skills(reg)

        @reg.register(
            "medium_read",
            "中档只读",
            {},
            permission="public",
            min_level="medium",
            read_only=True,
        )
        async def medium_read():
            return "ok"

        out = await reg.execute("self_capabilities", user_id="111", group_id="456")
        assert "self_capabilities" in out
        assert "medium_read" not in out

    @pytest.mark.asyncio
    async def test_concurrent_group_and_private_do_not_leak_handler_override(
        self, monkeypatch
    ):
        import asyncio

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = self._registry()

        @reg.register(
            "concurrent_probe",
            "并发探针",
            {},
            permission="superuser",
            read_only=True,
        )
        async def probe():
            from agentcore.skills.levels import current_level

            await asyncio.sleep(0)
            return current_level()

        group_level, private_level = await asyncio.gather(
            reg.execute("concurrent_probe", user_id="111", group_id="456"),
            reg.execute("concurrent_probe", user_id="111"),
        )
        assert group_level == "high"
        assert private_level == "high"


class TestMultiTargetDelivery:
    @pytest.fixture(autouse=True)
    def _cron_superuser(self, monkeypatch):
        monkeypatch.setenv("SUPERUSERS", "cron:j1")

    @pytest.mark.asyncio
    async def test_singular_delivery_handler_rejected_for_multi_target(self):
        reg = SkillRegistry()
        called = []

        async def send_file(delivery_user_id="", delivery_group_id=""):
            called.append((delivery_user_id, delivery_group_id))
            return "sent"

        reg.register("send_file", "发文件", {"type": "object"}, permission="public")(
            send_file
        )
        out = await reg.execute(
            "send_file",
            user_id="cron:j1",
            delivery_targets=["private:10000", "group:20000"],
        )
        assert "does not support multi-target delivery" in out
        assert called == []

    @pytest.mark.asyncio
    async def test_targets_aware_handler_receives_full_list(self):
        reg = SkillRegistry()
        received = []

        async def fanout(delivery_targets=None):
            received.append(list(delivery_targets or []))
            return "sent"

        reg.register("fanout", "多目标投递", {"type": "object"}, permission="public")(
            fanout
        )
        targets = ["private:10000", "group:20000"]
        out = await reg.execute("fanout", user_id="cron:j1", delivery_targets=targets)
        assert out == "sent"
        assert received == [targets]

    @pytest.mark.asyncio
    async def test_handler_with_both_delivery_forms_uses_targets_for_multi(self):
        reg = SkillRegistry()
        received = []

        async def send_file(
            delivery_user_id="",
            delivery_group_id="",
            delivery_targets=None,
        ):
            received.append(
                (delivery_user_id, delivery_group_id, list(delivery_targets or []))
            )
            return "sent"

        reg.register("send_file", "发文件", {"type": "object"}, permission="public")(
            send_file
        )
        targets = ["private:10000", "group:20000"]
        out = await reg.execute(
            "send_file",
            user_id="cron:j1",
            delivery_user_id="999",
            delivery_group_id="888",
            delivery_targets=targets,
        )
        assert out == "sent"
        assert received == [("", "", targets)]

    @pytest.mark.asyncio
    async def test_single_target_keeps_singular_delivery_contract(self):
        reg = SkillRegistry()
        received = []

        async def send_file(delivery_user_id="", delivery_group_id=""):
            received.append((delivery_user_id, delivery_group_id))
            return "sent"

        reg.register("send_file", "发文件", {"type": "object"}, permission="public")(
            send_file
        )
        out = await reg.execute(
            "send_file",
            user_id="cron:j1",
            delivery_user_id="10000",
            delivery_group_id="",
        )
        assert out == "sent"
        assert received == [("10000", "")]
