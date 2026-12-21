"""聊天内 Skill 管理技能：超管私聊创建/修改/删除 prompt 型技能。"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from agentcore.diagnostics import record
from agentcore.skills.levels import at_least
from agentcore.skills.manifest import SkillManifest
from agentcore.workspace.utils import is_superuser

if TYPE_CHECKING:
    from agentcore.skills.installer import SkillInstaller
    from agentcore.skills.registry import SkillRegistry

logger = logging.getLogger(__name__)

_MAX_DESCRIPTION = 500
_MAX_PROMPT = 20000
_ALLOWED_PERMISSIONS = {"public", "superuser"}


def _denied(user_id: str) -> str | None:
    if user_id.startswith("cron:"):
        return "Skill 配置技能在无人值守轮次中不可用。"
    if not is_superuser(user_id):
        return "无权限：仅超级管理员可管理 Skill。"
    return None


def _mutation_denied(user_id: str) -> str | None:
    denied = _denied(user_id)
    if denied:
        return denied
    if not at_least("high"):
        return "无权限：当前权限级别不足，Skill 管理需要 high 级别。"
    return None


def _metadata(manifest: SkillManifest) -> dict[str, Any]:
    return {
        "name": manifest.name,
        "description": manifest.description,
        "type": manifest.type,
        "permission": manifest.permission,
        "guest": manifest.guest,
        "prompt_chars": len(manifest.prompt),
        "parameters": [p.get("name") for p in manifest.parameters],
    }


def _validate_fields(
    *,
    name: str,
    description: str,
    prompt: str,
    permission: str,
    guest: bool,
    parameters: list[dict[str, Any]],
) -> SkillManifest:
    if len(description) > _MAX_DESCRIPTION:
        raise ValueError(f"description 超过 {_MAX_DESCRIPTION} 字上限")
    if len(prompt) > _MAX_PROMPT:
        raise ValueError(f"prompt 超过 {_MAX_PROMPT} 字上限")
    if permission not in _ALLOWED_PERMISSIONS:
        raise ValueError("permission 仅允许 public / superuser")
    if guest and permission != "public":
        raise ValueError("guest=true 仅允许用于 public 技能")
    return SkillManifest(
        name=name,
        description=description,
        type="prompt",
        prompt=prompt,
        parameters=parameters,
        permission=permission,
        guest=guest,
    )


def register_skill_admin_skills(
    registry: SkillRegistry, installer: SkillInstaller
) -> None:
    name_prop = {
        "type": "string",
        "description": "技能名（小写字母/数字/_/点，例如 daily_report）",
    }

    async def list_skills(user_id: str = "", group_id: str | None = None) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        items = [_metadata(m) for m in installer.list_manifests()]
        return json.dumps(items, ensure_ascii=False, indent=2)

    async def get_skill(
        name: str = "", user_id: str = "", group_id: str | None = None
    ) -> str:
        denied = _denied(user_id)
        if denied:
            return denied
        manifest = installer.get(name)
        if manifest is None:
            return f"未找到安装型技能：{name}（内置/代码技能不能在此查看）"
        return manifest.to_yaml()

    async def create_skill(
        name: str = "",
        description: str = "",
        prompt: str = "",
        permission: str = "superuser",
        guest: bool = False,
        parameters: list[dict[str, Any]] | None = None,
        user_id: str = "",
        group_id: str | None = None,
        **kwargs: Any,
    ) -> str:
        denied = _mutation_denied(user_id)
        if denied:
            return denied
        name = (name or "").strip()
        if installer.get(name) is not None:
            return f"技能已存在：{name}；请用 skill_config_update 修改"
        try:
            manifest = _validate_fields(
                name=name,
                description=(description or "").strip(),
                prompt=(prompt or "").strip(),
                permission=permission,
                guest=bool(guest),
                parameters=list(parameters or []),
            )
        except ValueError as exc:
            return f"Skill 校验失败：{exc}"

        try:
            registry.install(manifest)
            try:
                installer.install(manifest)
            except Exception:
                registry.uninstall(manifest.name)
                raise
        except Exception as exc:
            logger.exception("skill create failed")
            return f"Skill 创建失败：{exc}"
        record("skill_config_changed", action="create", name=manifest.name)
        return f"已创建 prompt 技能：{manifest.name}"

    async def update_skill(
        name: str = "",
        description: str | None = None,
        prompt: str | None = None,
        permission: str | None = None,
        guest: bool | None = None,
        parameters: list[dict[str, Any]] | None = None,
        user_id: str = "",
        group_id: str | None = None,
        **kwargs: Any,
    ) -> str:
        denied = _mutation_denied(user_id)
        if denied:
            return denied
        name = (name or "").strip()
        old = installer.get(name)
        if old is None:
            return f"只能修改通过安装器创建/安装的 prompt 技能：{name}"
        if old.type != "prompt":
            return f"聊天内只能修改 prompt 型技能：{name}"
        try:
            manifest = _validate_fields(
                name=name,
                description=old.description if description is None else description,
                prompt=old.prompt if prompt is None else prompt,
                permission=old.permission if permission is None else permission,
                guest=old.guest if guest is None else bool(guest),
                parameters=list(old.parameters if parameters is None else parameters),
            )
        except ValueError as exc:
            return f"Skill 校验失败：{exc}"

        try:
            registry.install(manifest)
            try:
                installer.install(manifest)
            except Exception:
                registry.install(old)
                raise
        except Exception as exc:
            logger.exception("skill update failed")
            return f"Skill 更新失败：{exc}"
        record("skill_config_changed", action="update", name=manifest.name)
        return f"已更新 prompt 技能：{manifest.name}"

    async def delete_skill(
        name: str = "", user_id: str = "", group_id: str | None = None
    ) -> str:
        denied = _mutation_denied(user_id)
        if denied:
            return denied
        name = (name or "").strip()
        if installer.get(name) is None:
            return f"只能删除通过安装器创建/安装的 prompt 技能：{name}"
        if not installer.uninstall(name):
            return f"删除失败：{name}"
        # 同名 YAML 可能因启动期与代码技能冲突而被跳过安装；此时 register
        # 里仍是代码注册的内置技能（manifest=None），不能顺手删掉它。
        skill = registry.skills.get(name)
        if skill is not None and skill.manifest is not None:
            registry.uninstall(name)
        record("skill_config_changed", action="delete", name=name)
        return f"已删除 prompt 技能：{name}"

    registry.register(
        "skill_config_list",
        "列出通过安装器安装的 prompt 技能（不含正文）。",
        {"type": "object", "properties": {}},
        permission="superuser",
        read_only=True,
    )(list_skills)
    registry.register(
        "skill_config_get",
        "查看一个安装型 prompt 技能的完整 YAML。",
        {
            "type": "object",
            "properties": {"name": name_prop},
            "required": ["name"],
        },
        permission="superuser",
        read_only=True,
    )(get_skill)
    registry.register(
        "skill_config_create",
        "创建一个 prompt 型技能；name/description/prompt 必填。",
        {
            "type": "object",
            "properties": {
                "name": name_prop,
                "description": {"type": "string"},
                "prompt": {
                    "type": "string",
                    "description": "系统提示词正文，最多 20000 字",
                },
                "permission": {
                    "type": "string",
                    "enum": ["public", "superuser"],
                },
                "guest": {"type": "boolean"},
                "parameters": {
                    "type": "array",
                    "items": {"type": "object"},
                },
            },
            "required": ["name", "description", "prompt"],
        },
        permission="superuser",
        read_only=False,
        min_level="high",
    )(create_skill)
    registry.register(
        "skill_config_update",
        "修改一个安装型 prompt 技能；省略的字段保留原值。",
        {
            "type": "object",
            "properties": {
                "name": name_prop,
                "description": {"type": "string"},
                "prompt": {"type": "string"},
                "permission": {
                    "type": "string",
                    "enum": ["public", "superuser"],
                },
                "guest": {"type": "boolean"},
                "parameters": {
                    "type": "array",
                    "items": {"type": "object"},
                },
            },
            "required": ["name"],
        },
        permission="superuser",
        read_only=False,
        min_level="high",
    )(update_skill)
    registry.register(
        "skill_config_delete",
        "删除一个通过安装器创建/安装的 prompt 技能。",
        {
            "type": "object",
            "properties": {"name": name_prop},
            "required": ["name"],
        },
        permission="superuser",
        read_only=False,
        min_level="high",
    )(delete_skill)
