"""模型与路由用量统计命令。"""

from __future__ import annotations

import asyncio
import base64

from nonebot.adapters.onebot.v11 import MessageEvent

from agentcore.boolenv import env_bool
from agentcore.workspace.utils import is_superuser

from .acl import deny, is_allowed
from .admin_common import _not_self_message, logger
from .command_levels import LOW, on_command

# ============================================================
#  用量统计：/usage → MD 表格 → PNG 图片
# ============================================================
# L2（REVIEW-6ec3f7c..a36ea1d）：本命令原先漏了 rule=_not_self_message，
# 是 1632b72 新增时对 5be6ec5 的 L-2 纵深防御的回退（其余 10 个 on_command 都有）。
usage_cmd = on_command(
    "usage",
    aliases={"用量"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=LOW,
    read_only=True,
)


def _render_usage_table(budget, *, include_routes: bool = True) -> str:
    """渲染用量统计 MD 表格（今日 + 历史总 + 按路由 + 按模型）。

    ``include_routes=False`` 时省略"按路由"明细——路由键形如 ``private:<QQ号>``，
    只有管理员适合看到（见 L25 与调用点的注释）。

    L20（REVIEW-6ec3f7c..a36ea1d）：``today()`` 的明细桶**值**没有 isinstance 守卫
    （``total()`` 有），账本被手工编辑/损坏时会以 ``int`` 透出，下面的排序立刻
    ``TypeError``。这里统一用 :func:`_breakdown_rows` 做「只看结构合法的项」。
    """
    today = budget.today()
    total = budget.total()
    lines = [
        f"# 用量统计（{today['date']}）",
        "",
        "| 指标 | 今日 | 历史总 |",
        "|---|---|---|",
        f"| 对话 token | {today['total']:,} | {total['total']:,} |",
        f"| 输入 token | {today['prompt']:,} | {total['prompt']:,} |",
        f"| 输出 token | {today['completion']:,} | {total['completion']:,} |",
        f"| embedding token | {today['embedding_tokens']:,} | {total['embedding_tokens']:,} |",
        f"| 对话请求 | {today['chat_requests']:,} | {total['chat_requests']:,} |",
        f"| embedding 请求 | {today['embedding_requests']:,} | {total['embedding_requests']:,} |",
    ]
    if today.get("cache_reported_requests"):
        hit_rate = (
            f"{today.get('cache_read_tokens', 0) / today['cache_input_tokens']:.1%}"
            if today.get("cache_input_tokens")
            else "0.0%"
        )
        lines.append(f"| 缓存命中率 | {hit_rate} | — |")
    if include_routes and today["by_route"]:
        lines += [
            "",
            "## 今日按路由",
            "",
            "| 路由 | 请求 | 输入 | 输出 |",
            "|---|---|---|---|",
        ]
        for route, item in _breakdown_rows(today["by_route"]):
            lines.append(
                f"| {_mask_route(route)} | {item['requests']} | "
                f"{item['prompt']:,} | {item['completion']:,} |"
            )
    if today["by_model"]:
        lines += [
            "",
            "## 今日按模型",
            "",
            "| 模型 | 请求 | 输入 | 输出 |",
            "|---|---|---|---|",
        ]
        for model, item in _breakdown_rows(today["by_model"]):
            lines.append(
                f"| {model} | {item['requests']} | {item['prompt']:,} | {item['completion']:,} |"
            )
    cost = budget.estimate_cost()
    if cost is not None:
        lines += ["", f"今日估算成本：≈ {cost:.4f} 元（单价见 AGENT_PRICE_*）"]
    return "\n".join(lines)


def _breakdown_rows(bucket: dict | None) -> list[tuple[str, dict]]:
    """把明细桶整理成 ``[(key, {requests, prompt, completion})]``，按请求数降序。

    对**值**做 ``isinstance(item, dict)`` 过滤并补齐缺失的数字字段——账本损坏
    （``"group:1": 5``）时只跳过该项，而不是让整个 ``/usage`` 抛 TypeError（L20）。
    """
    if not isinstance(bucket, dict):
        return []
    rows: list[tuple[str, dict]] = []
    for key, item in bucket.items():
        if not isinstance(item, dict):
            logger.warning("/usage: 账本明细项结构异常，已跳过 %r=%r", key, item)
            continue
        rows.append(
            (
                str(key),
                {
                    "requests": item.get("requests", 0)
                    if isinstance(item.get("requests", 0), int)
                    else 0,
                    "prompt": item.get("prompt", 0)
                    if isinstance(item.get("prompt", 0), int)
                    else 0,
                    "completion": item.get("completion", 0)
                    if isinstance(item.get("completion", 0), int)
                    else 0,
                },
            )
        )
    return sorted(rows, key=lambda kv: -kv[1]["requests"])


def _mask_route(route: str) -> str:
    """路由键脱敏：``private:123456789`` → ``private:1********9``；群路由原样保留。

    L25（REVIEW-6ec3f7c..a36ea1d）：``/usage`` 只过 ``is_allowed``，而它对群消息
    **只判群号**——白名单群任意成员都能看到当天所有**私聊用户的 QQ 号**。``/status``
    同一道门却只输出聚合值。群号本就在群成员可见范围内，无需遮蔽。
    """
    prefix, _, ident = route.partition(":")
    if prefix != "private" or not ident:
        return route
    return f"{prefix}:{ident[0]}***{ident[-1]}"


@usage_cmd.handle()
async def handle_usage(event: MessageEvent):
    if not is_allowed(event):
        await deny(usage_cmd, event, "无权限")
    from nonebot.adapters.onebot.v11 import MessageSegment

    from agentcore.budget import get_budget
    from agentcore.render.table import render_table_png
    from agentcore.render.usage_charts import REPORT_WIDTH, render_usage_report_png

    # M3（REVIEW-6ec3f7c..a36ea1d）：渲染是同步 CPU（Pillow），必须卸载到线程；
    # 且整个"取账本 → 渲染"都要包异常隔离——旧实现任一抛错都冒泡出 handler，
    # 用户什么都收不到（对照 handle_status 与 outbound 的表格分支都包了）。
    admin_view = is_superuser(str(event.get_user_id()))
    show_routes = admin_view and env_bool("AGENT_USAGE_SHOW_ROUTES", True)
    try:
        budget = get_budget()
        table = _render_usage_table(budget, include_routes=show_routes)
    except Exception:
        logger.exception("/usage: 读取账本失败")
        await usage_cmd.finish("读取用量账本失败，请稍后再试。")
    if admin_view and not show_routes:
        # 管理员主动关闭明细时不附管理员专属提示。
        table += "\n\n（按路由明细已在 Web 设置中隐藏）"
    elif not admin_view:
        # L25：非管理员不显示按路由明细（含他人 QQ 号）
        table += "\n\n（按路由明细仅管理员可见）"
    try:
        # 宽度与趋势图对齐；品牌栏由合并函数统一加，避免上下两条品牌栏。
        png = await asyncio.to_thread(
            render_table_png,
            table,
            show_brand=False,
            max_width=REPORT_WIDTH,
            min_width=REPORT_WIDTH,
        )
    except Exception:
        logger.exception("/usage: 表格渲染异常，降级为纯文本")
        png = None
    if png is None:
        await usage_cmd.finish(table[:1500])  # 渲染失败回退文本

    # 趋势图是附加信息：绘制失败只发统计表，命令不能因图挂掉。
    report_png = None
    try:
        report_png = await asyncio.to_thread(
            render_usage_report_png, png, budget.daily_series(7)
        )
    except Exception:
        logger.exception("/usage: 用量趋势图渲染异常，只发统计表")
    if report_png is None:
        report_png = png

    await usage_cmd.finish(
        MessageSegment.image(f"base64://{base64.b64encode(report_png).decode('ascii')}")
    )
