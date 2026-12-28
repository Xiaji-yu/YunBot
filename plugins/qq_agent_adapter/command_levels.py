"""QQ 命令的统一 low / medium / high 门禁与登记表。

边界（用户最新确认）：
- 普通数字群成员在 ``ALLOWED_GROUPS`` 群内仅可用 min_level=low 且 read_only
  的命令；私聊、非白名单群、medium/high 命令仍拒绝；
- ``SUPERUSERS`` 保留私聊与群内三级命令能力；黑名单仍静默；
- superuser 私聊与群内都按 ``AGENT_PERMISSION_LEVEL`` 的真实级别；
- superuser 群内必须命中 ``ALLOWED_GROUPS``；群白名单与身份门禁不因级别放宽，
  但不再对 high 写/执行命令做额外封顶；
- 涉及秘密或任意安装的命令可声明 ``private_only``，即使 superuser high 也不在
  群内开放（当前 `/2fa` 与 `/skill`）。

每个 ``on_command`` 必须声明 ``min_level`` 与 ``read_only``。工厂在 matcher
分发前包裹 handler，权限判断先于任何副作用；直接调用原始 handler 的既有
单元测试不受影响。拒绝文案统一且不透露命令能力；黑名单与群友越权使用 / 命令
静默拒绝（只留日志），superuser 自身被拒仍提示。

trusted cron 的身份由本层按事件判定；任务数据身份仍由 cron handler 显式
传入 ``owner=uid``，两层不互相替代。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

from nonebot import on_command as _nonebot_on_command

from agentcore.skills.levels import current_level

from .acl import deny, group_allowed, is_blocked, is_superuser_id

logger = logging.getLogger(__name__)

LOW = "low"
MEDIUM = "medium"
HIGH = "high"
_LEVEL_RANK = {LOW: 0, MEDIUM: 1, HIGH: 2}

DENY_MESSAGE = "无权限使用这个命令。"


@dataclass(frozen=True)
class CommandSpec:
    """一条 QQ 命令的权限声明。"""

    command: str
    min_level: str
    read_only: bool
    matcher: Any = field(default=None, repr=False, compare=False)
    private_only: bool = False


REGISTRY: dict[str, CommandSpec] = {}


def effective_level(event) -> str | None:
    """事件身份对应的级别：仅 superuser 有级别，普通用户为 None。"""
    if is_superuser_id(str(event.get_user_id())):
        return current_level()
    return None


def action_allowed(event, min_level: str, read_only: bool) -> bool:
    """动作纯判定：场景准入 + 身份级别 + 只读限制，不发送任何回复。

    ``on_command`` 与自然语言写确认共用此判据，避免确认入口退回旧的
    ``acl.is_allowed`` 而漏掉群白名单与级别门禁。
    """
    if min_level not in _LEVEL_RANK:
        return False
    if is_blocked(event):
        return False

    uid = str(event.get_user_id())
    group_id = getattr(event, "group_id", None)
    if not is_superuser_id(uid):
        # 普通成员只在白名单群获得 low 只读命令；非数字伪身份（cron:j1 等）
        # 不得借该路径获得命令能力。
        return (
            group_id is not None
            and uid.isascii()
            and uid.isdigit()
            and group_allowed(str(group_id))
            and min_level == LOW
            and read_only
        )

    if group_id is not None and not group_allowed(str(group_id)):
        # superuser 不豁免群白名单。
        return False

    level = effective_level(event)
    if level is None or _LEVEL_RANK[level] < _LEVEL_RANK[min_level]:
        return False
    if not read_only and level == LOW:
        return False
    return True


def command_allowed(event, spec: CommandSpec) -> bool:
    """命令准入委托共享动作判据，并保留明确的私聊专属命令边界。"""
    if spec.private_only and getattr(event, "group_id", None) is not None:
        return False
    return action_allowed(event, spec.min_level, spec.read_only)


def on_command(
    command: str,
    *,
    min_level: str,
    read_only: bool,
    private_only: bool = False,
    **kwargs,
):
    """``nonebot.on_command`` 的权限登记包装器。

    ``min_level`` / ``read_only`` 是必填声明，漏写会在 import 期直接失败，
    避免新命令悄悄绕过门禁。原有 rule（含 self 过滤）保持不变。
    """
    if min_level not in _LEVEL_RANK:
        raise ValueError(f"unknown command level: {min_level!r}")
    if private_only and read_only:
        raise ValueError("private_only requires a write command")
    if command in REGISTRY:
        raise ValueError(f"command already registered: {command!r}")

    matcher = _nonebot_on_command(command, **kwargs)
    spec = CommandSpec(
        command, min_level, read_only, matcher, private_only=private_only
    )
    REGISTRY[command] = spec
    matcher.command_spec = spec
    original_handle = matcher.handle

    def handle(*args, **kwargs):
        # NoneBot 2.x 的 Matcher.handle() 是同步 decorator factory：先拿原
        # decorator，再返回我们的 decorator，避免把 decorator 本身当 handler。
        decorator = original_handle(*args, **kwargs)

        def wrap(callback):
            @wraps(callback)
            async def guarded(event, *handler_args, **handler_kwargs):
                if not command_allowed(event, spec):
                    # 群友越权使用 / 命令时静默（只留 WARNING 日志）；superuser
                    # 自身被拒（非白名单群/级别不足）仍提示。finish 抛
                    # FinishedException，保证副作用 handler 不会继续执行。
                    silent = not is_superuser_id(str(event.get_user_id()))
                    await deny(matcher, event, DENY_MESSAGE, silent=silent)
                    return
                return await callback(event, *handler_args, **handler_kwargs)

            # 分发走 guarded；模块级名字保留原始 handler，既有直接调用
            # 单测仍验证各自业务逻辑，不会把权限文案断言一并改掉。
            decorator(guarded)
            return callback

        return wrap

    matcher.handle = handle
    return matcher


def registered_commands() -> dict[str, CommandSpec]:
    """只读快照，供帮助菜单等展示面使用。"""
    return dict(REGISTRY)
