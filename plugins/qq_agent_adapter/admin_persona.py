"""人格管理命令与工作区删除确认。"""

from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path

from nonebot import on_message
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.exception import FinishedException

from agentcore.personas.backup import (
    atomic_copy_0600,
    persona_backup_path,
    prune_persona_backups,
)
from agentcore.workspace.utils import is_superuser

from . import _get_driver
from .acl import deny, is_allowed
from .admin_common import _not_self_message, logger
from .command_levels import DENY_MESSAGE, MEDIUM, action_allowed, on_command
from .persona_utils import parse_persona_cmd

# ============================================================
#  人格系统
# ============================================================
# /persona new|edit 的两段确认暂存：token → (时间戳, 数据)；5 分钟过期
_persona_pending: dict[str, tuple[float, dict]] = {}

persona_cmd = on_command(
    "persona",
    aliases={"personas", "人格", "人设"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


def _record(kind: str, **kw) -> None:
    from agentcore.diagnostics import record

    record(kind, **kw)


def _persona_objs():
    driver = _get_driver()
    memory = getattr(driver, "_agent_memory", None)
    manager = getattr(driver, "_agent_persona_manager", None)
    return memory, manager


def _persona_list_lines(manager) -> list[str]:
    lines = ["可用人格："]
    for p in manager.list():
        mark = "⭐" if p.default else " "
        lines.append(f"{mark} {p.name}：{p.description or '（无描述）'}")
    return lines


@persona_cmd.handle()
async def handle_persona(event: MessageEvent):
    if not is_allowed(event):
        await deny(persona_cmd, event, "无权限")
    memory, manager = _persona_objs()
    if memory is None or manager is None:
        await persona_cmd.finish("人格系统未初始化。")

    user_id = str(event.get_user_id())
    group_id = str(getattr(event, "group_id", "") or "")
    action, name = parse_persona_cmd(str(event.get_message()))

    # 群聊里人格是**群级配置**，只有 SUPERUSERS 能查看与切换；非超管按
    # ACL 静默口径处理（不回话，不给探测口），但留 WARNING 日志——日志是
    # 事后追责的唯一线索（与「戳一戳未授权」2026-10-12 定夺同源）。
    if group_id and not is_superuser(user_id):
        logger.warning(
            "persona command denied in group %s for non-superuser %s: %s",
            group_id,
            user_id,
            str(event.get_message())[:80],
        )
        return

    try:
        if group_id:
            # ---------- 群聊：群人格（群内共享，优先级最高） ----------
            current = await memory.get_group_persona(group_id)
            if action == "list":
                if current:
                    cur_line = f"当前群人格：{current}（管理员配置）"
                else:
                    user_choice = await memory.get_user_persona(user_id)
                    default = manager.default()
                    fallback = user_choice or (default.name if default else "（无）")
                    cur_line = f"当前群人格：未配置（本群回落到 {fallback}）"
                lines = [cur_line] + _persona_list_lines(manager)
                lines.append(
                    "用法：/persona use <名字> 设置本群人格；/persona reset 清除本群人格"
                    "（仅 SUPERUSERS，只作用于本群）"
                )
                await persona_cmd.finish("\n".join(lines))

            if action == "reset":
                existed = await memory.clear_group_persona(group_id)
                await persona_cmd.finish(
                    "已清除本群人格，回落到用户选择/默认人格。"
                    if existed
                    else "本群未配置人格，无需清除。"
                )

            # action == "use"
            persona = manager.get(name) if name else None
            if persona:
                await memory.set_group_persona(group_id, persona.name)
                await persona_cmd.finish(
                    f"已设置本群人格：{persona.name}\n{persona.description or ''}"
                )

            lines = [f"未找到人格：{name or '（空）'}"] + _persona_list_lines(manager)
            await persona_cmd.finish("\n".join(lines))

        # ---------- 私聊：用户选择（跨群全局偏好，现状） ----------
        if action == "list":
            default = manager.default()
            current = await memory.get_user_persona(user_id)
            cur_name = current or (default.name if default else "（无）")
            lines = [f"当前人格：{cur_name}"]
            lines += _persona_list_lines(manager)
            lines.append(
                "用法：/persona list 查看；/persona use <名字> 或直接 /persona <名字> 切换；/persona reset 恢复默认"
            )
            await persona_cmd.finish("\n".join(lines))

        if action == "reset":
            await memory.set_user_persona(user_id, None)
            await persona_cmd.finish("已恢复默认人格。")

        # ---------- 人格新建/覆盖编辑（superuser 私聊，两段确认） ----------
        # 修改人格的人通道之一（SSH / web / QQ 私聊命令；LLM 零通道不变）。
        # group_id 分支上面已 return，走到这里的 new/edit 只可能是私聊，
        # 再显式复核 superuser（拒绝文案明说，与 web 面的 403 同语义）。
        if action in {"new", "edit"}:
            if not is_superuser(user_id):
                await persona_cmd.finish("人格的新建与编辑仅限 SUPERUSERS 私聊操作。")
            rest = name or ""
            parts = rest.split(None, 1)
            if not parts:
                await persona_cmd.finish(
                    "用法：/persona new <名字> <人格正文>（正文即注入 system prompt 的内容）"
                    " 或 /persona edit <名字> <新正文>"
                )
            pname = parts[0]
            body = parts[1] if len(parts) > 1 else ""
            if len(body) < 10:
                await persona_cmd.finish(
                    "人格正文太短（≥10 字），请把完整人格写进命令里。"
                )
            if len(body) > 20000:
                await persona_cmd.finish("人格正文超过 20000 字上限（与 web 面一致）。")
            exists = manager.get(pname) is not None
            if action == "new" and exists:
                await persona_cmd.finish(
                    f"人格 {pname} 已存在。覆盖请用 /persona edit {pname} <新正文>"
                )
            if action == "edit" and not exists:
                await persona_cmd.finish(
                    f"人格 {pname} 不存在。新建请用 /persona new {pname} <正文>"
                )
            token = secrets.token_hex(8)
            _persona_pending[token] = (
                time.time(),
                {
                    "action": action,
                    "name": pname,
                    "body": body,
                    "by": user_id,
                    "group_id": group_id,
                },
            )
            await persona_cmd.finish(
                f"{action}{'（覆盖已有）' if exists else ''}预览：名字 {pname} · 正文 {len(body)} 字\n"
                f"开头：{body[:80]}\n确认落盘：/persona confirm {token}"
            )

        if action == "confirm":
            if not is_superuser(user_id):
                await persona_cmd.finish("仅限 SUPERUSERS。")
            ent = _persona_pending.pop(rest or "", None)
            if ent is None or time.time() - ent[0] > 300:
                await persona_cmd.finish("确认令牌无效或已过期（5 分钟），请重新发起。")
            _, data = ent
            # M7（REVIEW-63f9444..858afcc）：edit 覆盖前必须留改前备份——
            # 旧实现直接 os.replace 覆盖，手滑后旧人格不可恢复，回执却谎称
            # 「备份见审计记录」（审计里只有 body_len）。与 web 写面同一套
            # 备份语义（唯一名 / 0600 / 每人格滚动保留 5 份），落点同为
            # data/backups/personas/。
            bak_path = None
            if data["action"] == "edit":
                old = manager.get(data["name"])
                if old and old.file and Path(old.file).is_file():
                    bdir = (
                        Path(os.getenv("AGENT_WEB_BACKUP_DIR", "data/backups"))
                        / "personas"
                    )
                    bdir.mkdir(parents=True, exist_ok=True)
                    bak_path = persona_backup_path(bdir, data["name"])
                    atomic_copy_0600(Path(old.file), bak_path)
                    prune_persona_backups(bdir, data["name"])
            try:
                manager.save(data["name"], body=data["body"])
            except Exception as exc:
                await persona_cmd.finish(f"落盘失败：{exc}")
            _record(
                "persona_updated",
                by=f"qq:{data['by']}",
                action=data["action"],
                name=data["name"],
                body_len=len(data["body"]),
                backup=str(bak_path) if bak_path else "",
            )
            tail = (
                f"（改前备份：{bak_path}）" if bak_path else "（新建，无旧内容可备份）"
            )
            await persona_cmd.finish(
                f"人格已{('新建' if data['action'] == 'new' else '更新')}："
                f"{data['name']}{tail}"
            )

        # action == "use"
        persona = manager.get(name) if name else None
        if persona:
            await memory.set_user_persona(user_id, persona.name)
            await persona_cmd.finish(
                f"已切换人格：{persona.name}\n{persona.description or ''}"
            )

        lines = [f"未找到人格：{name or '（空）'}"] + _persona_list_lines(manager)
        await persona_cmd.finish("\n".join(lines))
    except FinishedException:
        raise  # NoneBot 正常终止信号，不视为错误
    except Exception:
        logger.exception("persona cmd failed")
        await persona_cmd.finish("人格命令执行出错，请稍后再试。")


# ============================================================
#  工作区删除二次确认：用户回复「确认删除 XXXX」
# ============================================================
_CONFIRM_PATTERN = re.compile(r"^确认删除\s*([0-9A-Z]{6,})$")


def _confirm_delete_rule(event: MessageEvent) -> bool:
    # 排除 bot 自身消息（评审 L-2）：确认门按 user_id 键控，自身消息虽然当前
    # 找不到待确认项，但明确过滤比依赖下游键控更稳（纵深防御）
    if not _not_self_message(event):
        return False
    # 与 /persona 写命令同为 medium 写动作：显式 superuser 语义、群白名单、
    # 真实级别与 low 禁写均由共享判据收口，不再只依赖旧 is_allowed。
    if not action_allowed(event, MEDIUM, read_only=False):
        return False
    return bool(_CONFIRM_PATTERN.match(str(event.get_message()).strip()))


_confirm_matcher = on_message(rule=_confirm_delete_rule, priority=8, block=True)


@_confirm_matcher.handle()
async def handle_confirm_delete(event: MessageEvent):
    # 与 rule 同一门禁：未授权/非白名单群/low 不得触达确认码消费与删除。
    if not action_allowed(event, MEDIUM, read_only=False):
        await deny(_confirm_matcher, event, DENY_MESSAGE)
    from agentcore.workspace.confirm import get_gate
    from agentcore.workspace.fs import WorkspaceFS

    user_id = str(event.get_user_id())
    m = _CONFIRM_PATTERN.match(str(event.get_message()).strip())
    code = m.group(1) if m else ""
    path = await get_gate().confirm(user_id, code)
    if not path:
        await _confirm_matcher.finish("确认码无效或已过期（删除未执行）。")
    try:
        from agentcore.workspace.utils import workspace_root

        fs = WorkspaceFS(workspace_root())
        result = await fs.delete_abs(path)
    except Exception:
        logger.exception("confirm delete failed")
        result = "删除失败，请稍后重试。"
    await _confirm_matcher.finish(result)
