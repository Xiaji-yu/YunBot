"""通用管理命令：重置、帮助、状态与双因素验证码。"""

from __future__ import annotations

import asyncio
import os

from nonebot.adapters.onebot.v11 import MessageEvent

from agentcore import totp
from agentcore.boolenv import env_bool
from agentcore.workspace.utils import is_superuser

from . import _get_driver, help_menu, web_twofa
from .acl import deny, is_allowed
from .admin_common import _not_self_message, logger
from .command_levels import LOW, MEDIUM, on_command
from .web_state import clear_login_lockouts

reset = on_command(
    "reset",
    aliases={"重置"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


@reset.handle()
async def handle_reset(event: MessageEvent):
    if not is_allowed(event):
        await deny(reset, event, "无权限")
    # L25：清会话历史属变更类操作，与 /kb 变更类命令同一标准（仅 superuser）
    if not is_superuser(str(event.get_user_id())):
        await reset.finish("只有管理员能重置会话。")
    user_id = str(event.get_user_id())
    # L3（REVIEW-de09478..workdir）：OneBot 事件模型 extra="allow"，私聊也带
    # group_id 属性（值 None）——hasattr 判定会把 "None" 字符串当群号，/reset
    # 静默清错会话。与 acl.is_allowed 同口径：用 `is not None`。
    group_id = (
        str(event.group_id) if getattr(event, "group_id", None) is not None else None
    )
    session_id = None
    try:
        driver = _get_driver()
        memory = getattr(driver, "_agent_memory", None)
        if memory is not None:
            session_id = await memory.resolve_session(user_id, group_id)
            # 存储层同时清消息与滚动摘要；保留 session 身份和按会话作用域保存的 facts。
            await memory.reset_session(session_id)
    except Exception:
        logger.exception("reset session failed")
    await reset.finish(f"会话已重置（session={session_id}）")


twofa_cmd = on_command(
    "2fa",
    aliases={"验证码", "2fa码"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
    private_only=True,
)


@twofa_cmd.handle()
async def handle_2fa(event: MessageEvent):
    """web 写面 2FA：superuser 私聊获取滚动码，或用 on/off 开启/关闭登录 2FA。

    与两段确认叠加：challenge（HMAC 绑定操作）防篡改/重放，TOTP 码是门禁
    （证明持有者刚从 bot 拿到码）——web token 泄漏后，攻击者还得能私聊 bot。
    """
    if not is_superuser(str(event.get_user_id())):
        await twofa_cmd.finish("只有管理员能管理 2FA。")
    # REVIEW-1b16fa7..9c2d3c1 M1：admin 响应器 priority=5 独立于群聊唤醒词
    # 纪律——群聊触发会把滚动码发进群（叠加 2FA 爆破面），只许私聊。
    if event.get_session_id().split("_", 1)[0] == "group":
        await twofa_cmd.finish("2FA 管理只通过私聊：请私聊 bot 发 /2fa。")

    parts = event.get_plaintext().strip().split()
    action = parts[1].lower() if len(parts) > 1 else ""
    if action == "on":
        web_twofa.set_enabled(True)
        logger.info("web 2fa enabled by %s", event.get_user_id())
        await twofa_cmd.finish("web 写操作 2FA 已开启。")
    if action == "off":
        web_twofa.set_enabled(False)
        logger.info("web 2fa disabled by %s", event.get_user_id())
        await twofa_cmd.finish(
            "web 写操作 2FA 已关闭；写面登录不再要求验证码，"
            "可随时私聊发 /2fa on 重新开启。"
        )
    if action:
        await twofa_cmd.finish(
            "用法：/2fa 获取验证码；/2fa on 开启 2FA；/2fa off 关闭 2FA。"
        )

    secret = totp.load_or_create_secret()
    code = totp.current_code(secret)
    status = "已开启" if web_twofa.is_enabled() else "已关闭（发 /2fa on 开启）"
    await twofa_cmd.finish(
        f"web 写操作验证码：{code}\n（5 分钟内有效，请在网页确认框填入）\n"
        f"2FA 状态：{status}"
    )


webunlock_cmd = on_command(
    "webunlock",
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


@webunlock_cmd.handle()
async def handle_webunlock(event: MessageEvent):
    """消息通道解除 Web 登录失败锁定（清除所有源 IP 的失败计数）。"""
    if not is_superuser(str(event.get_user_id())):
        await webunlock_cmd.finish("只有管理员能解锁 web 登录。")
    cleared = clear_login_lockouts()
    if cleared:
        await webunlock_cmd.finish(
            f"web 登录锁定已解除（已清除 {cleared} 个 IP 的失败记录）。"
        )
    await webunlock_cmd.finish("web 登录当前没有失败锁定记录。")


help_cmd = on_command(
    "help",
    aliases={"aihelp", "agenthelp", "帮助"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=LOW,
    read_only=True,
)


_HELP_TEXT = help_menu.render_text()


@help_cmd.handle()
async def handle_help(event: MessageEvent):
    # M7（REVIEW-de09478..workdir）：帮助菜单此前是唯一没有 ACL 门的命令——
    # 非白名单群/被拉黑用户发「帮助」也获回复（含 Pillow 渲染），还向未授权者
    # 描述了全部管理指令面。与其他 11 个 on_command 对齐。
    if not is_allowed(event):
        await deny(help_cmd, event, "无权限")
    # 图片与文本都按当前身份生成：不可用命令只显示名称与统一文案，不展示
    # 参数、风险或其它受限能力详情。
    sections = help_menu.sections_for(event)
    text = help_menu.render_text(event)
    # 图片菜单：Pillow 渲染失败 / 未开启时自动退回文本。
    # M3（REVIEW-6ec3f7c..a36ea1d）：这是"同步 Pillow 留在 async handler 里"的
    # 第三处（另两处是 outbound 表格与 /usage）。固定尺寸卡片实测 85–107ms，
    # 量级不大但同样会独占事件循环，故一并卸载。
    try:
        from .help_render import render_help_image

        png = await asyncio.to_thread(
            render_help_image, sections, help_menu.CONTEXT_FOOTER
        )
    except Exception:
        logger.exception("help menu render failed")
        png = None
    if png:
        from nonebot.adapters.onebot.v11 import MessageSegment

        await help_cmd.finish(MessageSegment.image(png))
    await help_cmd.finish(text)


status = on_command(
    "status",
    aliases={"状态"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=LOW,
    read_only=True,
)


def _build_status_lines() -> list[str]:
    """P2-7：/status 反映真实运行状态，而非硬编码文案。"""
    driver = _get_driver()
    memory = getattr(driver, "_agent_memory", None)
    engine = getattr(driver, "_agent_engine", None)
    pm = getattr(driver, "_agent_persona_manager", None)

    backend = type(memory).__name__ if memory is not None else "未初始化"
    # 模型行取自觉出时的客户端（运行态切主后它就是准信）；拿不到才回落 env
    try:
        from agentcore.skills.registry import get_shared_llm_client

        st = get_shared_llm_client().model_status()
        model = f"{st.get('active') or '未知'}（{st.get('line') or 'primary'}）"
    except Exception:
        model = os.getenv("LLM_MODEL", "step-1-flash")
    if engine is not None and getattr(engine, "skills", None) is not None:
        skill_count = len(engine.skills.skills)
    else:
        skill_count = 0

    lines = [
        "YunBot 运行状态：",
        f"记忆后端：{backend}",
        f"模型：{model}",
        f"已装 skill：{skill_count} 个",
    ]
    try:
        from agentcore.budget import get_budget

        b = get_budget()
        day = b.today()
        line = (
            f"今日 LLM 用量：{day['total']:,} tokens（对话 {day['chat_requests']} 次）"
        )
        if b.daily_tokens > 0:
            line += f" / 预算 {b.daily_tokens:,}（{'硬闸' if b.enforce else '软'}）"
        cost = b.estimate_cost()
        if cost is not None:
            line += f" ≈ {cost:.2f} 元"
        lines.append(line)
        # L13/L5：embedding 用量此前只落盘、无展示出口，成本估算也只看 chat
        if day["embedding_requests"]:
            lines.append(
                f"今日 embedding 用量：{day['embedding_tokens']:,} tokens"
                f"（{day['embedding_requests']} 次，不计入对话预算）"
            )
    except Exception:
        logger.warning("status: 预算信息读取失败", exc_info=True)
    if pm is not None:
        try:
            default = pm.default()
            lines.append(f"默认人格：{default.name if default else '（无）'}")
        except Exception:
            lines.append("默认人格：（读取失败）")
    scheduler = getattr(driver, "_agent_scheduler", None)
    if env_bool("AGENT_USAGE_SHOW_CRON", True) and scheduler is not None:
        try:
            job_ids = [str(j.get("id")) for j in scheduler.jobs()]
        except Exception:
            job_ids = []
        lines.append(f"定时任务：{len(job_ids)} 个（{', '.join(job_ids) or '无'}）")
    return lines


@status.handle()
async def handle_status(event: MessageEvent):
    if not is_allowed(event):
        await deny(status, event, "无权限")
    await status.finish("\n".join(_build_status_lines()))
