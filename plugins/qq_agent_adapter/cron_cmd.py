"""cron 定时任务的 QQ 管理命令（/cron）与 /openclaw 导入。

**通道纪律（AC-cron-superuser-only 修订）**：仅 superuser 可用，私聊或
``ALLOWED_GROUPS`` 白名单群内均可，要求 ``medium`` 及以上；群内同样按
``AGENT_PERMISSION_LEVEL`` 的真实级别放行。与 SSH / web 写面并列的人通道；
LLM 侧另有同样仅 superuser 可用的 `cron_job_*` 技能。

业务逻辑在 agentcore/scheduler/cron_admin.py（纯函数，无 nonebot 依赖），
本模块是 matcher 薄壳。命令面见 cron_admin 的 parse_cron_cmd docstring。
"""

from __future__ import annotations

from nonebot.adapters.onebot.v11 import MessageEvent

from agentcore.scheduler.cron_admin import (
    _record,
    import_openclaw,
    parse_cron_cmd,
    parse_openclaw_cmd,
    run_cron_action,
)

from .acl import deny, is_superuser_id
from .admin_common import _not_self_message
from .command_levels import MEDIUM, on_command

cron_cmd = on_command(
    "cron",
    aliases={"定时任务"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


@cron_cmd.handle()
async def _cron_handle(event: MessageEvent):
    uid = str(event.get_user_id())
    if not is_superuser_id(uid):
        await deny(cron_cmd, event, "cron 命令仅 superuser 可用")
        return
    action, rest = parse_cron_cmd(str(event.get_message()))
    try:
        reply = run_cron_action(action, rest, owner=uid)
    except Exception as exc:
        _record("cron_failed", by=f"qq:{uid}", action=action, error=type(exc).__name__)
        await cron_cmd.finish("cron 操作失败：服务端内部错误，请查看日志后重试。")
        return
    await cron_cmd.finish(reply)


openclaw_cmd = on_command(
    "openclaw",
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


@openclaw_cmd.handle()
async def _openclaw_handle(event: MessageEvent):
    uid = str(event.get_user_id())
    if not is_superuser_id(uid):
        await deny(openclaw_cmd, event, "openclaw 命令仅 superuser 可用")
        return
    root = parse_openclaw_cmd(str(event.get_message()))
    if not root:
        await openclaw_cmd.finish(
            "用法：/openclaw import <OpenClaw 工作区目录>（bot 所在机器的本地路径）"
        )
        return
    pm = None
    try:
        from nonebot import get_driver

        pm = getattr(get_driver(), "_agent_persona_manager", None)
    except Exception:
        pm = None
    try:
        text = import_openclaw(root, persona_manager=pm)
    except Exception as exc:
        _record(
            "cron_failed",
            by=f"qq:{uid}",
            action="openclaw_import",
            error=type(exc).__name__,
        )
        await openclaw_cmd.finish("导入失败：服务端内部错误，请查看日志后重试。")
        return
    _record("openclaw_imported", by=f"qq:{uid}", root=root[:120])
    await openclaw_cmd.finish(text)
