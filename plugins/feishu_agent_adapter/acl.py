"""飞书适配层 ACL：规范化飞书身份、群白名单、黑名单与统一拒绝出口。"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from agentcore.platform_ids import (
    load_feishu_allowed_groups,
    load_feishu_blocked_users,
    load_feishu_superusers,
    normalize_feishu_group,
    normalize_feishu_user,
)
from plugins.agent_runtime.acl_common import DENY_MESSAGE, log_blacklisted

logger = logging.getLogger(__name__)

FEISHU_SUPERUSERS = load_feishu_superusers()
FEISHU_ALLOWED_GROUPS = load_feishu_allowed_groups()
FEISHU_BLOCKED_USERS = load_feishu_blocked_users()


def _user_key(user_id: str) -> str:
    return normalize_feishu_user(user_id) or ""


def is_superuser_id(user_id: str) -> bool:
    key = _user_key(user_id)
    return bool(key) and key in load_feishu_superusers()


def is_blocked(user_id: str) -> bool:
    key = _user_key(user_id)
    if not key or key in load_feishu_superusers():
        return False
    return key in load_feishu_blocked_users()


def group_allowed(group_id: str) -> bool:
    key = normalize_feishu_group(group_id)
    return bool(key) and key in load_feishu_allowed_groups()


def is_allowed(user_id: str, group_id: str | None = None) -> bool:
    """私聊仅超管；群聊必须命中群白名单，黑名单用户拒绝（超管豁免）。"""
    key = _user_key(user_id)
    if not key:
        return False
    superusers = load_feishu_superusers()
    if key in superusers:
        if group_id is None:
            return True
        return group_allowed(group_id)
    if key in load_feishu_blocked_users():
        return False
    if group_id is None:
        return False
    return group_allowed(group_id)


async def deny(
    send: Callable[[str], Awaitable[None]],
    user_id: str,
    group_id: str | None = None,
    message: str = DENY_MESSAGE,
) -> None:
    """与 QQ acl.deny 同口径：黑名单静默（只记 WARNING），其余回统一拒绝文案。"""
    if is_blocked(user_id):
        log_blacklisted("feishu", user_id, group_id)
        return
    await send(message)
