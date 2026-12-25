"""跨平台身份规范化与平台归属判定。

QQ 身份保持裸 ASCII 数字（与 OneBot user_id / group_id 一致）；飞书身份使用
带平台的唯一规范形式，避免两个平台相同字面量串号：

- 用户（open_id）：``feishu:<open_id>``
- 群（chat_id）：``feishu-group:<chat_id>``

配置输入接受裸 ID 或已带前缀的规范 ID；空值、含多余冒号或混用平台前缀的
条目在加载时丢弃并告警（fail-closed）。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable

logger = logging.getLogger(__name__)

FEISHU_USER_PREFIX = "feishu:"
FEISHU_GROUP_PREFIX = "feishu-group:"
CRON_MULTI_GROUP = "__cron_multi_group__"


def _clean_body(value: str, prefix: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.startswith(prefix):
        body = text[len(prefix) :]
    else:
        if ":" in text:
            return None
        body = text
    if not body or ":" in body or any(ch.isspace() for ch in body):
        return None
    return body


def normalize_feishu_user(value: str) -> str | None:
    """把裸 open_id 或 ``feishu:<open_id>`` 归一为 ``feishu:<open_id>``。"""
    body = _clean_body(value, FEISHU_USER_PREFIX)
    return f"{FEISHU_USER_PREFIX}{body}" if body is not None else None


def normalize_feishu_group(value: str) -> str | None:
    """把裸 chat_id 或 ``feishu-group:<chat_id>`` 归一为规范群 ID。"""
    body = _clean_body(value, FEISHU_GROUP_PREFIX)
    return f"{FEISHU_GROUP_PREFIX}{body}" if body is not None else None


def normalize_qq_user(value: str) -> str | None:
    text = str(value or "").strip()
    return text if text.isascii() and text.isdigit() else None


def normalize_platform_id(value: str, *, platform: str, kind: str = "user") -> str:
    """规范化身份或抛 ``ValueError``；供显式注入/配置校验使用。"""
    if kind not in {"user", "group"}:
        raise ValueError(f"未知身份类型：{kind!r}")
    if platform == "qq":
        normalized = normalize_qq_user(value)
    elif platform == "feishu":
        normalizer = normalize_feishu_user if kind == "user" else normalize_feishu_group
        normalized = normalizer(value)
    else:
        raise ValueError(f"未知平台：{platform!r}")
    if normalized is None:
        raise ValueError(f"非法 {platform} {kind} 身份：{value!r}")
    return normalized


def is_feishu_user_id(value: str) -> bool:
    text = str(value or "")
    return text.startswith(FEISHU_USER_PREFIX) and normalize_feishu_user(text) == text


def is_feishu_group_id(value: str) -> bool:
    text = str(value or "")
    return text.startswith(FEISHU_GROUP_PREFIX) and normalize_feishu_group(text) == text


def is_qq_user_id(value: str) -> bool:
    text = str(value or "")
    return bool(text) and text.isascii() and text.isdigit()


def user_platform(value: str) -> str:
    text = str(value or "")
    if is_feishu_user_id(text):
        return "feishu"
    if is_qq_user_id(text):
        return "qq"
    if text.startswith("cron:"):
        return "cron"
    return "unknown"


def group_platform(value: str) -> str:
    text = str(value or "")
    if text == CRON_MULTI_GROUP:
        return "cron-multi"
    if is_feishu_group_id(text):
        return "feishu"
    if is_qq_user_id(text):
        return "qq"
    return "unknown"


def is_legacy_opaque_id(value: str) -> bool:
    """无平台冒号、非纯数字的旧式不透明 ID（测试/外部调用兼容）。

    这类 ID 不能伪装成真实 QQ/飞书身份进入普通成员路径；只用于保留显式注入
    superuser/白名单时的旧式 superuser 权限判定。
    """
    text = str(value or "").strip()
    return bool(text) and ":" not in text and not text.isdigit()


def platforms_match(user_id: str, group_id: str) -> bool:
    """真实用户与真实群必须属于同一平台；未知/混合前缀一律不匹配。

    legacy opaque 身份（无冒号非数字，如 ``u1``）可配 QQ 数字群或 legacy
    opaque 群，保持旧测试/调用方显式注入白名单的兼容；带未知冒号前缀的
    身份与群仍严格拒绝。
    """
    up = user_platform(user_id)
    gp = group_platform(group_id)
    if up in {"qq", "feishu"}:
        return up == gp
    if is_legacy_opaque_id(user_id):
        return gp == "qq" or is_legacy_opaque_id(group_id)
    return False


def _split_env_list(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
        except Exception:
            data = None
        if isinstance(data, list):
            return [str(item).strip() for item in data if str(item).strip()]
    return [item.strip() for item in text.split(",") if item.strip()]


def load_normalized_list(
    env_name: str,
    normalizer: Callable[[str], str | None],
) -> set[str]:
    raw = os.getenv(env_name) or ""
    result: set[str] = set()
    for entry in _split_env_list(raw):
        normalized = normalizer(entry)
        if normalized is None:
            logger.warning(
                "[platform_ids] %s 含非法条目 %r（已忽略）：请填写裸 ID 或带正确平台前缀的 ID",
                env_name,
                entry,
            )
            continue
        result.add(normalized)
    return result


def load_feishu_superusers() -> set[str]:
    return load_normalized_list("FEISHU_SUPERUSERS", normalize_feishu_user)


def load_feishu_allowed_groups() -> set[str]:
    return load_normalized_list("FEISHU_ALLOWED_GROUPS", normalize_feishu_group)


def load_feishu_blocked_users() -> set[str]:
    return load_normalized_list("FEISHU_BLOCKED_USERS", normalize_feishu_user)
