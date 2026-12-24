"""Skill 权限控制。"""

from __future__ import annotations

import logging

from agentcore.skills.access import AccessPolicy

logger = logging.getLogger(__name__)


class PermissionChecker:
    """按 superuser / user / group 控制 skill 可用性，支持通配符。

    M5（REVIEW-de09478..workdir）：superuser 集合不支持 ``"*"`` 通配。
    历史坑：env ``SUPERUSERS=*`` 会让 checker 对任何人放行（registry 层全部
    superuser 技能披露），而 handler 层 ``is_superuser`` 对所有人 fail-closed
    ——净效果=超级用户 schema 全披露 + 功能全瞎，且与「勿恢复任何形式
    superusers 通配」的 P0 决意相悖。现在 ``"*"`` 在构造期即被剔除并告警
    （按空集处理），"wildcard" 只保留给 group/user 技能名匹配（``*``、
    ``ns.*``）——那是另一维度，不受影响。
    """

    def __init__(
        self,
        superusers: set[str] | None = None,
        group_skills: dict[str, set[str]] | None = None,
        user_skills: dict[str, set[str]] | None = None,
        default_permission: str = "public",
        allowed_groups: set[str] | None = None,
    ):
        self.superusers = set(superusers or [])
        if "*" in self.superusers:
            logger.warning(
                "[permissions] superusers 含 '*' 通配：已按空集剔除（勿恢复任何"
                "形式的 superusers 通配——P0 决意，REVIEW-de09478..workdir M5）"
            )
            self.superusers.discard("*")
        self.group_skills = {k: set(v) for k, v in (group_skills or {}).items()}
        self.user_skills = {k: set(v) for k, v in (user_skills or {}).items()}
        self.default_permission = default_permission
        # 群白名单沿用 ALLOWED_GROUPS；显式注入便于适配层与测试隔离。
        self.allowed_groups = (
            AccessPolicy(superusers=self.superusers).allowed_groups
            if allowed_groups is None
            else {str(group) for group in allowed_groups}
        )
        self.policy = AccessPolicy(
            superusers=self.superusers,
            allowed_groups=self.allowed_groups,
        )

    def is_allowed(
        self,
        skill_name: str,
        user_id: str | None,
        group_id: str | None,
        skill_permission: str = "public",
        *,
        min_level: str = "low",
        read_only: bool = False,
        low_readonly: bool = False,
        sessions: str = "all",
        group_extra: bool = False,
        group_member_allowed: bool = False,
    ) -> bool:
        context = self.policy.evaluate(user_id, group_id)
        if context.allows_skill(
            permission=skill_permission,
            min_level=min_level,
            read_only=read_only,
            low_readonly=low_readonly,
            sessions=sessions,
            group_extra=group_extra,
            default_permission=self.default_permission,
            group_member_allowed=group_member_allowed,
        ):
            return True
        # group_skills / user_skills 通配或显式项只能授权 public low 只读技能，
        # 且不能突破身份/场景/群白名单/级别门禁。superuser 的能力只由 policy
        # 决定；普通成员的新群准入也不能借 grant 获得写/执行能力。
        if (
            skill_permission != "public"
            or context.is_superuser
            or not context.identity_allowed
            or min_level != "low"
            or not read_only
            or (sessions == "private" and not (group_extra and read_only))
        ):
            return False
        if user_id and user_id in self.user_skills:
            if self._matches(self.user_skills[user_id], skill_name):
                return True
        if group_id and group_id in self.group_skills:
            if self._matches(self.group_skills[group_id], skill_name):
                return True
        return False

    def _matches(self, allowed: set[str], skill_name: str) -> bool:
        if "*" in allowed:
            return True
        if skill_name in allowed:
            return True
        for pattern in allowed:
            if pattern.endswith(".*"):
                ns = pattern[:-2]
                if skill_name.startswith(f"{ns}."):
                    return True
        return False
