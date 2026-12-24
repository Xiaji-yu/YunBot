"""/export：把当前会话导出为 Markdown 文件。

仅 superuser 可用。导出范围严格等于命令所在的当前会话（私聊或白名单群），
只包含 ``user`` / ``assistant`` 消息；system prompt、tool 调用与其它会话
不会进入文件。文件投递复用 ``send_markdown_file``，不确定结果绝不重发。
"""

from __future__ import annotations

import logging

from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageEvent
from nonebot.exception import FinishedException

from agentcore import tz
from agentcore.skills.file_sender import (
    FILE_SEND_OK_PREFIX,
    FILE_SEND_UNCERTAIN_PREFIX,
    send_markdown_file,
)

from . import _get_driver
from .acl import deny, is_allowed, is_superuser_id
from .command_levels import MEDIUM, on_command

logger = logging.getLogger(__name__)

_MAX_MESSAGES = 5000
_ROLE_LABELS = {"user": "用户", "assistant": "机器人"}


def _not_self_message(event: MessageEvent) -> bool:
    self_id = str(getattr(event, "self_id", "") or "")
    return not (self_id and str(event.get_user_id()) == self_id)


export_cmd = on_command(
    "export",
    aliases={"导出"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


def _event_group_id(event: MessageEvent) -> str | None:
    if isinstance(event, GroupMessageEvent):
        return str(event.group_id)
    return None


def render_export(messages: list[dict], now: float | None = None) -> str:
    """把存储消息渲染成 Markdown；内部字段与不可对话语不会进入文件。"""
    now = tz.monotonic_like_ts() if now is None else now
    visible = [m for m in messages if m.get("role") in _ROLE_LABELS]
    lines = [
        "# 会话导出",
        "",
        f"- 导出时间：{tz.fmt_ts(now, '%Y-%m-%d %H:%M:%S')}",
        f"- 消息数：{len(visible)}",
        "",
    ]
    if len(messages) >= _MAX_MESSAGES:
        lines.extend(
            [
                f"> 存储消息较多，本文件仅包含最近 {_MAX_MESSAGES} 条中的对话内容。",
                "",
            ]
        )
    if len(visible) < len(messages):
        lines.extend(["> system / tool 消息已省略。", ""])
    for msg in visible:
        ts = msg.get("ts")
        stamp = tz.fmt_ts(ts, "%Y-%m-%d %H:%M:%S") if ts else "时间未知"
        lines.extend(
            [
                f"## {_ROLE_LABELS[msg['role']]} · {stamp}",
                "",
                str(msg.get("content") or ""),
                "",
            ]
        )
    if not visible:
        lines.append("本会话还没有可导出的对话。")
    return "\n".join(lines).rstrip() + "\n"


@export_cmd.handle()
async def handle_export(event: MessageEvent) -> None:
    if not is_allowed(event):
        await deny(export_cmd, event, "无权限")
    if not is_superuser_id(str(event.get_user_id())):
        await export_cmd.finish("只有管理员能导出会话。")

    store = getattr(_get_driver(), "_agent_memory", None)
    if store is None:
        await export_cmd.finish("会话存储未初始化，无法导出。")
    try:
        session_id = await store.resolve_session(
            str(event.get_user_id()), _event_group_id(event)
        )
        messages = await store.get_history_window(session_id, limit=_MAX_MESSAGES)
        content = render_export(messages)
        group_id = _event_group_id(event)
        filename = (
            f"yunbot-session-{'group' if group_id else 'private'}-{tz.day_key()}.md"
        )
        result = await send_markdown_file(
            str(event.get_user_id()), content, filename=filename, group_id=group_id
        )
    except FinishedException:
        raise
    except Exception:
        logger.exception("export command failed")
        await export_cmd.finish("导出失败，请稍后再试。")
        return

    if str(result).startswith(FILE_SEND_OK_PREFIX):
        await export_cmd.finish(f"已导出当前会话：{filename}")
    elif str(result).startswith(FILE_SEND_UNCERTAIN_PREFIX):
        # 文件可能已经送达：只说明情况，绝不重发。
        await export_cmd.finish("文件发送结果不确定，可能已送达；未重复发送。")
    else:
        await export_cmd.finish(
            f"文件发送失败：{filename}。请检查群文件权限或稍后再试。"
        )
