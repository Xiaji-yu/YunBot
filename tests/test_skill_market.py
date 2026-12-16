"""第三方 SKILL.md 一键安装与 public/private/group 范围管理契约。"""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from nonebot.exception import FinishedException

from agentcore.skills.installer import SkillInstaller
from agentcore.skills.market import (
    MAX_SKILL_BYTES,
    download_skill,
    parse_skill_cmd,
    parse_skill_markdown,
)
from agentcore.skills.registry import SkillRegistry


def _admin_domain(name):
    import importlib

    return importlib.import_module(f"plugins.qq_agent_adapter.admin_{name}")


MARKDOWN = """---
name: Code-Reviewer
description: 代码审查助手
---
# 用法
只审查 diff，不修改文件。
"""


class TestParseSkillMarkdown:
    def test_normalizes_name_and_ignores_declared_permission(self):
        manifest = parse_skill_markdown(
            MARKDOWN.replace(
                "description: 代码审查助手",
                "description: 代码审查助手\npermission: public\nguest: true",
            )
        )
        assert manifest.name == "code_reviewer"
        assert manifest.description == "代码审查助手"
        assert manifest.prompt.startswith("# 用法")
        assert manifest.type == "prompt"
        assert manifest.permission == "private"
        assert manifest.guest is False

    def test_requires_frontmatter(self):
        with pytest.raises(ValueError, match="frontmatter"):
            parse_skill_markdown("没有头部")

    def test_rejects_missing_or_invalid_name(self):
        with pytest.raises(ValueError):
            parse_skill_markdown("---\ndescription: 无名称\n---\n正文")
        with pytest.raises(ValueError):
            parse_skill_markdown("---\nname: 中文名称\n---\n正文")

    def test_rejects_tool_type(self):
        with pytest.raises(ValueError):
            parse_skill_markdown(
                "---\nname: x\n type: tool\n---\n正文".replace("\n type", "\ntype")
            )

    def test_rejects_yaml_aliases(self):
        with pytest.raises(ValueError):
            parse_skill_markdown(
                "---\nname: x\ndescription: &d 文本\nextra: *d\n---\n正文"
            )

    def test_rejects_oversized_body(self):
        with pytest.raises(ValueError, match="20,000"):
            parse_skill_markdown("---\nname: x\ndescription: y\n---\n" + "a" * 20001)


class TestParseSkillCommand:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (
                "/skill https://example.com/SKILL.md",
                ("install", "https://example.com/SKILL.md", "private", False),
            ),
            (
                "/skill https://example.com/SKILL.md --public",
                ("install", "https://example.com/SKILL.md", "public", False),
            ),
            (
                "/skill https://example.com/SKILL.md --public --group",
                ("install", "https://example.com/SKILL.md", "public", True),
            ),
            ("/skill rm reviewer", ("rm", "reviewer", "private", False)),
            ("/skill reviewer --private", ("update", "reviewer", "private", None)),
            (
                "/skill reviewer --public --group",
                ("update", "reviewer", "public", True),
            ),
            ("/skill reviewer", ("update", "reviewer", None, None)),
            ("@bot /skill reviewer --public", ("update", "reviewer", "public", None)),
        ],
    )
    def test_parses_commands(self, raw, expected):
        assert parse_skill_cmd(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "/skill",
            "/skill reviewer --public --private",
            "/skill reviewer --unknown",
            "/skill rm",
            "/skill rm reviewer --public",
            "/skill ftp://example.com/SKILL.md",
        ],
    )
    def test_rejects_invalid_commands(self, raw):
        with pytest.raises(ValueError):
            parse_skill_cmd(raw)


class TestInstallerAtomic:
    def test_install_is_0600_and_round_trips(self, tmp_path):
        installer = SkillInstaller(tmp_path / "skills")
        manifest = parse_skill_markdown(MARKDOWN)
        installer.install(manifest)
        target = tmp_path / "skills" / "code_reviewer.yaml"
        assert target.stat().st_mode & 0o777 == 0o600
        cached = installer.get("code_reviewer")
        assert cached is not None
        assert cached.prompt == manifest.prompt

    def test_failed_replace_keeps_old_file(self, tmp_path, monkeypatch):
        installer = SkillInstaller(tmp_path / "skills")
        old = replace(parse_skill_markdown(MARKDOWN), prompt="old")
        installer.install(old)

        def boom(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", boom)
        with pytest.raises(OSError):
            installer.install(replace(old, prompt="new"))
        cached = installer.get("code_reviewer")
        assert cached is not None
        assert cached.prompt == "old"
        assert not list(tmp_path.glob("**/*.tmp"))


class TestDownloadSkill:
    @pytest.mark.asyncio
    async def test_download_parses_and_cleans_temp(self, tmp_path, monkeypatch):
        calls = []

        async def fake_download(url, dest, filename, max_bytes, client=None):
            calls.append((url, max_bytes))
            dest.mkdir(parents=True, exist_ok=True)
            (dest / filename).write_text(MARKDOWN, encoding="utf-8")
            return dest / filename, len(MARKDOWN.encode())

        monkeypatch.setattr("agentcore.skills.market.download_document", fake_download)
        manifest = await download_skill(
            "https://example.com/SKILL.md", tmp_path / "skills"
        )
        assert manifest.name == "code_reviewer"
        assert calls[0][0] == "https://example.com/SKILL.md"
        assert calls[0][1] == MAX_SKILL_BYTES
        assert not list(tmp_path.glob(".skill-download-*"))

    @pytest.mark.asyncio
    async def test_failed_parse_leaves_no_installed_file(self, tmp_path, monkeypatch):
        async def fake_download(url, dest, filename, max_bytes, client=None):
            dest.mkdir(parents=True, exist_ok=True)
            (dest / filename).write_text("bad", encoding="utf-8")
            return dest / filename, 3

        monkeypatch.setattr("agentcore.skills.market.download_document", fake_download)
        with pytest.raises(ValueError):
            await download_skill("https://example.com/SKILL.md", tmp_path / "skills")
        assert not list((tmp_path / "skills").glob("*.yaml"))
        assert not list(tmp_path.glob(".skill-download-*"))


@pytest.fixture(scope="module")
def nb_driver():
    import nonebot

    nonebot.init(_env_file=None, superusers={"10000"})
    return nonebot.get_driver()


@pytest.mark.usefixtures("nb_driver")
class TestSkillCommand:
    @staticmethod
    def _admin():
        import importlib

        return importlib.import_module("plugins.qq_agent_adapter.admin")

    @staticmethod
    def _event(text, group_id=None):
        class _Ev:
            def __init__(self):
                self.group_id = group_id

            def get_message(self):
                return text

            def get_user_id(self):
                return "10000"

        return _Ev()

    def _stub(self, monkeypatch, calls):
        async def fake_finish(msg=None, **kw):
            calls.append(msg)
            raise FinishedException()

        monkeypatch.setattr(self.admin.market_cmd, "finish", fake_finish)
        monkeypatch.setattr(_admin_domain("skills"), "is_allowed", lambda ev: True)
        monkeypatch.setattr(_admin_domain("skills"), "is_superuser", lambda uid: True)
        monkeypatch.setattr(
            _admin_domain("skills"), "_live_registry", lambda: self.registry
        )

    @pytest.fixture(autouse=True)
    def _setup(self, monkeypatch, tmp_path):
        self.admin = self._admin()
        monkeypatch.setenv("AGENT_SKILLS_DIR", str(tmp_path / "skills"))
        self.registry = SkillRegistry()

    async def _run(self, text, group_id=None):
        with pytest.raises(FinishedException):
            await self.admin.handle_market(self._event(text, group_id))

    @pytest.mark.asyncio
    @pytest.mark.parametrize("group_id", ["123", None])
    async def test_non_superuser_never_reaches_installer(self, monkeypatch, group_id):
        calls = []
        self._stub(monkeypatch, calls)
        monkeypatch.setattr(_admin_domain("skills"), "is_superuser", lambda uid: False)

        def boom(*a, **k):
            raise AssertionError("不应触达安装器")

        monkeypatch.setattr(_admin_domain("skills"), "_get_installer", boom)
        await self._run("/skill https://example.com/SKILL.md", group_id)
        assert calls == ["只有管理员能管理技能。"]

    @pytest.mark.asyncio
    async def test_group_admin_rejected_before_download(self, monkeypatch):
        calls = []
        self._stub(monkeypatch, calls)

        async def boom(*a, **k):
            raise AssertionError("群聊不应触发下载")

        monkeypatch.setattr(_admin_domain("skills"), "download_skill", boom)
        await self._run("/skill https://example.com/SKILL.md", "123")
        assert calls == ["技能管理只支持超级管理员私聊。"]

    @pytest.mark.asyncio
    async def test_install_defaults_private_and_hot_loads(self, monkeypatch):
        admin = self._admin()
        calls = []
        self._stub(monkeypatch, calls)

        async def fake_download(url, skills_dir):
            return parse_skill_markdown(MARKDOWN)

        monkeypatch.setattr(_admin_domain("skills"), "download_skill", fake_download)
        await self._run("/skill https://example.com/SKILL.md")
        skill = self.registry.skills["code_reviewer"]
        assert skill.permission == "private"
        assert skill.sessions == "private"
        assert admin._get_installer(self._event("")).get("code_reviewer")
        assert "已安装" in calls[0]

    @pytest.mark.asyncio
    async def test_install_refuses_to_overwrite_same_name(self, monkeypatch):
        admin = self._admin()
        calls = []
        self._stub(monkeypatch, calls)
        installer = admin._get_installer(self._event(""))
        original = replace(
            parse_skill_markdown(MARKDOWN), prompt="original local prompt"
        )
        installer.install(original)
        self.registry.install(original)

        async def fake_download(url, skills_dir):
            return parse_skill_markdown(MARKDOWN)

        monkeypatch.setattr(_admin_domain("skills"), "download_skill", fake_download)
        await self._run("/skill https://example.com/SKILL.md")
        assert "拒绝覆盖" in calls[0]
        assert installer.get("code_reviewer").prompt == "original local prompt"
        assert (
            self.registry.skills["code_reviewer"].manifest.prompt
            == "original local prompt"
        )

    @pytest.mark.asyncio
    async def test_public_group_install(self, monkeypatch):
        calls = []
        self._stub(monkeypatch, calls)

        async def fake_download(url, skills_dir):
            return parse_skill_markdown(MARKDOWN)

        monkeypatch.setattr(_admin_domain("skills"), "download_skill", fake_download)
        await self._run("/skill https://example.com/SKILL.md --public --group")
        skill = self.registry.skills["code_reviewer"]
        assert skill.permission == "public"
        assert skill.sessions == "all"

    @pytest.mark.asyncio
    async def test_update_without_flags_reports_current_scope(self, monkeypatch):
        admin = self._admin()
        installer = admin._get_installer(self._event(""))
        installer.install(
            replace(parse_skill_markdown(MARKDOWN), permission="public", guest=True)
        )
        self.registry.install(installer.get("code_reviewer"))
        calls = []
        self._stub(monkeypatch, calls)
        await self._run("/skill code_reviewer")
        assert "当前范围" in calls[0]
        assert self.registry.skills["code_reviewer"].permission == "public"
        assert self.registry.skills["code_reviewer"].sessions == "all"

    @pytest.mark.asyncio
    async def test_update_scope_and_persist(self, monkeypatch):
        admin = self._admin()
        installer = admin._get_installer(self._event(""))
        installer.install(parse_skill_markdown(MARKDOWN))
        self.registry.install(installer.get("code_reviewer"))
        calls = []
        self._stub(monkeypatch, calls)
        await self._run("/skill code_reviewer --public --group")
        assert self.registry.skills["code_reviewer"].sessions == "all"
        reloaded = SkillInstaller(installer.skills_dir).get("code_reviewer")
        assert reloaded is not None
        assert reloaded.permission == "public" and reloaded.guest is True

    @pytest.mark.asyncio
    async def test_rm_uninstalls(self, monkeypatch):
        admin = self._admin()
        installer = admin._get_installer(self._event(""))
        installer.install(parse_skill_markdown(MARKDOWN))
        self.registry.install(installer.get("code_reviewer"))
        calls = []
        self._stub(monkeypatch, calls)
        await self._run("/skill rm code_reviewer")
        assert "code_reviewer" not in self.registry.skills
        assert SkillInstaller(installer.skills_dir).get("code_reviewer") is None

    def test_legacy_subcommands_have_higher_priority(self):
        admin = self._admin()
        assert admin.market_cmd.priority == 5
        for command in (
            admin.catalog_cmd,
            admin.install_cmd,
            admin.uninstall_cmd,
            admin.info_cmd,
            admin.list_cmd,
        ):
            assert command.priority == 6

    @pytest.mark.asyncio
    async def test_registry_failure_rolls_back_file(self, monkeypatch):
        admin = self._admin()
        calls = []
        self._stub(monkeypatch, calls)

        async def fake_download(url, skills_dir):
            return parse_skill_markdown(MARKDOWN)

        def boom(manifest):
            raise ValueError("同名冲突")

        monkeypatch.setattr(_admin_domain("skills"), "download_skill", fake_download)
        monkeypatch.setattr(self.registry, "install", boom)
        await self._run("/skill https://example.com/SKILL.md")
        assert admin._get_installer(self._event("")).get("code_reviewer") is None
        assert "失败" in calls[0]
