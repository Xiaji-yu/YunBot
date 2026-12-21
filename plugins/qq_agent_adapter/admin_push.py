"""主动推送任务管理命令。"""

from __future__ import annotations

import re

from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.exception import FinishedException

from agentcore import tz
from agentcore.workspace.utils import is_superuser

from . import _get_driver
from .acl import deny, is_allowed
from .admin_common import _not_self_message, logger
from .command_levels import MEDIUM, on_command

# ============================================================
#  定时内容推送（M7）：/push list|off|run
#
# 与「定时提醒」的分界：提醒是用户自助登记、文案确定；推送是**部署级配置**的
# 任务，正文由 LLM 按 prompt 生成（见 agentcore/scheduler/push.py）。因此管理
# 入口单独一个命令，且只给管理员——它能向群里主动发言。
# ============================================================
push_cmd = on_command(
    "push",
    aliases={"定时推送"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)

_PUSH_USAGE = (
    "定时推送指令（管理员）：\n"
    "/push                查看推送任务与下次触发时间\n"
    "/push off <id>       停用一条推送任务\n"
    "/push run <id>       立即触发一次（调试用，不影响原计划）\n"
    "/push help           本说明\n"
    "任务在 config.yaml 的 push.jobs 里配置，改完重启生效。"
)

_PUSH_ACTIONS = {"list", "off", "run", "help"}


def _get_push():
    return getattr(_get_driver(), "_agent_push", None)


def parse_push_cmd(raw: str) -> tuple[str, str]:
    """解析 /push 子命令，返回 (action, argument)；不认识的子命令回退 help。"""
    text = (raw or "").strip()
    text = re.sub(
        r"^[/!！]?(push|定时推送)[\s/]*", "", text, flags=re.IGNORECASE
    ).strip()
    if not text:
        return "list", ""
    parts = text.split(maxsplit=1)
    action = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    aliases = {
        "ls": "list",
        "stop": "off",
        "disable": "off",
        "now": "run",
        "test": "run",
    }
    action = aliases.get(action, action)
    return (action, arg) if action in _PUSH_ACTIONS else ("help", "")


def _fmt_push_ts(ts) -> str:
    if not ts:
        return "-"
    return tz.fmt_ts(ts)


def _push_row_line(row: dict) -> str:
    params = row.get("params") or {}
    name = str(params.get("job_key") or "-")
    kind = "周期" if row.get("kind") == "cron" else "一次"
    state = "启用" if row.get("enabled") else "已停用"
    return (
        f"- #{row.get('id')} [{state}/{kind}] {_fmt_push_ts(row.get('next_run'))} "
        f"→ {row.get('target', '')}｜{name}"
    )


@push_cmd.handle()
async def handle_push(event: MessageEvent):
    if not is_allowed(event):
        await deny(push_cmd, event, "无权限")
    # 与 /reset / /kb 变更类命令同一标准（L25）：能往群里主动发言的入口只给管理员
    if not is_superuser(str(event.get_user_id())):
        await push_cmd.finish("只有管理员能管理定时推送。")
    push = _get_push()
    if push is None:
        await push_cmd.finish(
            "定时内容推送未启用（AGENT_PUSH_ENABLED=0 或未配置 push.jobs）。"
        )
    action, arg = parse_push_cmd(str(event.get_message()))
    try:
        if action == "help":
            await push_cmd.finish(_PUSH_USAGE)
        if action == "list":
            rows = await push.list_jobs()
            if not rows:
                await push_cmd.finish(
                    "没有配置推送任务。可参考 README「定时内容推送」在 "
                    "config.yaml 的 push.jobs 里添加。"
                )
            await push_cmd.finish(
                "\n".join(
                    [
                        f"推送任务（{len(rows)} 条）：",
                        *(_push_row_line(r) for r in rows),
                    ]
                )
            )
        if action == "off":
            ok = await push.disable_job(arg) if arg else False
            await push_cmd.finish(
                f"已停用推送任务 #{arg}"
                if ok
                else f"没找到可停用的推送任务 #{arg or '-'}（不存在或已停用）"
            )
        # action == "run"
        rows = await push.list_jobs()
        row = next((r for r in rows if str(r.get("id")) == str(arg)), None)
        if row is None:
            await push_cmd.finish(f"没找到推送任务 #{arg or '-'}")
        if not row.get("enabled"):
            await push_cmd.finish(f"推送任务 #{arg} 已停用，请先改配置后重启。")
        outcome = await push.process(row)
        messages = {
            "sent": f"已触发 #{arg}，内容已投递到 {row.get('target', '')}",
            "failed": f"#{arg} 投递失败，已顺延重试",
            "capped": f"#{arg} 已达当日每目标上限，本次跳过",
            "blocked": f"#{arg} 目标不在 ALLOWED_GROUPS 白名单，任务已停用",
            "disabled": f"#{arg} 已停用（具体原因见日志）",
        }
        await push_cmd.finish(messages.get(outcome, f"#{arg} 触发结果：{outcome}"))
    except FinishedException:
        raise  # 流程控制异常不能被下面的 except Exception 吞成「出错」
    except Exception:
        logger.exception("push cmd failed")
        await push_cmd.finish("定时推送操作出错，请稍后再试。")
