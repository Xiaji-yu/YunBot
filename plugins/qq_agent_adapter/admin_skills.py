"""技能管理命令。"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

from nonebot.adapters.onebot.v11 import MessageEvent

from agentcore.skills.catalog import CATALOG
from agentcore.skills.installer import SkillInstaller
from agentcore.skills.market import download_skill, parse_skill_cmd
from agentcore.workspace.utils import is_superuser

from .acl import deny, is_allowed
from .admin_common import _live_registry, _not_self_message, _skill_arg, logger
from .command_levels import HIGH, LOW, MEDIUM, on_command

DEFAULT_SKILLS_DIR = Path("data/skills")

skills_cmd = on_command(
    "skills",
    aliases={"技能列表", "可用技能"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=LOW,
    read_only=True,
)


@skills_cmd.handle()
async def handle_skills(event: MessageEvent):
    if not is_allowed(event):
        await deny(skills_cmd, event, "无权限")

    user_id = str(event.get_user_id())
    group_id = (
        str(event.group_id) if getattr(event, "group_id", None) is not None else None
    )

    lines = ["可用 skill："]
    reg = _live_registry()
    # M3（REVIEW-de09478..workdir）：非 superuser 只列自己可用的名字——全量
    # 名单（含 ✅/❌）会把 log_tail/db_query/run_shell/proc_kill 等隐藏技能名
    # 确定性枚举给白名单群任意成员，registry 层「unknown 同文案、无探测口」
    # 的 P0 收口在这里被原样绕开。公开技能本就在其 schema 里可见，列出无妨。
    if is_superuser(user_id):
        for name in sorted(reg.skills):
            allowed = reg.is_allowed(name, user_id, group_id)
            lines.append(f"- {name}: {'✅' if allowed else '❌'}")
    else:
        for name in sorted(reg.skills):
            if reg.is_allowed(name, user_id, group_id):
                lines.append(f"- {name}")

    await skills_cmd.finish("\n".join(lines))


market_cmd = on_command(
    "skill",
    aliases={"技能管理"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=HIGH,
    read_only=False,
    private_only=True,
)


@market_cmd.handle()
async def handle_market(event: MessageEvent):
    """第三方 SKILL.md 一键安装/卸载/范围管理：仅超级管理员私聊。"""
    if not is_allowed(event):
        await deny(market_cmd, event, "无权限")
    if not is_superuser(str(event.get_user_id())):
        await market_cmd.finish("只有管理员能管理技能。")
    if getattr(event, "group_id", None) is not None:
        await market_cmd.finish("技能管理只支持超级管理员私聊。")
    try:
        action, target, permission, group = parse_skill_cmd(str(event.get_message()))
    except ValueError as exc:
        await market_cmd.finish(str(exc))
        return

    installer = _get_installer(event)
    registry = _live_registry()
    if action == "install":
        try:
            manifest = await download_skill(target, installer.skills_dir)
            # URL 本身不是 skill 名；必须在解析后按名称查重，否则远端可以用
            # 同名 prompt 静默覆盖本地技能（包括管理员已经审过的内容）。
            if (
                installer.get(manifest.name) is not None
                or manifest.name in registry.skills
            ):
                await market_cmd.finish(
                    f"skill 已存在：{manifest.name}；拒绝覆盖。"
                    "如需更新请先卸载，或用 /skill <名称> 修改范围。"
                )
                return
            manifest = replace(
                manifest, permission=permission or "private", guest=bool(group)
            )
            registry.install(manifest)
            try:
                installer.install(manifest)
            except Exception:
                registry.uninstall(manifest.name)
                raise
        except Exception as exc:
            logger.exception("third-party skill install failed")
            await market_cmd.finish(f"安装失败：{exc}")
            return
        scope = "public" if manifest.permission == "public" else "private"
        where = "私聊与群聊" if manifest.guest else "仅私聊"
        await market_cmd.finish(
            f"已安装 skill：{manifest.name}\n描述：{manifest.description}\n"
            f"当前范围：{scope}，{where}"
        )
        return

    if not target or target == "installed":
        await market_cmd.finish("未找到该 skill。")
        return
    manifest = installer.get(target)
    if manifest is None or manifest.type != "prompt":
        await market_cmd.finish(f"未找到可管理的 prompt skill：{target}")
        return
    if action == "rm":
        installer.uninstall(target)
        registry.uninstall(target)
        await market_cmd.finish(f"已卸载 skill：{target}")
        return

    if permission is None and group is None:
        scope = "public" if manifest.permission == "public" else "private"
        where = "私聊与群聊" if manifest.guest else "仅私聊"
        await market_cmd.finish(
            f"{target} 当前范围：{scope}，{where}\n未指定权限参数，未做修改。"
        )
        return
    updated = replace(
        manifest,
        permission=permission or manifest.permission,
        guest=bool(group) if group is not None else manifest.guest,
    )
    try:
        registry.install(updated)
        try:
            installer.install(updated)
        except Exception:
            registry.install(manifest)
            raise
    except Exception as exc:
        logger.exception("third-party skill scope update failed")
        await market_cmd.finish(f"修改失败：{exc}")
        return
    scope = "public" if updated.permission == "public" else "private"
    where = "私聊与群聊" if updated.guest else "仅私聊"
    await market_cmd.finish(f"已更新 {target} 范围：{scope}，{where}")


catalog_cmd = on_command(
    "skillcatalog",
    aliases={"skill catalog", "技能目录"},
    # 高于 /skill 市场入口，保留既有 /skill catalog 子命令语义。
    priority=6,
    block=True,
    rule=_not_self_message,
    min_level=LOW,
    read_only=True,
)


@catalog_cmd.handle()
async def handle_catalog(event: MessageEvent):
    if not is_allowed(event):
        await deny(catalog_cmd, event, "无权限")
    if not CATALOG:
        await catalog_cmd.finish("技能目录为空。")
    lines = ["可安装 skill："]
    for name, manifest in CATALOG.items():
        lines.append(f"- {name}: {manifest.description} ({manifest.type})")
    await catalog_cmd.finish("\n".join(lines))


install_cmd = on_command(
    "skillinstall",
    aliases={"skill install", "安装技能"},
    priority=6,
    block=True,
    rule=_not_self_message,
    min_level=HIGH,
    read_only=False,
)


@install_cmd.handle()
async def handle_install(event: MessageEvent):
    if not is_allowed(event):
        await deny(install_cmd, event, "无权限")
    # L25：安装/卸载是全局变更，仅 superuser（对齐 /kb 变更类命令）
    if not is_superuser(str(event.get_user_id())):
        await install_cmd.finish("只有管理员能安装技能。")

    name = _skill_arg(str(event.get_message()), {"skill", "install", "安装技能"})
    if not name:
        await install_cmd.finish("用法：/skill install <name>")
        return

    manifest = CATALOG.get(name)
    if not manifest:
        await install_cmd.finish(
            f"未找到 skill: {name}\n用 /skill catalog 查看可安装列表。"
        )
        return
    if manifest.type == "tool":
        # tool 型技能由内置代码注册（带真 handler）；从目录安装只会产出
        # 无 handler 的空 prompt 桩并覆盖同名内置工具（历史缺陷，已收口）
        await install_cmd.finish(f"{name} 是内置工具，无需安装（直接对话即可使用）。")
        return

    installer = _get_installer(event)
    if installer.get(name):
        await install_cmd.finish(f"skill 已安装：{name}")
        return

    installer.install(manifest)
    _live_registry().install(manifest)
    await install_cmd.finish(
        f"已安装 skill：{name}\n类型：{manifest.type}\n描述：{manifest.description}"
    )


uninstall_cmd = on_command(
    "skilluninstall",
    aliases={"skill uninstall", "卸载技能"},
    priority=6,
    block=True,
    rule=_not_self_message,
    min_level=HIGH,
    read_only=False,
)


@uninstall_cmd.handle()
async def handle_uninstall(event: MessageEvent):
    if not is_allowed(event):
        await deny(uninstall_cmd, event, "无权限")
    # L25：安装/卸载是全局变更，仅 superuser（对齐 /kb 变更类命令）
    if not is_superuser(str(event.get_user_id())):
        await uninstall_cmd.finish("只有管理员能卸载技能。")

    name = _skill_arg(str(event.get_message()), {"skill", "uninstall", "卸载技能"})
    if not name:
        await uninstall_cmd.finish("用法：/skill uninstall <name>")
        return

    installer = _get_installer(event)
    if not installer.uninstall(name):
        await uninstall_cmd.finish(f"skill 未安装：{name}")
        return
    _live_registry().uninstall(name)
    await uninstall_cmd.finish(f"已卸载 skill：{name}")


info_cmd = on_command(
    "skillinfo",
    aliases={"skill info", "技能信息"},
    priority=6,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=True,
)


@info_cmd.handle()
async def handle_info(event: MessageEvent):
    if not is_allowed(event):
        await deny(info_cmd, event, "无权限")
    # M3（REVIEW-de09478..workdir）：manifest 的 permission 串只回 superuser——
    # 同 /skills 的隐藏名单问题，且 install/uninstall 早已同门。
    if not is_superuser(str(event.get_user_id())):
        await info_cmd.finish("只有管理员能查看技能详情。")

    name = _skill_arg(str(event.get_message()), {"skill", "info"})
    if not name:
        await info_cmd.finish("用法：/skill info <name>")
        return

    installer = _get_installer(event)
    manifest = installer.get(name)
    if not manifest:
        await info_cmd.finish(f"skill 未安装：{name}")
        return

    lines = [
        f"名称：{manifest.name}",
        f"类型：{manifest.type}",
        f"权限：{manifest.permission}",
        f"描述：{manifest.description}",
    ]
    if manifest.parameters:
        lines.append("参数：")
        for p in manifest.parameters:
            lines.append(f"- {p.get('name')}: {p.get('description', '')}")
    await info_cmd.finish("\n".join(lines))


def _get_installer(event: MessageEvent) -> SkillInstaller:
    skills_dir = Path(os.getenv("AGENT_SKILLS_DIR", DEFAULT_SKILLS_DIR))
    return SkillInstaller(skills_dir=skills_dir)


list_cmd = on_command(
    "skilllist",
    aliases={"skill list", "已装技能"},
    priority=6,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=True,
)


@list_cmd.handle()
async def handle_list(event: MessageEvent):
    if not is_allowed(event):
        await deny(list_cmd, event, "无权限")
    # 与 install/uninstall/info 同门（M3：manifest 权限串只回 superuser）
    if not is_superuser(str(event.get_user_id())):
        await list_cmd.finish("只有管理员能查看已安装技能列表。")

    installer = _get_installer(event)
    manifests = sorted(installer.list_manifests(), key=lambda m: m.name)
    # 代码型介质（F1）没有 install 命令：文件系统即管理界面，这里只能列文件名，
    # 并明示「重启后生效」（无热重载是 v1 明确非目标）
    py_files = sorted(p.name for p in installer.skills_dir.glob("*.py"))
    if not manifests and not py_files:
        await list_cmd.finish(f"{installer.skills_dir} 下没有已安装的 skill。")
        return

    lines = [f"已安装 skill（目录 {installer.skills_dir}）："]
    if manifests:
        lines.append("— prompt 型（*.yaml，即时生效）—")
        for m in manifests:
            lines.append(f"- {m.name}: {m.description}")
    if py_files:
        lines.append("— 代码型（*.py，重启后生效）—")
        for name in py_files:
            lines.append(f"- {name}")
    await list_cmd.finish("\n".join(lines))
