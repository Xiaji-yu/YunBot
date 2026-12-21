from __future__ import annotations

import stat

import pytest

from agentcore.skills.admin_skills import register_skill_admin_skills
from agentcore.skills.installer import SkillInstaller
from agentcore.skills.manifest import SkillManifest
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry


def _registry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agentcore.skills.admin_skills.is_superuser", lambda uid: uid == "u1"
    )
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    registry = SkillRegistry(PermissionChecker(superusers={"u1"}))
    installer = SkillInstaller(skills_dir=tmp_path / "skills")
    register_skill_admin_skills(registry, installer)
    return registry, installer


@pytest.mark.parametrize(
    "name",
    ["skill_config_create", "skill_config_update", "skill_config_delete"],
)
def test_skill_config_mutations_declare_high_min_level(tmp_path, monkeypatch, name):
    registry, _installer = _registry(tmp_path, monkeypatch)
    assert registry.skills[name].min_level == "high"


def test_skill_config_reads_stay_low_min_level(tmp_path, monkeypatch):
    registry, _installer = _registry(tmp_path, monkeypatch)
    assert registry.skills["skill_config_list"].min_level == "low"
    assert registry.skills["skill_config_get"].min_level == "low"


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["low", "medium"])
async def test_skill_config_mutations_hidden_below_high(tmp_path, monkeypatch, level):
    registry, _installer = _registry(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
    names = {s["function"]["name"] for s in registry.get_schemas("u1")}
    assert "skill_config_list" in names and "skill_config_get" in names
    assert "skill_config_create" not in names
    assert "skill_config_update" not in names
    assert "skill_config_delete" not in names


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["low", "medium"])
async def test_skill_config_handlers_recheck_high_when_registry_bypassed(
    tmp_path, monkeypatch, level
):
    registry, installer = _registry(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)

    class _AllowAll:
        def is_allowed(self, *a, **k):
            return True

    registry.permission_checker = _AllowAll()
    cases = [
        (
            "skill_config_create",
            {
                "name": "denied_skill",
                "description": "x",
                "prompt": "y",
            },
        ),
        ("skill_config_update", {"name": "denied_skill", "prompt": "y"}),
        ("skill_config_delete", {"name": "denied_skill"}),
    ]
    for skill, kwargs in cases:
        out = await registry.execute(skill, user_id="u1", **kwargs)
        assert "无权限" in out and "high" in out, (skill, out)
    assert installer.get("denied_skill") is None
    assert "denied_skill" not in registry.skills


@pytest.mark.asyncio
async def test_create_update_delete_prompt_skill(tmp_path, monkeypatch):
    registry, installer = _registry(tmp_path, monkeypatch)
    names = {s["function"]["name"] for s in registry.get_schemas("u1")}
    assert "skill_config_create" in names
    out = await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="daily_report",
        description="每日汇总",
        prompt="请总结今天的群聊。",
        permission="public",
    )
    assert "已创建" in out
    manifest = installer.get("daily_report")
    assert manifest is not None
    assert "daily_report" in registry.skills
    path = tmp_path / "skills" / "daily_report.yaml"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    listed = await registry.execute("skill_config_list", user_id="u1")
    assert "daily_report" in listed
    assert "请总结今天的群聊" not in listed

    out = await registry.execute(
        "skill_config_update",
        user_id="u1",
        name="daily_report",
        prompt="请总结今天的重点。",
    )
    assert "已更新" in out
    assert installer.get("daily_report").prompt == "请总结今天的重点。"

    out = await registry.execute(
        "skill_config_delete", user_id="u1", name="daily_report"
    )
    assert "已删除" in out
    assert installer.get("daily_report") is None
    assert "daily_report" not in registry.skills
    assert not path.exists()


@pytest.mark.asyncio
async def test_cannot_create_builtin_skill_name(tmp_path, monkeypatch):
    registry, installer = _registry(tmp_path, monkeypatch)
    registry.register(
        "builtin_tool",
        "builtin",
        {"type": "object", "properties": {}},
        permission="public",
    )(lambda **kwargs: "ok")
    out = await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="builtin_tool",
        description="x",
        prompt="y",
    )
    assert "创建失败" in out
    assert installer.get("builtin_tool") is None


@pytest.mark.asyncio
async def test_deleting_conflicting_yaml_keeps_builtin(tmp_path, monkeypatch):
    registry, installer = _registry(tmp_path, monkeypatch)

    async def _builtin(**kwargs):
        return "builtin"

    registry.register(
        "shadowed",
        "builtin",
        {"type": "object", "properties": {}},
        permission="public",
    )(_builtin)
    installer.install(
        SkillManifest(
            name="shadowed",
            description="yaml",
            type="prompt",
            prompt="yaml prompt",
            permission="public",
        )
    )
    out = await registry.execute("skill_config_delete", user_id="u1", name="shadowed")
    assert "已删除" in out
    assert installer.get("shadowed") is None
    assert "shadowed" in registry.skills
    assert registry.skills["shadowed"].manifest is None
    assert await registry.execute("shadowed", user_id="u1") == "builtin"


@pytest.mark.asyncio
async def test_guest_requires_public_and_limits(tmp_path, monkeypatch):
    registry, _installer = _registry(tmp_path, monkeypatch)
    out = await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="secret_skill",
        description="x",
        prompt="y",
        permission="superuser",
        guest=True,
    )
    assert "guest=true 仅允许用于 public" in out

    out = await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="long_skill",
        description="x" * 501,
        prompt="y",
    )
    assert "description 超过" in out

    out = await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="bad name",
        description="x",
        prompt="y",
    )
    assert "校验失败" in out


@pytest.mark.asyncio
async def test_non_superuser_cannot_manage_skills(tmp_path, monkeypatch):
    registry, _installer = _registry(tmp_path, monkeypatch)
    out = await registry.execute(
        "skill_config_create",
        user_id="u2",
        name="daily",
        description="x",
        prompt="y",
    )
    assert "unknown skill" in out


@pytest.mark.asyncio
async def test_create_rolls_back_registry_when_disk_write_fails(tmp_path, monkeypatch):
    registry, installer = _registry(tmp_path, monkeypatch)

    def _fail(_manifest):
        raise OSError("disk full")

    monkeypatch.setattr(installer, "install", _fail)
    out = await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="rollback_skill",
        description="x",
        prompt="y",
    )
    assert "创建失败" in out
    assert "rollback_skill" not in registry.skills


@pytest.mark.asyncio
async def test_update_restores_old_manifest_when_disk_write_fails(
    tmp_path, monkeypatch
):
    registry, installer = _registry(tmp_path, monkeypatch)
    await registry.execute(
        "skill_config_create",
        user_id="u1",
        name="stable_skill",
        description="x",
        prompt="old prompt",
    )

    def _fail(_manifest):
        raise OSError("disk full")

    monkeypatch.setattr(installer, "install", _fail)
    out = await registry.execute(
        "skill_config_update",
        user_id="u1",
        name="stable_skill",
        prompt="new prompt",
    )
    assert "更新失败" in out
    assert registry.skills["stable_skill"].manifest.prompt == "old prompt"
