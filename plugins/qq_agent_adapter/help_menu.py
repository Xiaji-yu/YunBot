"""帮助菜单的**单一事实源**：纯文本（admin._HELP_TEXT）与图片（help_render
的 _SECTIONS）都从这里生成。

为什么单独抽模块：历史上文本菜单与图片菜单各写一份，结果图片菜单漏过一整批
命令（/词云、/发言榜、/memory、/2fa…），用户问「词云怎么调用」而帮助里根本
没有——两处菜单漂移是必然的。现在只有这一份数据，两边的渲染都读它，并且
`tests/test_help_menu.py` 用 AST 扫全部 `on_command` 注册面，新命令不进菜单
直接红。

行格式 = (命令, 说明)。命令写用户实际可输入的形式。注意 NoneBot 的命令
匹配是 ``command_start + 命令名`` 的前缀 Trie（默认 ``command_start={"/"}``），
**所有命令都必须带 `/``——包括 `/词云`、`/发言榜`。曾为群统计挂过免前缀
on_message 入口（群里直接打「词云」），2026-10-26 按用户要求撤掉，命令面统一。
"""

from __future__ import annotations

from .command_levels import command_allowed, registered_commands

FOOTER = "QQ 命令管理权限仅 SUPERUSERS；白名单群普通成员仅可用 low 只读命令 · 图片渲染失败会自动退回文本帮助"
CONTEXT_FOOTER = "白名单群普通成员仅可用 low 只读命令；不可用命令不展示详情"

# 帮助按**命令性质**分区：管理/高风险命令集中在管理节。普通群成员在白名单
# 群内仅能用 low 只读命令；历史上有 /2fa、/cron、/openclaw 按「web 登录 /
# 定时」场景混在「常用」里，照着菜单打只会被拒，菜单等于误导。
# tests/test_help_menu.py 锁死「管理节命令集合 == ADMIN_ONLY」且别处不得出现。
ADMIN_SECTION = "管理（管理员）"
ADMIN_ONLY = frozenset(
    {
        "/2fa",
        "/webunlock",
        "/cron",
        "/openclaw",
        "/push",
        "/nudge",
        "/growth",
        "/model",
        "/tts",
        "/reboot",
        "/reset",
        "/update",
        "/export",
        "/skill",
    }
)

# 以紧凑写法整族列出的命令族：用户实际输入带前缀（如「skill info」），菜单为
# 可读性写成「/skill  skill catalog / info / install / list / uninstall」。
# tests/test_help_menu.py 的守卫按「前缀 + 子命令词都出现」判定覆盖，其余命令
# 仍逐名严格匹配——避免为满足字符串匹配把菜单写成 skillcatalog / skillinfo /
# … 这种难读形态。
COMPACT_FAMILIES: dict[str, tuple[str, ...]] = {
    "skill": ("catalog", "info", "install", "list", "uninstall", "rm"),
}

# (节标题, [(命令, 说明), ...])
SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "对话",
        (
            ("群聊", "@我 或以唤醒词开头；引用消息 + @我 可带图提问"),
            ("私聊", "直接发消息"),
        ),
    ),
    (
        "群聊统计",
        (
            ("/词云", "本群高频词云图（需开启 AGENT_GROUP_STATS）"),
            ("/发言榜", "群友发言榜；加「本周」出进行中的周"),
            ("群评", "直接说「点评我一下」，出个人周报卡"),
        ),
    ),
    (
        "常用",
        (
            ("/help", "本菜单（「帮助」/ /aihelp 同效）"),
            ("/status", "运行状态与今日 LLM 用量"),
            ("/usage", "今日用量明细表"),
            ("/memory", "查看 / 删除自己的长期记忆"),
            ("/persona", "查看与切换人格"),
        ),
    ),
    (
        "技能与知识库",
        (
            ("/skills", "查看可用技能"),
            ("/skill catalog", "可安装技能目录"),
            ("/kb", "search 语义检索（/kb help 看全部子命令）"),
        ),
    ),
    (
        "提醒与娱乐",
        (("点歌 / 放歌", "直接说「点歌 海阔天空」（需开启点歌）"),),
    ),
    (
        ADMIN_SECTION,
        (
            ("/2fa", "web 登录验证码与 2FA 开关（私聊；on/off，5 分钟有效）"),
            ("/webunlock", "解除 web 登录失败锁定（清除全部 IP 失败计数）"),
            (
                "/cron",
                "定时任务管理（superuser 私聊/白名单群；list/add/del/on/off/run）",
            ),
            (
                "/openclaw",
                "OpenClaw 工作区导入（superuser 私聊/白名单群；import <目录>）",
            ),
            ("/push", "管理定时内容推送"),
            ("/nudge", "管理主动联系"),
            ("/growth", "管理人格成长层"),
            ("/model", "切换模型"),
            ("/tts", "语音合成开关与概率（on/off/0–100；温度 N 同义）"),
            ("/reboot", "重启 bot"),
            ("/reset", "重置当前会话（清自己的历史）"),
            ("/export", "导出当前会话为 Markdown 文件"),
            ("/update", "更新代码并重启（失败自动回滚；/update status 查看）"),
            (
                "/skill",
                "管理员私聊：<URL> 安装 SKILL.md / <名称> 改范围 / rm 卸载；"
                "skill info / install / list / uninstall",
            ),
        ),
    ),
)


_COMMAND_KEYS = {
    "/词云": "词云",
    "/发言榜": "发言榜",
    "/help": "help",
    "/status": "status",
    "/usage": "usage",
    "/memory": "memory",
    "/persona": "persona",
    "/skills": "skills",
    "/skill catalog": "skillcatalog",
    "/kb": "kb",
    "/2fa": "2fa",
    "/webunlock": "webunlock",
    "/cron": "cron",
    "/openclaw": "openclaw",
    "/push": "push",
    "/nudge": "nudge",
    "/growth": "growth",
    "/model": "model",
    "/tts": "tts",
    "/reboot": "reboot",
    "/reset": "reset",
    "/export": "export",
    "/update": "update",
    "/skill": "skill",
}


def sections_for(event=None):
    """按当前身份过滤菜单；无 event 时保留完整内部事实源。"""
    if event is None:
        return SECTIONS
    registry = registered_commands()
    sections = []
    for head, rows in SECTIONS:
        rendered = []
        for cmd, desc in rows:
            key = _COMMAND_KEYS.get(cmd)
            if key is None:
                rendered.append((cmd, desc))
                continue
            spec = registry.get(key)
            available = spec is not None and command_allowed(event, spec)
            rendered.append(
                (
                    f"[{'可用' if available else '不可用'}] {cmd}",
                    desc if available else "当前身份不可用",
                )
            )
        sections.append(("管理" if head == ADMIN_SECTION else head, tuple(rendered)))
    return tuple(sections)


def render_text(event=None) -> str:
    """纯文本菜单：图片关闭/渲染失败时的回落，也是测试锚点。"""
    lines: list[str] = ["指令菜单（所有命令都带 / 前缀）："]
    for head, rows in sections_for(event):
        lines.append(f"【{head}】")
        lines.extend(f"{cmd}  {desc}" for cmd, desc in rows)
    lines.append(FOOTER if event is None else CONTEXT_FOOTER)
    return "\n".join(lines)
