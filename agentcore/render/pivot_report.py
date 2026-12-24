"""数据透视报告 PNG：透视表 + 可选图表面板，固定 900px 宽。"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass

from PIL import Image, ImageDraw

from agentcore.pivot import PivotResult
from agentcore.render.branding import add_brand_bar
from agentcore.render.charts import render_chart_panel
from agentcore.render.fonts import ensure_font_probed, font_for
from agentcore.render.style import MUTED, PAPER, font_scale, scale_px
from agentcore.render.table import render_table_png

logger = logging.getLogger(__name__)

REPORT_WIDTH = 900
PAD = 32
CONTENT_WIDTH = REPORT_WIDTH - 2 * PAD
MAX_HEIGHT = 4000
MAX_PNG_BYTES = 5 * 1024 * 1024
REPORT_GAP = 24


@dataclass(frozen=True)
class PivotRenderResult:
    png: bytes | None = None
    width: int = 0
    height: int = 0
    reason: str = ""


def render_pivot_report(
    result: PivotResult,
    *,
    show_brand: bool = True,
) -> PivotRenderResult:
    """绘制透视报告；失败返回 reason（无字体 / 超尺寸 / 绘制异常）。"""
    if not ensure_font_probed():
        return PivotRenderResult(reason="no_font")
    try:
        table_md = result.to_markdown_table(include_title=True)
        table_png = render_table_png(
            table_md,
            show_brand=False,
            max_width=CONTENT_WIDTH,
            min_width=CONTENT_WIDTH,
        )
        if not table_png:
            return PivotRenderResult(reason="no_font")
        with Image.open(io.BytesIO(table_png)) as opened:
            table_img = opened.convert("RGB")
        chart_img: Image.Image | None = None
        if result.chart_type in ("line", "bar", "pie"):
            chart_img = render_chart_panel(result, CONTENT_WIDTH)

        scale = font_scale()
        note_h = scale_px(22, scale) if result.notes else 0
        content_height = PAD + table_img.height
        if note_h:
            content_height += note_h
        if chart_img is not None:
            content_height += REPORT_GAP + chart_img.height
        content_height += PAD
        total_height = content_height + (40 if show_brand else 0)
        if total_height > MAX_HEIGHT:
            return PivotRenderResult(reason="too_large")

        content = Image.new("RGB", (REPORT_WIDTH, content_height), PAPER)
        y = PAD
        content.paste(table_img, (PAD, y))
        y += table_img.height
        if note_h:
            draw = ImageDraw.Draw(content)
            note_text = " ".join(result.notes)
            note_size = scale_px(12, scale)
            note_font = font_for(note_text, note_size)
            draw.text(
                (PAD, y + note_h // 2),
                note_text,
                font=note_font,
                fill=MUTED,
                anchor="lm",
            )
            y += note_h
        if chart_img is not None:
            y += REPORT_GAP
            content.paste(chart_img, (PAD, y))
        output = add_brand_bar(content, pad=PAD) if show_brand else content
        if output.height > MAX_HEIGHT:
            return PivotRenderResult(reason="too_large")
        buf = io.BytesIO()
        output.save(buf, format="PNG")
        png = buf.getvalue()
        if len(png) > MAX_PNG_BYTES:
            return PivotRenderResult(reason="too_large")
        return PivotRenderResult(
            png=png,
            width=output.width,
            height=output.height,
        )
    except Exception as exc:  # noqa: BLE001 - 渲染失败必须降级而不是打断投递
        logger.warning("pivot report render failed: %s", type(exc).__name__)
        return PivotRenderResult(reason="render_error")
