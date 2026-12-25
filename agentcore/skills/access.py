"""纯 Python 的 Agent 访问策略：身份、场景、级别与能力授权。

身份白名单只有 ``SUPERUSERS``，群白名单只有现有 ``ALLOWED_GROUPS``，不引入
其他用户白名单或群白名单：

- superuser 私聊不受群白名单限制；群内必须在白名单群。
- 普通数字用户在 ALLOWED_GROUPS 群内可进入 agent，默认仅获得 public、
  read_only 且 required<=low 的技能；普通用户私聊仍仅 superuser。
- 非 trusted cron 的 ``cron:<job_id>`` 伪身份在私聊目标和白名单群目标上
  保留同样的 public low 只读工具面，不随单目标/多目标组合改变；非白名单
  群仍不可用。代码注册时显式
  声明 ``group_member_allowed=True`` 的 public low 工具是窄例外：在白名单
  群及 cron 群目标（含多目标哨兵）可见，不能进入私聊，且不改变
   ``read_only=False``（仍不可并行）。
- 级别只调节 superuser 的能力上限：私聊与白名单群内按真实级别放行，
  包括 high 写/执行技能；low 档仍只开放只读面。普通群成员按 low 收窄，
  不能借全局级别或 grant/extra 获得写/执行能力。
- 群内特权范围：superuser + 白名单群 + 所需级别；非 superuser 永不得经
  grant/extra 获得 ``permission=superuser`` 技能。

本模块不导入 NoneBot；调用方可用显式 ``allowed_groups`` 注入配置。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from agentcore.platform_ids import (
    CRON_MULTI_GROUP,
    is_feishu_user_id,
    load_feishu_allowed_groups,
    platforms_match,
)
from agentcore.skills.levels import (
    DEFAULT_LEVEL,
    LEVELS,
    current_level,
    normalize_level,
)
from agentcore.workspace.utils import load_superusers

logger = logging.getLogger(__name__)

SCENES = {"private", "group"}
# restricted 是既有适配层技能（TTS/点歌）使用的权限串：superuser 可按级别
# 使用，普通用户不可见；group/user grant 即使存在也只能授权 public，且不能
# 越过 superuser 身份门。
PERMISSIONS = {"public", "private", "superuser", "restricted"}
# 保留模块级导出兼容旧调用方；规范值来源见 agentcore.platform_ids。
_CRON_MULTI_GROUP = CRON_MULTI_GROUP


def env_allowed_groups() -> set[str]:
    """QQ ALLOWED_GROUPS 与规范化飞书群 FEISHU_ALLOWED_GROUPS 的并集。"""
    groups = {
        item.strip()
        for item in (os.getenv("ALLOWED_GROUPS") or "").split(",")
        if item.strip()
    }
    groups |= load_feishu_allowed_groups()
    return groups


def _clean_superusers(values: set[str] | None) -> set[str]:
    users = {str(value) for value in (values or set())}
    if "*" in users:
        logger.warning(
            "[access] superusers 含 '*' 通配：已剔除并按空集处理（fail-closed）"
        )
        users.discard("*")
    return users


@dataclass(frozen=True)
class AccessContext:
    """一次身份/场景解析的结果；不含具体技能授权。"""

    user_id: str
    group_id: str | None
    scene: str
    is_superuser: bool
    level: str
    group_allowed: bool
    identity_allowed: bool
    identity_user_id: str

    def allows_skill(
        self,
        *,
        permission: str = "public",
        min_level: str = "low",
        read_only: bool = False,
        low_readonly: bool = False,
        sessions: str = "all",
        group_extra: bool = False,
        default_permission: str = "public",
        group_member_allowed: bool = False,
    ) -> bool:
        """该上下文能否获得此技能；schema 与 execute 必须用同一判据。"""
        if permission not in PERMISSIONS or sessions not in {"all", "private"}:
            return False
        if min_level not in LEVELS:
            raise ValueError(f"未知级别：{min_level!r}（合法：{sorted(LEVELS)})")
        if not self.identity_allowed:
            return False

        required = LEVELS[min_level]
        current = LEVELS[self.level]

        if permission == "superuser" and not self.is_superuser:
            # 非 superuser 永不因 group/user grant 或 extra 获得超管技能。
            return False

        if self.scene == "private":
            # 私聊 superuser 按真实 level；low=纯只读，普通写/执行技能要求
            # current >= max(medium, required)。显式 low_readonly 表示该技能在
            # low 档由 handler 强制只读子集；medium/high 仍按真实 level 放行。
            if not self.is_superuser:
                # 非 trusted cron 私聊目标只保留 public low 只读面。identity
                # 准入已在 evaluate() 限死为 cron: 伪身份；这里再收窄 permission
                # 与 sessions，防止仅放开身份后误泄漏 private 技能。
                return (
                    permission == "public"
                    and default_permission == "public"
                    and read_only
                    and required == LEVELS["low"]
                    and current >= required
                    and sessions in {"all", "private"}
                )
            if current == LEVELS["low"]:
                return (read_only or low_readonly) and current >= required
            if read_only or low_readonly:
                return current >= required
            return current >= LEVELS["medium"] and current >= required

        # 普通群成员默认只保留公开 low 只读面；即使上下文被手工构造，也不能
        # 借 global level=medium/high 或 low_readonly 声明获得写/执行能力。
        if not self.is_superuser:
            if permission != "public" or default_permission != "public":
                # extra 只能加开 public 且只读的 private（sessions）技能。
                return False
            readonly_surface = (
                read_only
                and required == LEVELS["low"]
                and (sessions != "private" or group_extra)
            )
            # 代码显式登记的窄例外（当前为 render_text_image / render_pivot_image）：
            # 只限真实 ALLOWED_GROUPS 群内普通数字成员，或已准入的 cron 群目标
            # （含多目标哨兵）；不能外溢到私聊/非白名单群。哨兵不是真实群号，
            # 目标群已在 runner 处逐个校验。不伪装成 read_only，仍保持串行执行。
            cron_multi_group_tool = (
                self.scene == "group"
                and self.group_id == CRON_MULTI_GROUP
                and bool(self.identity_user_id)
                and self.identity_user_id.startswith("cron:")
            )
            explicit_group_tool = (
                group_member_allowed
                and (self.group_allowed or cron_multi_group_tool)
                and required == LEVELS["low"]
                and sessions == "all"
            )
            return readonly_surface or explicit_group_tool

        if sessions == "private" and permission not in {"superuser", "restricted"}:
            # public/private 的 sessions=private 仍受 where 轴约束；只有
            # permission=superuser 的群内特权（2026-12-20）与 extra 的
            # public 只读 private 加开可以穿透。
            if permission == "private":
                return read_only and min_level == "high" and current >= required
            return group_extra and read_only and required == LEVELS["low"]

        if permission == "private":
            # 显式策略例外：high 只读 private 技能可在白名单群披露/执行。
            return read_only and min_level == "high" and current >= required
        # 群内 superuser 按真实 level 放行：low 档纯只读，medium/high 可写。
        # 显式 low_readonly 只在 low 档按只读子集放行；handler 的级别复核与
        # 命令白名单是独立纵深。普通群成员已在上面被严格收窄。
        if current == LEVELS["low"]:
            return (read_only or low_readonly) and current >= required
        return current >= required


class AccessPolicy:
    """可注入的访问策略；级别缺省每次读 env（与现有 levels 契约一致）。"""

    def __init__(
        self,
        *,
        superusers: set[str] | None = None,
        allowed_groups: set[str] | None = None,
        level: str | None = None,
    ):
        # 身份白名单默认沿用 env SUPERUSERS；显式注入用于适配层与测试隔离。
        self.superusers = _clean_superusers(
            load_superusers() if superusers is None else superusers
        )
        self.allowed_groups = {
            str(group)
            for group in (
                env_allowed_groups() if allowed_groups is None else allowed_groups
            )
        }
        self._level: str | None = None
        if level is not None:
            normalized = normalize_level(level)
            if normalized is None:
                logger.warning(
                    "%s=%r 不是 low/medium/high，回退 %s",
                    "permission level",
                    level,
                    DEFAULT_LEVEL,
                )
                normalized = DEFAULT_LEVEL
            self._level = normalized

    @property
    def level(self) -> str:
        """显式级别固定；缺省每次读 env（与 levels.current_level 契约一致）。"""
        return self._level if self._level is not None else current_level()

    def evaluate(
        self,
        user_id: str | None,
        group_id: str | None = None,
        *,
        permission_user_id: str | None = None,
    ) -> AccessContext:
        identity = str(permission_user_id or user_id or "")
        is_superuser = bool(identity) and identity in self.superusers
        scene = "group" if group_id is not None else "private"
        if scene == "private":
            group_allowed = False
        elif group_id == CRON_MULTI_GROUP:
            # 多目标 cron 哨兵不是真实群号；目标群已在 runner 处逐个校验。
            # 只有可信权限身份可把它当作群上下文，避免伪用户绕过准入。
            group_allowed = is_superuser
        else:
            group_allowed = str(group_id) in self.allowed_groups and (
                identity.startswith("cron:") or platforms_match(identity, str(group_id))
            )
        # superuser 私聊不受群白名单限制；普通成员（QQ 数字身份或规范化
        # feishu:<open_id>）只在与自己平台匹配的 ALLOWED_GROUPS 群内获得
        # low 只读 agent 准入。cron 伪身份与未知前缀身份不能走普通成员路径。
        ordinary_group_allowed = (
            not is_superuser
            and scene == "group"
            and group_allowed
            and group_id != CRON_MULTI_GROUP
            and (
                (identity.isascii() and identity.isdigit())
                or is_feishu_user_id(identity)
            )
        )
        # 非 trusted cron 仍需要 public low 只读工具（资讯摘要必须能 search）。
        # 目标组合不应改变工具面：私聊目标直接准入；群目标必须是真实白名单群
        # 或 runner 已逐个校验目标群的 multi 哨兵。写/执行、medium/high 与
        # private 技能继续由 allows_skill 的 cron/普通成员分支拒绝。
        cron_public_allowed = (
            bool(identity)
            and identity.startswith("cron:")
            and (
                scene == "private"
                or (
                    scene == "group" and (group_allowed or group_id == CRON_MULTI_GROUP)
                )
            )
        )
        identity_allowed = bool(identity) and (
            (is_superuser and (scene == "private" or group_allowed))
            or ordinary_group_allowed
            or cron_public_allowed
        )
        return AccessContext(
            user_id=str(user_id or ""),
            identity_user_id=identity,
            group_id=None if group_id is None else str(group_id),
            scene=scene,
            is_superuser=is_superuser,
            level=self.level,
            group_allowed=group_allowed,
            identity_allowed=identity_allowed,
        )
