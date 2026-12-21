"""自我认知 skill：能力清单、部署环境与受限项目目录。

AC：
- 普通用户只看得到当前可见技能与脱敏结构，不能枚举管理员技能；
- self_environment / repo_tree / repo_read 仅管理员可用，handler 二次校验；
- 项目浏览以项目根为界，拒绝绝对路径、..、外部 symlink；
- .env/config.yaml/运行数据目录默认拒绝，显式放行也不能绕过密钥文件门禁；
- 新技能注册后能力清单实时反映，不依赖硬编码清单。
"""

from __future__ import annotations

import pytest

from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from agentcore.skills.self_awareness import register_self_skills


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    (root / "agentcore").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "data" / "workspace").mkdir(parents=True)
    (root / "data" / "state").mkdir()
    (root / "docs" / "guide.md").write_text("# 指南\n内容", encoding="utf-8")
    (root / "README.md").write_text("# 项目\n公开说明", encoding="utf-8")
    (root / ".env").write_text("LLM_API_KEY=must-not-leak", encoding="utf-8")
    (root / "config.yaml").write_text("secret: must-not-leak", encoding="utf-8")
    monkeypatch.setenv("AGENT_PROJECT_DIR", str(root))
    monkeypatch.setenv("SUPERUSERS", "10000")
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    monkeypatch.setenv("WORKSPACE_DIR", str(root / "data" / "workspace"))
    monkeypatch.setenv("AGENT_SKILLS_DIR", str(root / "data" / "skills"))
    monkeypatch.delenv("AGENT_REPO_READ_ALLOW", raising=False)
    return root


@pytest.fixture
def registry(project):
    reg = SkillRegistry(
        permission_checker=PermissionChecker(
            superusers={"10000"}, allowed_groups={"888", "999"}
        )
    )
    register_self_skills(reg)
    return reg


class TestSelfCapabilities:
    def test_public_schema_and_hidden_admin_tools(self, registry):
        admin = {s["function"]["name"] for s in registry.get_schemas("10000", None)}
        assert {"self_environment", "repo_tree", "repo_read"} <= admin
        # strict superuser-only：未授权成员连 public 能力也看不到（fail-closed）。
        assert registry.get_schemas("20002", None) == []
        # 合法 superuser 看到公共面，但仍看不到管理员工具。
        public = {s["function"]["name"] for s in registry.get_schemas("10000", None)}
        assert "self_capabilities" in public
        # superuser 的 schema 同时包含管理员工具；隐藏边界由上面的成员负向断言保证。
        assert {"self_environment", "repo_tree", "repo_read"} <= public

    @pytest.mark.asyncio
    async def test_lists_only_currently_visible_skills(self, registry):
        @registry.register("public_extra", "额外公共能力", {"type": "object"})
        async def extra():
            return "ok"

        @registry.register(
            "admin_extra", "额外管理能力", {"type": "object"}, permission="superuser"
        )
        async def extra_admin():
            return "ok"

        out = await registry.execute("self_capabilities", user_id="10000")
        assert "public_extra" in out
        assert "admin_extra" in out
        assert "self_environment" in out
        assert "repo_read" in out
        assert "agentcore" in out  # 脱敏结构，不含绝对路径
        # 普通成员私聊仍完全看不到技能面。
        out = await registry.execute("self_capabilities", user_id="20002")
        assert "unknown skill" in out
        assert "public_extra" not in out
        assert "admin_extra" not in out
        assert "agentcore" not in out

    @pytest.mark.asyncio
    async def test_group_visibility_is_respected(self, registry, monkeypatch):
        # 普通成员在白名单群只看到 public low 只读能力，管理员工具仍隐藏。
        out = await registry.execute(
            "self_capabilities", user_id="20002", group_id="999"
        )
        assert "self_capabilities" in out
        assert "repo_read" not in out
        assert "admin_extra" not in out
        # 合法 superuser 在白名单群可查询当前可见能力。
        out = await registry.execute(
            "self_capabilities", user_id="10000", group_id="999"
        )
        assert "repo_read" in out
        # 非白名单群仍不得进入 agent。
        out = await registry.execute(
            "self_capabilities", user_id="20002", group_id="777"
        )
        assert "unknown skill" in out


class TestSelfEnvironment:
    @pytest.mark.asyncio
    async def test_admin_gets_safe_runtime_facts(self, registry, project):
        out = await registry.execute("self_environment", user_id="10000")
        assert "项目根目录" in out
        assert str(project) in out
        assert "工作区根目录" in out
        assert "技能目录" in out
        assert "容器" in out or "宿主机" in out

    @pytest.mark.asyncio
    async def test_non_admin_denied_at_registry_and_handler(self, registry):
        out = await registry.execute("self_environment", user_id="20002")
        assert "unknown skill" in out

        class _AllowAll:
            def is_allowed(self, *a, **k):
                return True

        registry.permission_checker = _AllowAll()
        out = await registry.execute("self_environment", user_id="20002")
        assert "无权限" in out


class TestProjectRoot:
    def test_filesystem_root_is_not_accepted(self, monkeypatch):
        import agentcore.skills.self_awareness as sa

        monkeypatch.setenv("AGENT_PROJECT_DIR", "/")
        assert sa.project_root() is None

    def test_repo_tools_omitted_without_project_root(self, monkeypatch):
        import agentcore.skills.self_awareness as sa

        monkeypatch.delenv("AGENT_PROJECT_DIR", raising=False)
        monkeypatch.setattr(sa, "_default_project_root", lambda: None)
        reg = SkillRegistry()
        sa.register_self_skills(reg)
        assert "self_capabilities" in reg.skills
        assert "self_environment" in reg.skills
        assert "repo_tree" not in reg.skills
        assert "repo_read" not in reg.skills


class TestRepoTree:
    @pytest.mark.asyncio
    async def test_root_tree_hides_denied_entries(self, registry, project):
        out = await registry.execute("repo_tree", user_id="10000", path=".", depth="2")
        assert "README.md" in out
        assert "agentcore" in out
        assert ".env" not in out
        assert "config.yaml" not in out
        assert "state" not in out
        assert str(project) not in out

    @pytest.mark.asyncio
    async def test_unknown_runtime_data_dir_denied_by_default(self, registry, project):
        (project / "data" / "private").mkdir()
        (project / "data" / "private" / "note.md").write_text(
            "private", encoding="utf-8"
        )
        out = await registry.execute("repo_tree", user_id="10000", path="data/private")
        assert "拒绝" in out
        out = await registry.execute(
            "repo_read", user_id="10000", path="data/private/note.md"
        )
        assert "拒绝" in out

    @pytest.mark.asyncio
    async def test_explicit_deny_wins_over_allow(self, registry, project, monkeypatch):
        (project / "vendor").mkdir()
        (project / "vendor" / "note.md").write_text("vendor", encoding="utf-8")
        monkeypatch.setenv("AGENT_REPO_READ_ALLOW", "vendor")
        monkeypatch.setenv("AGENT_REPO_READ_DENY", "vendor")
        reg = SkillRegistry(permission_checker=PermissionChecker(superusers={"10000"}))
        register_self_skills(reg)
        out = await reg.execute("repo_tree", user_id="10000", path="vendor")
        assert "拒绝" in out
        out = await reg.execute("repo_read", user_id="10000", path="vendor/note.md")
        assert "拒绝" in out

    @pytest.mark.asyncio
    async def test_traversal_and_absolute_path_denied(self, registry):
        for bad in ("../outside", "/etc", "data/../../outside"):
            out = await registry.execute("repo_tree", user_id="10000", path=bad)
            assert "拒绝" in out

    @pytest.mark.asyncio
    async def test_external_symlink_denied(self, registry, project, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("outside", encoding="utf-8")
        (project / "link").symlink_to(outside, target_is_directory=True)
        out = await registry.execute("repo_tree", user_id="10000", path="link")
        assert "拒绝" in out

    @pytest.mark.asyncio
    async def test_explicit_allow_opens_private_dir_but_not_secrets(
        self, registry, project, monkeypatch
    ):
        (project / "vendor").mkdir()
        (project / "vendor" / "note.md").write_text("vendor", encoding="utf-8")
        monkeypatch.setenv("AGENT_REPO_READ_ALLOW", "vendor")
        reg = SkillRegistry(permission_checker=PermissionChecker(superusers={"10000"}))
        register_self_skills(reg)

        out = await reg.execute("repo_tree", user_id="10000", path="vendor")
        assert "note.md" in out
        out = await reg.execute("repo_read", user_id="10000", path=".env")
        assert "拒绝" in out
        out = await reg.execute("repo_read", user_id="10000", path="config.yaml")
        assert "拒绝" in out


class TestRepoRead:
    @pytest.mark.asyncio
    async def test_secret_directories_denied_even_with_allow(
        self, registry, project, monkeypatch
    ):
        canary = "CANARY-MUST-NOT-LEAK"
        for rel in (
            ".aws/credentials.json",
            ".config/service/token.txt",
            "secrets/api-token.txt",
            "private/notes.md",
            "backups/database.txt",
        ):
            path = project / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(canary, encoding="utf-8")
            for allow in (None, ".aws,.config,secrets,private,backups"):
                if allow is not None:
                    monkeypatch.setenv("AGENT_REPO_READ_ALLOW", allow)
                    reg = SkillRegistry(
                        permission_checker=PermissionChecker(superusers={"10000"})
                    )
                    register_self_skills(reg)
                else:
                    reg = registry
                out = await reg.execute("repo_read", user_id="10000", path=rel)
                assert "拒绝" in out, (rel, allow, out)
                assert canary not in out, (rel, allow, out)

    @pytest.mark.asyncio
    async def test_unknown_top_level_dir_denied_until_explicit_allow(
        self, registry, project, monkeypatch
    ):
        (project / "vendor").mkdir()
        (project / "vendor" / "note.md").write_text("vendor", encoding="utf-8")
        out = await registry.execute(
            "repo_read", user_id="10000", path="vendor/note.md"
        )
        assert "拒绝" in out
        monkeypatch.setenv("AGENT_REPO_READ_ALLOW", "vendor")
        reg = SkillRegistry(permission_checker=PermissionChecker(superusers={"10000"}))
        register_self_skills(reg)
        out = await reg.execute("repo_read", user_id="10000", path="vendor/note.md")
        assert "vendor" in out

    @pytest.mark.asyncio
    async def test_reads_text_relative_to_root(self, registry):
        out = await registry.execute("repo_read", user_id="10000", path="docs/guide.md")
        assert "# 指南" in out
        assert "内容" in out

    @pytest.mark.asyncio
    async def test_denies_secret_and_runtime_data(self, registry):
        for path in (".env", ".env.local", "config.yaml", "data/state/secret.json"):
            out = await registry.execute("repo_read", user_id="10000", path=path)
            assert "拒绝" in out, path

    @pytest.mark.asyncio
    async def test_denies_binary_and_outside_symlink(self, registry, project, tmp_path):
        (project / "image.png").write_bytes(b"\x89PNG\x00binary")
        out = await registry.execute("repo_read", user_id="10000", path="image.png")
        assert "拒绝" in out

        outside = tmp_path / "outside.md"
        outside.write_text("outside", encoding="utf-8")
        (project / "escape.md").symlink_to(outside)
        out = await registry.execute("repo_read", user_id="10000", path="escape.md")
        assert "拒绝" in out


class TestFenceBoundary:
    def test_local_metadata_and_repo_outputs_are_fenced(self):
        from agentcore.loop.engine import _result_needs_fence

        for name in ("self_environment", "repo_tree", "repo_read"):
            assert _result_needs_fence(name), name


class TestPromptRules:
    def test_prompt_requires_self_skills_for_self_questions(self):
        from agentcore.loop.engine import AgentEngine
        from agentcore.memory.store import InMemoryMemoryStore
        from tests.engine_support import FakeLLM

        engine = AgentEngine(FakeLLM([]), SkillRegistry(), InMemoryMemoryStore())
        prompt = engine._build_system_prompt({"user_id": "1"})
        assert "self_capabilities" in prompt
        assert "self_environment" in prompt
        assert "repo_tree" in prompt
        assert "人格决定" in prompt
