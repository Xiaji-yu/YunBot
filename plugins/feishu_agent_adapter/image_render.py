"""飞书图片渲染 skill：复用 agentcore 绘制，发送走飞书 outbound。

与 QQ 侧共用同一组 skill 名称与 schema，通过 ``merge_platforms`` 保留各平台
独立 handler；渲染并发闸门、超时、图片大小上限与降级纪律保持一致。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from agentcore.pivot import PivotError, build_pivot
from agentcore.render.gate import MAX_PNG_BYTES, render_with_gate
from agentcore.render.pivot_report import PivotRenderResult, render_pivot_report
from agentcore.render.text_card import (
    MAX_TEXT_CHARS_HARD,
    render_text_card_png,
)
from agentcore.skills.registry import SkillRegistry

from . import outbound
from .outbound_queue import OutboundQueue, OutboundQueueFull

logger = logging.getLogger(__name__)

RENDER_TIMEOUT_S = 10
MAX_TITLE_CHARS = 100
MAX_FALLBACK_CHARS = 2000

_IMAGE_OK = "IMAGE_OK:"
_IMAGE_UNCERTAIN = "IMAGE_UNCERTAIN:"
_IMAGE_REJECTED = "IMAGE_REJECTED:"

_REASON_TEXT = {
    "empty": "内容为空",
    "no_font": "没有可用的中文字体",
    "too_long": "内容过长",
    "too_large": "图片高度超限",
    "render_error": "渲染异常",
}


def _text_fallback(reason: str, text: str) -> str:
    preview = text[:2000]
    suffix = "\n... (内容过长，已截断)" if len(text) > 2000 else ""
    return f"[图片渲染失败：{reason}，返回文本内容]\n{preview}{suffix}"


def _pivot_text_fallback(reason: str, table: str, notes: str = "") -> str:
    notes_block = f"\n{' '.join(notes)}" if notes else ""
    suffix = "\n... (内容过长，已截断)"
    limit = max(0, MAX_FALLBACK_CHARS - len(notes_block) - len(suffix))
    preview = table[:limit] + (suffix if len(table) > limit else "")
    return f"[数据透视表图片渲染失败：{reason}，返回文本表格]\n{preview}{notes_block}"


async def _send(
    channel_getter: Callable[[], Any],
    *,
    user_id: str,
    group_id: str | None,
    png: bytes,
    fallback_text: str,
    outbound_queue: OutboundQueue | None = None,
) -> str:
    try:
        channel = channel_getter()
    except Exception:
        logger.exception("飞书图片渲染取得 channel 失败")
        return fallback_text
    if channel is None:
        return fallback_text
    try:
        if outbound_queue is None:
            outcome = await outbound.send_image(
                channel,
                user_id=user_id,
                group_id=group_id,
                image=png,
            )
        else:
            from .handler import chat_key

            outcome = await outbound_queue.submit(
                chat_key(user_id, group_id),
                lambda: outbound.send_image(
                    channel,
                    user_id=user_id,
                    group_id=group_id,
                    image=png,
                ),
            )
    except OutboundQueueFull:
        logger.warning("飞书图片出站队列已满/关闭，跳过发送")
        return f"{_IMAGE_REJECTED} 出站队列已满或已关闭，图片未发送（不重发）"
    except Exception:
        # 出站边界之外的未知异常同样不能假定未发送。
        logger.exception("飞书图片发送结果不确定（不重发）")
        return f"{_IMAGE_UNCERTAIN} 图片发送结果未确认（不重发）"
    if outcome.sent:
        return f"{_IMAGE_OK} 图片已发送（{len(png)} bytes）"
    if outcome.uncertain:
        return f"{_IMAGE_UNCERTAIN} 图片发送结果未确认（不重发）：{outcome.detail}"
    return fallback_text


async def _render_text(
    content: str,
    title: str,
    *,
    user_id: str,
    group_id: str | None,
    channel_getter: Callable[[], Any],
    outbound_queue: OutboundQueue | None = None,
) -> str:
    text = (content or "").strip()
    if not text:
        return "Error: missing content"
    if len(text) > MAX_TEXT_CHARS_HARD:
        return (
            f"Error: 内容 {len(text)} 字，超过渲染上限 {MAX_TEXT_CHARS_HARD} 字；"
            "请先摘要，或分 2–3 段发送。"
        )
    title = (title or "").strip()
    title_note = ""
    if len(title) > MAX_TITLE_CHARS:
        title_note = f"（标题超 {MAX_TITLE_CHARS} 字已截断）"
        title = title[:MAX_TITLE_CHARS]

    try:
        result = await render_with_gate(
            lambda: render_text_card_png(text, title),
            timeout_s=RENDER_TIMEOUT_S,
        )
    except TimeoutError:
        logger.error("飞书文字卡片渲染超时（%ss，%d 字）", RENDER_TIMEOUT_S, len(text))
        return _text_fallback("渲染超时", text)
    except Exception:
        logger.exception("飞书文字卡片渲染异常")
        return _text_fallback("渲染异常", text)

    if result.png is None:
        return _text_fallback(
            _REASON_TEXT.get(result.reason, result.reason or "未知原因"), text
        )
    if len(result.png) > MAX_PNG_BYTES:
        logger.warning("飞书文字卡片图片过大：%d bytes", len(result.png))
        return _text_fallback("图片过大", text)

    fallback = _text_fallback("发送失败", text)
    sent = await _send(
        channel_getter,
        user_id=user_id,
        group_id=group_id,
        png=result.png,
        fallback_text=fallback,
        outbound_queue=outbound_queue,
    )
    if sent.startswith(_IMAGE_OK):
        logger.info(
            "飞书文字卡片已发送：chat=%s chars=%d png=%d bytes truncated=%s",
            f"group:{group_id}" if group_id else f"private:{user_id}",
            result.chars,
            len(result.png),
            result.truncated,
        )
        if title_note:
            sent += title_note
    return sent


async def _render_pivot(
    *,
    columns: Any,
    rows: Any,
    row_fields: Any,
    values: Any,
    column_field: Any,
    title: str,
    chart_type: Any,
    user_id: str,
    group_id: str | None,
    channel_getter: Callable[[], Any],
    outbound_queue: OutboundQueue | None = None,
) -> str:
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
        rendered = await render_with_gate(
            lambda: render_pivot_report(result),
            timeout_s=RENDER_TIMEOUT_S,
        )
    except TimeoutError:
        logger.error("飞书数据透视表渲染超时（%ss）", RENDER_TIMEOUT_S)
        return _pivot_text_fallback(
            "渲染超时", result.to_markdown_table(include_title=True), result.notes
        )
    except Exception:
        logger.exception("飞书数据透视表渲染异常")
        return _pivot_text_fallback(
            "渲染异常", result.to_markdown_table(include_title=True), result.notes
        )

    reason = ""
    if not isinstance(rendered, PivotRenderResult) or rendered.png is None:
        reason = rendered.reason if isinstance(rendered, PivotRenderResult) else ""
    else:
        if len(rendered.png) > MAX_PNG_BYTES:
            reason = "too_large"
        else:
            fallback = _pivot_text_fallback(
                "发送失败", result.to_markdown_table(include_title=True), result.notes
            )
            sent = await _send(
                channel_getter,
                user_id=user_id,
                group_id=group_id,
                png=rendered.png,
                fallback_text=fallback,
                outbound_queue=outbound_queue,
            )
            if sent.startswith(_IMAGE_OK):
                logger.info(
                    "飞书数据透视表已发送：chat=%s rows=%d series=%d png=%d bytes",
                    f"group:{group_id}" if group_id else f"private:{user_id}",
                    len(result.row_labels),
                    len(result.series),
                    len(rendered.png),
                )
            return sent
    reason = _REASON_TEXT.get(reason, reason or "未知原因")
    return _pivot_text_fallback(
        reason, result.to_markdown_table(include_title=True), result.notes
    )


def register_feishu_image_skills(
    registry: SkillRegistry,
    channel_getter: Callable[[], Any],
    outbound_queue: OutboundQueue | None = None,
) -> None:
    """注册飞书侧文字卡片与数据透视表图片 skill。"""

    @registry.register(
        "render_text_image",
        "当用户要求把文字、歌词、长文、文章、清单、数据对比渲染成图片/长图/卡片，"
        "或说「渲染成图片发我」「做成图」时，必须调用此 skill。"
        "只做文字/长文/表格卡片，不绘制折线图、柱状图、饼图或数据透视表；"
        "结构化数据汇总、分组透视和图表请用 render_pivot_image。"
        "数据对比请优先用标准 Markdown 表格：表头后必须另起一行 | --- | --- | 分隔行，"
        "例如 | 项目 | 数值 |\\n| --- | --- |\\n| 攻击 | 100 |；渲染器会自动按列对齐。"
        "也兼容用连续空格分隔的纯文本表格。"
        "content 放要渲染的完整文字（最多 12000 字，超出会被拒绝，应先摘要或分段）；"
        "title 放可选标题（如歌名、文章名）。图片会直接发到当前会话。",
        {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "要渲染成图片的完整文字，保留换行",
                },
                "title": {
                    "type": "string",
                    "description": "可选标题（如歌曲名、文章标题），超 100 字自动截断",
                    "maxLength": 100,
                },
            },
            "required": ["content"],
        },
        permission="public",
        platforms=frozenset({"feishu"}),
        merge_platforms=True,
        group_member_allowed=True,
    )
    async def render_text_image_skill(
        content: str = "",
        title: str = "",
        user_id: str = "",
        group_id: str = "",
    ) -> str:
        if not user_id:
            return "Error: missing user_id"
        return await _render_text(
            content,
            title,
            user_id=user_id,
            group_id=group_id or None,
            channel_getter=channel_getter,
            outbound_queue=outbound_queue,
        )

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
                            "field": {"type": "string", "description": "要聚合的列名"},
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
        platforms=frozenset({"feishu"}),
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
    ) -> str:
        if not user_id:
            return "Error: missing user_id"
        return await _render_pivot(
            columns=columns,
            rows=rows,
            row_fields=row_fields,
            values=values,
            column_field=column_field,
            title=title,
            chart_type=chart_type,
            user_id=user_id,
            group_id=group_id or None,
            channel_getter=channel_getter,
            outbound_queue=outbound_queue,
        )
