"""跨平台 ACL 共用的拒绝文案与静默拒绝日志口径。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# QQ / 飞书统一对外的权限拒绝文案；黑名单命中仍按统一口径静默并记 WARNING。
DENY_MESSAGE = "你没有权限使用这个功能。"


def log_blacklisted(platform: str, user_id: str, group_id: str | None) -> None:
    logger.warning(
        "[acl] 黑名单命中 platform=%s user=%s group=%s，已静默拒绝",
        platform,
        user_id,
        group_id or "-",
    )
