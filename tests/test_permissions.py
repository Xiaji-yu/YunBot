import pytest

from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry


@pytest.mark.asyncio
async def test_public_read_only_skills_visible_to_ordinary_group_member(monkeypatch):
    """M15：真实 checker 下普通白名单群 low 成员能看能调公开只读能力。"""
    from agentcore.skills.doc_skills import register_doc_skills
    from agentcore.skills.llm_info import register_llm_info_skills

    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
    monkeypatch.setenv("SUPERUSERS", "111")
    monkeypatch.setenv("ALLOWED_GROUPS", "123")
    reg = SkillRegistry(PermissionChecker(superusers={"111"}, allowed_groups={"123"}))

    class _LLM:
        def model_status(self):
            return {"active": "test-model"}

    register_llm_info_skills(reg, _LLM())
    register_doc_skills(reg)
    for name in ("current_model", "doc_list", "doc_read"):
        assert reg.skills[name].read_only is True
    names = {s["function"]["name"] for s in reg.get_schemas("222", "123")}
    assert {"current_model", "doc_list", "doc_read"} <= names
    assert "test-model" in await reg.execute(
        "current_model", user_id="222", group_id="123"
    )
    assert "没有上传" in await reg.execute("doc_list", user_id="222", group_id="123")
    # 普通用户私聊仍不可见、不可调。
    assert "current_model" not in {
        s["function"]["name"] for s in reg.get_schemas("222")
    }
    assert "unknown skill" in await reg.execute("current_model", user_id="222")


@pytest.mark.asyncio
async def test_guest_public_prompt_is_read_only_and_group_visible(monkeypatch):
    """M15：guest public prompt 只调 LLM、无写入能力，应给普通群 low 成员可见。"""
    from agentcore.skills.manifest import SkillManifest

    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
    reg = SkillRegistry(PermissionChecker(superusers={"111"}, allowed_groups={"123"}))
    reg.install(
        SkillManifest(
            name="guest_prompt",
            description="x",
            prompt="y",
            permission="public",
            guest=True,
        )
    )
    assert reg.skills["guest_prompt"].read_only is True
    assert "guest_prompt" in {
        s["function"]["name"] for s in reg.get_schemas("222", "123")
    }

    class _LLM:
        async def chat(self, messages, tools=None):
            assert tools is None
            return {"choices": [{"message": {"content": "prompt-ok"}}]}

    import importlib

    registry_module = importlib.import_module("agentcore.skills.registry")
    monkeypatch.setattr(registry_module, "get_shared_llm_client", lambda: _LLM())
    out = await reg.execute("guest_prompt", user_id="222", group_id="123")
    assert out == "prompt-ok"
    # 非 guest 的安装型技能不能借只读声明穿透 sessions 轴。
    reg.install(SkillManifest(name="private_prompt", description="x", prompt="y"))
    assert "private_prompt" not in {
        s["function"]["name"] for s in reg.get_schemas("222", "123")
    }
    assert "private_prompt" not in {
        s["function"]["name"] for s in reg.get_schemas("222")
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["none", "raise"])
async def test_write_skill_unknown_result_is_not_replayed(failure_mode):
    """M2：None/异常都是副作用结果不确定，必须进入引擎的 uncertain 熔断。"""
    reg = SkillRegistry(PermissionChecker(superusers={"111"}))
    calls = []

    async def handler():
        calls.append(1)
        if failure_mode == "raise":
            raise RuntimeError("synthetic failure")
        return None

    reg.register(
        "synthetic_write",
        "合成写工具",
        {"type": "object", "properties": {}},
        permission="superuser",
    )(handler)

    result = await reg.execute("synthetic_write", user_id="111")

    assert result.startswith("uncertain:")
    assert len(calls) == 1


def test_config_yaml_has_no_permissions_section():
    """P0 回归锁：config.yaml 不再提供 skills.permissions 段。

    旧段的 ``superusers: ["*"]`` 会把 PermissionChecker 变成对所有人放行，
    registry 层的 superuser 门（ops/log_tail/db_query…）形同虚设。skill 的
    superuser 门唯一来源是 .env 的 SUPERUSERS（经 NoneBot config 注入）。
    """
    from pathlib import Path

    import yaml

    cfg_path = Path(__file__).resolve().parents[1] / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    assert "permissions" not in (cfg.get("skills") or {})


class TestPermissionChecker:
    def test_superuser_allowed(self):
        checker = PermissionChecker(superusers={"111", "222"})
        assert checker.is_allowed("search_web", "111", None) is True

    def test_registry_perm_user_id_separates_permission_from_data_identity(self):
        """AC-cron-trusted：perm_user_id 只影响权限判定（可见/放行），handler
        收到的数据身份仍是 user_id——cron trusted 轮次（伪用户 + 超管权限）
        的关键契约。"""
        import json

        from agentcore.skills.registry import SkillRegistry

        reg = SkillRegistry(permission_checker=PermissionChecker(superusers={"111"}))

        @reg.register(
            "probe_super",
            "探针",
            {"type": "object", "properties": {}},
            permission="superuser",
        )
        async def _probe(user_id: str = "") -> str:
            return json.dumps({"seen_user_id": user_id})

        # schema 可见性：数据身份是伪用户、权限身份是超管 → 可见
        names = [
            s.get("function", {}).get("name")
            for s in reg.get_schemas("cron:j1", perm_user_id="111")
        ]
        assert "probe_super" in names
        # 无 perm → 伪用户不可见（现状行为不回归）
        assert "probe_super" not in [
            s.get("function", {}).get("name") for s in reg.get_schemas("cron:j1")
        ]
        # execute 放行 + handler 收到的仍是数据身份
        import asyncio

        out = asyncio.run(
            reg.execute("probe_super", user_id="cron:j1", perm_user_id="111")
        )
        assert json.loads(out)["seen_user_id"] == "cron:j1"
        # 无 perm → 拒绝（unknown 文案）
        assert "unknown skill" in asyncio.run(
            reg.execute("probe_super", user_id="cron:j1")
        )

    @pytest.mark.asyncio
    async def test_cron_group_permission_identity_still_separate(self, monkeypatch):
        import json

        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        reg = SkillRegistry(
            permission_checker=PermissionChecker(
                superusers={"111"}, allowed_groups={"123"}
            )
        )

        @reg.register(
            "probe_group",
            "群探针",
            {"type": "object"},
            permission="private",
            min_level="high",
            read_only=True,
        )
        async def _probe(user_id: str = "") -> str:
            return json.dumps({"seen_user_id": user_id})

        names = [
            s["function"]["name"]
            for s in reg.get_schemas("cron:j2", "123", perm_user_id="111")
        ]
        assert "probe_group" in names
        out = await reg.execute(
            "probe_group", user_id="cron:j2", group_id="123", perm_user_id="111"
        )
        assert json.loads(out)["seen_user_id"] == "cron:j2"
        assert "unknown skill" in await reg.execute(
            "probe_group", user_id="cron:j2", group_id="123"
        )

    def test_perm_user_id_reaches_handler_is_superuser(self, monkeypatch):
        """AC-cron-trusted 补齐：handler 内 ``is_superuser()`` 也要认可权限身份。

        2026-11-05 生产「每日备忘录推送」实测：registry 放行了 ``fs_read``，
        但 handler 内 ``is_superuser('cron:...')`` 仍是 False → 技能「看得见、
        调不动」，最终投递的是一句「无权限」。这里锁死权限身份贯穿 handler。
        """
        import asyncio
        import json

        from agentcore.skills.registry import SkillRegistry
        from agentcore.workspace.utils import is_superuser

        monkeypatch.setenv("SUPERUSERS", "111")
        reg = SkillRegistry(permission_checker=PermissionChecker(superusers={"111"}))

        @reg.register(
            "probe_super_seen",
            "探针",
            {"type": "object", "properties": {}},
            permission="superuser",
        )
        async def _probe(user_id: str = "") -> str:
            return json.dumps({"is_su": is_superuser(user_id), "seen": user_id})

        out = asyncio.run(
            reg.execute("probe_super_seen", user_id="cron:j1", perm_user_id="111")
        )
        assert json.loads(out) == {"is_su": True, "seen": "cron:j1"}
        # 调用结束即恢复：权限身份不得泄漏到 handler 之外
        assert is_superuser("cron:j1") is False
        # 无 perm_user_id 时保持原行为（伪用户不可见/不可调）
        assert "unknown skill" in asyncio.run(
            reg.execute("probe_super_seen", user_id="cron:j1")
        )

    def test_non_superuser_private_execution_is_closed(self):
        checker = PermissionChecker(superusers={"111"})
        # 执行器严格面向 superuser：public 也不对普通用户私聊开放
        assert checker.is_allowed("search_web", "222", None) is False

    def test_non_superuser_denied_for_private(self):
        checker = PermissionChecker(superusers={"111"}, default_permission="private")
        assert checker.is_allowed("secret_skill", "222", None) is False

    def test_wildcard_superuser_is_not_honored(self, caplog):
        """M5（REVIEW-de09478..workdir）：env 层 SUPERUSERS=* 不再放行所有人。

        旧语义让 registry 层全部 superuser 技能对任意人披露，而 handler 层
        is_superuser 对所有人 fail-closed——净效果=最大披露面 + 功能全瞎。
        现在 "*" 在构造期剔除并告警，按空集处理（P0 决意，勿恢复）。
        """
        import logging

        with caplog.at_level(logging.WARNING, logger="agentcore.skills.permissions"):
            checker = PermissionChecker(superusers={"*"}, allowed_groups={"123"})
        assert checker.superusers == set(), '"*" 必须被剔除'
        # superuser 级技能不得因 '*' 对任意人放行（旧语义这里返回 True）
        assert checker.is_allowed("log_tail", "anyone", None, "superuser") is False
        assert checker.is_allowed("secret_skill", "222", None, "superuser") is False
        assert (
            checker.is_allowed(
                "run_command", "anyone", None, "superuser", low_readonly=True
            )
            is False
        )
        # 普通用户即使命中群白名单，也只进入 agent 的 public low 只读面。
        assert (
            checker.is_allowed("calc", "222", "123", "public", read_only=True) is True
        )
        assert checker.is_allowed("calc", "222", None, "public") is False
        assert caplog.records, "剔除通配必须告警，让错误配置及时暴露"

    def test_real_superuser_still_allowed_alongside_wildcard(self):
        """守卫：剔除 "*" 不得误伤同集合里的真实超管条目。"""
        checker = PermissionChecker(superusers={"*", "111"})
        assert checker.superusers == {"111"}
        assert checker.is_allowed("log_tail", "111", None, "superuser") is True
        assert checker.is_allowed("log_tail", "222", None, "superuser") is False

    def test_group_grant_cannot_expand_ordinary_user(self):
        checker = PermissionChecker(
            superusers=set(),
            group_skills={"123": {"search_web", "calc"}},
            default_permission="public",
            allowed_groups={"123"},
        )
        # public low 只读本就准入，不需要 grant；grant 不能加开写技能。
        assert checker.is_allowed("search_web", "222", "123", read_only=True) is True
        assert checker.is_allowed("calc", "222", "123") is False

    def test_group_skill_denied_for_private(self):
        checker = PermissionChecker(
            superusers=set(),
            group_skills={"123": {"search_web"}},
            default_permission="private",
        )
        assert checker.is_allowed("calc", "222", "123") is False

    def test_user_grant_cannot_expand_ordinary_user(self):
        checker = PermissionChecker(
            superusers=set(),
            user_skills={"222": {"calc"}},
            default_permission="private",
            allowed_groups={"123"},
        )
        assert checker.is_allowed("calc", "222", "123", read_only=True) is True
        assert checker.is_allowed("calc", "222", "123") is False
        assert checker.is_allowed("calc", "222", None) is False
        assert checker.is_allowed("calc", "222", "456") is False

    def test_user_skill_denied_for_private(self):
        checker = PermissionChecker(
            superusers=set(),
            user_skills={"222": {"calc"}},
            default_permission="private",
        )
        assert checker.is_allowed("search_web", "333", None) is False

    def test_default_permission_public(self):
        checker = PermissionChecker(
            superusers=set(), default_permission="public", allowed_groups={"123"}
        )
        assert checker.is_allowed("search_web", "222", "123", read_only=True) is True
        assert checker.is_allowed("search_web", "222", None) is False

    def test_default_permission_private(self):
        checker = PermissionChecker(
            superusers=set(), default_permission="private", allowed_groups={"123"}
        )
        assert checker.is_allowed("search_web", "222", "123") is False

    def test_namespace_wildcard(self):
        checker = PermissionChecker(
            superusers=set(),
            user_skills={"222": {"web.*"}},
            default_permission="private",
            allowed_groups={"123"},
        )
        assert (
            checker.is_allowed("web.search_web", "222", "123", read_only=True) is True
        )
        assert checker.is_allowed("web.fetch_url", "222", "123", read_only=True) is True
        assert checker.is_allowed("calc", "222", "123") is False

    def test_empty_superusers_denies_private(self):
        checker = PermissionChecker(superusers=set(), default_permission="private")
        assert checker.is_allowed("secret_skill", "222", None) is False

    @pytest.mark.parametrize("pattern", ["*", "secret_skill", "ns.*"])
    @pytest.mark.parametrize("permission", ["private", "superuser"])
    def test_grants_cannot_open_non_public_skills(self, pattern, permission):
        checker = PermissionChecker(
            superusers={"111"},
            group_skills={"123": {pattern}},
            user_skills={"222": {pattern}},
            allowed_groups={"123"},
        )
        assert (
            checker.is_allowed(
                "secret_skill", "222", "123", skill_permission=permission
            )
            is False
        )
        assert (
            checker.is_allowed(
                "ns.secret_skill", "222", "123", skill_permission=permission
            )
            is False
        )
        assert checker.is_allowed("public_skill", "222", "123", read_only=True) is True
        assert checker.is_allowed("public_skill", "222", "123") is False

    def test_grants_cannot_bypass_level_or_sessions(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        checker = PermissionChecker(
            superusers={"111"},
            group_skills={"123": {"*"}},
            user_skills={"222": {"*"}},
            allowed_groups={"123"},
        )
        # superuser low 档群内写技能：grant 不能绕过至少 medium 的要求。
        assert checker.is_allowed("write", "111", "123") is False
        # 普通用户不能因 public grant 获得级别/私聊 sessions 能力。
        assert (
            checker.is_allowed("medium_public", "222", "123", min_level="medium")
            is False
        )
        assert (
            checker.is_allowed("private_public", "222", "123", sessions="private")
            is False
        )
        assert (
            checker.is_allowed(
                "private_public", "222", "123", sessions="private", read_only=True
            )
            is False
        )

    def test_grants_cannot_bypass_group_whitelist(self):
        checker = PermissionChecker(
            superusers=set(),
            group_skills={"456": {"*"}},
            user_skills={"222": {"*"}},
            allowed_groups={"123"},
        )
        assert checker.is_allowed("calc", "222", "456") is False

    def test_superuser_group_requires_whitelist(self):
        checker = PermissionChecker(superusers={"111"}, allowed_groups={"123"})
        assert checker.is_allowed("calc", "111", "123") is True
        assert checker.is_allowed("calc", "111", "123", read_only=True) is True
        assert checker.is_allowed("calc", "111", "456") is False
        assert checker.is_allowed("log_tail", "111", None, "superuser") is True

    def test_low_readonly_metadata_reaches_policy(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        checker = PermissionChecker(superusers={"111"}, allowed_groups={"123"})
        assert (
            checker.is_allowed(
                "run_command", "111", None, "superuser", low_readonly=True
            )
            is True
        )
        assert (
            checker.is_allowed(
                "run_command", "111", "123", "superuser", low_readonly=True
            )
            is True
        )
        assert (
            checker.is_allowed(
                "run_command", "111", "456", "superuser", low_readonly=True
            )
            is False
        )
        assert (
            checker.is_allowed(
                "run_command", "222", "123", "superuser", low_readonly=True
            )
            is False
        )
        # 默认 fail-closed：没有显式声明时仍要求 medium。
        assert checker.is_allowed("run_command", "111", None, "superuser") is False


class TestSuperuserEnvLayer:
    """L11（REVIEW-de09478..workdir）：env 侧（非 config.yaml）的 superuser
    集合解析与通配处置，与 PermissionChecker/acl 同口径。此前只有
    config.yaml 单侧锁；根因（yaml 段）已断，这里补 env 路径的锁。
    """

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("*", set()),
            ("* ", set()),
            ("111,222", {"111", "222"}),
            ('["333"]', {"333"}),
            ("", set()),
        ],
    )
    def test_env_layer_wildcard_discarded(self, monkeypatch, raw, expected):
        """L2（REVIEW-1e0f5ae..a0a6bb4）：锁**实现内部**的通配剔除（acl 门层）。

        旧写法测试自己 `users.discard("*")` 后断言——实现丢了剔除也测不出。
        env 通配剔除的防线在 `acl._get_superusers`（fallback 路径，含 WARNING）
        与 checker 构造期；这里直接调 acl 门层验证。get_driver 显式炸掉：
        全量套件里 nonebot 已被其它文件 init，不炸会走 driver 路径读 config
        （顺序依赖，单文件绿全量红）。
        """
        import nonebot

        from plugins.qq_agent_adapter import acl

        def _boom():
            raise RuntimeError("test forces env fallback")

        monkeypatch.setattr(nonebot, "get_driver", _boom)
        if raw:
            monkeypatch.setenv("SUPERUSERS", raw)
        else:
            monkeypatch.delenv("SUPERUSERS", raising=False)
        assert acl._get_superusers() == expected
