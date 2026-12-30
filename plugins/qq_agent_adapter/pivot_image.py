"""数据透视表图片 skill：原始表格 → 分组聚合 → 透视表/图表 PNG。

分层：
- ``agentcore/pivot.py``：纯数据校验与聚合，不依赖 Pillow / NoneBot；
- ``agentcore/render/pivot_report.py``：纯 Pillow 绘制，固定 900px 宽；
- 本模块：public skill 注册、线程+超时门控、发送/降级纪律。

发送复用 ``image_delivery.py``：多目标只渲染一次、撤销目标跳过、结果未知
（``IMAGE_UNCERTAIN:``）绝不重发。日志只记规模与结果，不记录原始单元格内容。
"""

from __future__ import annotations

import logging
from typing import Any

from agentcore.pivot import PivotError, PivotResult, build_pivot
from agentcore.skills.registry import SkillRegistry

from . import image_delivery as _delivery
from .image_delivery import deliver_image, first_bot, parse_delivery_targets
from .outbound import MODE_TEXT_IMAGE, OutboundThrottle

IMAGE_SEND_OK_PREFIX = _delivery.IMAGE_SEND_OK_PREFIX
IMAGE_SEND_UNCERTAIN_PREFIX = _delivery.IMAGE_SEND_UNCERTAIN_PREFIX
IMAGE_SEND_PARTIAL_PREFIX = _delivery.IMAGE_SEND_PARTIAL_PREFIX
IMAGE_SEND_FAILED_PREFIX = _delivery.IMAGE_SEND_FAILED_PREFIX
MAX_PNG_BYTES = _delivery.MAX_PNG_BYTES
RENDER_SEMAPHORE = _delivery.RENDER_SEMAPHORE

logger = logging.getLogger(__name__)


def render_pivot_report(*args, **kwargs):
    from agentcore.render.pivot_report import render_pivot_report as _render

    return _render(*args, **kwargs)


RENDER_TIMEOUT_S = 10
MAX_FALLBACK_CHARS = 2000

_REASON_TEXT = {
    "no_font": "没有可用的中文字体",
    "too_large": "图片尺寸或大小超限",
    "render_error": "渲染异常",
}


def _pivot_text_fallback(reason: str, result: PivotResult) -> str:
    """降级为可读 Markdown 表格；限制总长度，避免把超长内容塞回聊天。"""
    body = result.to_markdown_table(include_title=True)
    notes_block = f"\n{' '.join(result.notes)}" if result.notes else ""
    suffix = "\n... (内容过长，已截断)"
    table_limit = max(0, MAX_FALLBACK_CHARS - len(notes_block) - len(suffix))
    truncated = len(body) > table_limit
    table_preview = body[:table_limit] + (suffix if truncated else "")
    return (
        f"[数据透视表图片渲染失败：{reason}，返回文本表格]\n"
        f"{table_preview}{notes_block}"
    )


async def send_pivot_image(
    user_id: str,
    *,
    columns: Any,
    rows: Any,
    row_fields: Any,
    values: Any,
    column_field: Any = None,
    title: str = "",
    chart_type: Any = None,
    group_id: str | None = None,
    bot=None,
    throttle: OutboundThrottle | None = None,
    targets: list[str] | None = None,
) -> str:
    """校验、聚合、渲染并发送透视报告。

    返回 ``IMAGE_OK:`` / ``IMAGE_UNCERTAIN:`` / 文本降级 / ``Error:``。
    """
    parsed_targets, target_error = parse_delivery_targets(targets)
    if target_error:
        return target_error
    try:
        result = build_pivot(
            title=title,
            columns=columns,
            rows=rows,
            row_fields=row_fields,
            column_field=column_field,
            values=values,
            chart_type=chart_type,
        )
    except PivotError as exc:
        return f"Error: {exc}"

    try:
        rendered = await _delivery.render_with_gate(
            lambda: render_pivot_report(result),
            timeout_s=RENDER_TIMEOUT_S,
            semaphore=RENDER_SEMAPHORE,
        )
    except TimeoutError:
        logger.error(
            "数据透视表渲染超时（%ss，%d 行分组，%d 系列）",
            RENDER_TIMEOUT_S,
            len(result.row_labels),
            len(result.series),
        )
        return _pivot_text_fallback("渲染超时", result)
    except Exception as exc:
        logger.error("数据透视表渲染异常：%s", type(exc).__name__)
        return _pivot_text_fallback("渲染异常", result)

    from agentcore.render.pivot_report import PivotRenderResult

    if not isinstance(rendered, PivotRenderResult) or rendered.png is None:
        reason_key = rendered.reason if isinstance(rendered, PivotRenderResult) else ""
        reason = _REASON_TEXT.get(reason_key, reason_key or "未知原因")
        logger.warning("数据透视表渲染失败：%s", reason_key or "unknown")
        return _pivot_text_fallback(reason, result)

    png = rendered.png
    if len(png) > MAX_PNG_BYTES:
        logger.warning(
            "数据透视表图片过大：%d bytes（上限 %d），降级文本",
            len(png),
            MAX_PNG_BYTES,
        )
        return _pivot_text_fallback("图片过大", result)

    if bot is None:
        bot = _first_bot()
    if bot is None:
        return _pivot_text_fallback("没有已连接的 bot", result)

    note = "".join(result.notes)
    sent = await deliver_image(
        bot,
        png,
        user_id=user_id,
        group_id=group_id,
        parsed_targets=parsed_targets,
        throttle=throttle,
        mode=MODE_TEXT_IMAGE,
        label="数据透视表",
        note=note,
        fallback_text=_pivot_text_fallback("发送失败", result),
    )
    if parsed_targets is None and sent.startswith(IMAGE_SEND_OK_PREFIX):
        logger.info(
            "数据透视表已发送：chat=%s rows=%d series=%d chart=%s png=%d bytes",
            f"group:{group_id}" if group_id else f"private:{user_id}",
            len(result.row_labels),
            len(result.series),
            result.chart_type or "table",
            len(png),
        )
    return sent


def _first_bot():
    return first_bot()


def register_pivot_image_skill(registry: SkillRegistry) -> None:
    """注册数据透视表图片 skill（public，允许白名单群内普通群员使用）。"""

    @registry.register(
        "render_pivot_image",
        "当用户要求对原始表格数据做分组汇总、数据透视表、交叉表，"
        "或要求根据表格数据画折线图、柱状图、饼图时，必须调用此 skill。"
        "输入原始 rows，由本 skill 按 row_fields/column_field/values 完成分组聚合，"
        "输出一张包含透视表和可选图表的 PNG；chart_type 省略时只输出表格。"
        "只做结构化数据透视和图表，不处理纯文字/长文/普通文字卡片"
        "（纯文字卡片请用 render_text_image）。数值必须来自用户提供或工具获取的数据，"
        "不得编造；rows 每行长度必须与 columns 一致，单元格为字符串、数字或 null。"
        "图片会直接发到当前会话；标题超 100 字会截断并标注。",
        {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "可选标题；超 100 字自动截断并标注",
                    "maxLength": 100,
                },
                "columns": {
                    "type": "array",
                    "description": "原始表格列名（1–12 个，不可重复）",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 12,
                },
                "rows": {
                    "type": "array",
                    "description": "原始数据行（1–200 行），每行长度等于 columns",
                    "items": {
                        "type": "array",
                        "items": {
                            "anyOf": [
                                {"type": "string"},
                                {"type": "number"},
                                {"type": "null"},
                            ]
                        },
                    },
                    "minItems": 1,
                    "maxItems": 200,
                },
                "row_fields": {
                    "type": "array",
                    "description": "行维度字段（1–2 个，必须是 columns 中的列名）",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 2,
                },
                "column_field": {
                    "type": "string",
                    "description": "可选交叉列字段（0–1 个，不能与 row_fields 重复）；存在时 values 只能有 1 个指标",
                },
                "values": {
                    "type": "array",
                    "description": "聚合指标（1–3 个）",
                    "items": {
                        "type": "object",
                        "properties": {
                            "field": {
                                "type": "string",
                                "description": "要聚合的列名",
                            },
                            "agg": {
                                "type": "string",
                                "enum": ["sum", "avg", "count", "min", "max"],
                                "description": "聚合方式",
                            },
                            "label": {
                                "type": "string",
                                "description": "可选显示名，默认 field(agg)",
                                "maxLength": 40,
                            },
                        },
                        "required": ["field", "agg"],
                    },
                    "minItems": 1,
                    "maxItems": 3,
                },
                "chart_type": {
                    "type": "string",
                    "enum": ["line", "bar", "pie"],
                    "description": "可选图表类型：line 折线图、bar 柱状图、pie 饼图；省略只输出表格",
                },
            },
            "required": ["columns", "rows", "row_fields", "values"],
        },
        permission="public",
        platforms=frozenset({"qq"}),
        merge_platforms=True,
        group_member_allowed=True,
    )
    async def render_pivot_image_skill(
        columns: list | None = None,
        rows: list | None = None,
        row_fields: list | None = None,
        values: list | None = None,
        column_field: str | None = None,
        title: str = "",
        chart_type: str | None = None,
        user_id: str = "",
        group_id: str = "",
        delivery_user_id: str = "",
        delivery_group_id: str = "",
        delivery_targets: list[str] | None = None,
    ) -> str:
        if not user_id:
            return "Error: missing user_id"
        if delivery_targets is not None:
            return await send_pivot_image(
                user_id,
                columns=columns,
                rows=rows,
                row_fields=row_fields,
                column_field=column_field,
                values=values,
                title=title,
                chart_type=chart_type,
                targets=delivery_targets,
            )
        if delivery_user_id or delivery_group_id:
            user_id, group_id = delivery_user_id, delivery_group_id
        return await send_pivot_image(
            user_id,
            columns=columns,
            rows=rows,
            row_fields=row_fields,
            column_field=column_field,
            values=values,
            title=title,
            chart_type=chart_type,
            group_id=group_id or None,
        )
