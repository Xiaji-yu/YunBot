"""``/usage`` 用量报告图：统计表在上，近 7 天趋势折线图在下。

与 ``overview.py`` / ``rank.py`` / ``table.py`` 同一套 WebUI 黑白点阵风格：
纸色底、1px 墨线面板、墨色主线 + 弱灰虚线副线。报告只发一张图，表与两张
折线图共用 ``PAD`` 左右边距、同一套标题字号与 1px 面板边——视觉网格对齐；
折线图固定近 7 天（命令面不做范围切换）。

图的输入就是 ``CostBudget.daily_series(7)`` 的返回值——已经是补齐的逐日
记录，本模块不读账本、不推断日期。无字体 / 绘制失败返回 ``None``，调用方
必须继续发统计表，不能因为图挂了让命令无回复。
"""

from __future__ import annotations

import io
import logging
import math
from collections.abc import Mapping, Sequence
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from agentcore.render.branding import add_brand_bar
from agentcore.render.fonts import ensure_font_probed, font_for
from agentcore.render.fonts import font as _font
from agentcore.render.style import INK, LINE_SOFT, MUTED, PAPER, PAPER_2

logger = logging.getLogger(__name__)

W = 900
PAD = 32
REPORT_WIDTH = W - 2 * PAD
TITLE_H = 22
TITLE_GAP = 14
PANEL_GAP = 16
HEADER_H = 32
PLOT_TOP_OFF = 54
PLOT_H = 150
X_LABEL_H = 32
PANEL_H = PLOT_TOP_OFF + PLOT_H + X_LABEL_H
CONTENT_H = PAD + TITLE_H + TITLE_GAP + PANEL_H * 2 + PANEL_GAP + PAD
REPORT_GAP = 24

TITLE_SIZE = 22
PANEL_TITLE_SIZE = 16
HEADING_LEFT = PAD + 16  # 与表格标题正文的 x 对齐（表格左侧有 4px 色条 + 12px 内边距）
LEGEND_SIZE = 13
AXIS_SIZE = 11
DAY_SIZE = 11

GRID_LINES = 4  # 0 与 4 之间的等分线数量，与 web usageChart 的 k=0..4 一致

# 两条序列的固定语义色：主序列墨色实线，副序列弱灰虚线（web 同款）
SERIES_COLOR = INK
SERIES_ALT_COLOR = MUTED


def usage_axis_max(value: float) -> float:
    """折线图 Y 轴上界：1 / 2 / 2.5 / 5 / 10 × 10^n，最小 4。

    与 ``web.py`` 的 ``usageAxisMax`` 保持同一口径——命令图和网页不应在
    同一份数据上给出不同的纵轴刻度。
    """
    value = _number(value)
    if value <= 0:
        return 4.0
    power = math.pow(10, math.floor(math.log10(value)))
    ratio = value / power
    if ratio <= 1:
        step = 1.0
    elif ratio <= 2:
        step = 2.0
    elif ratio <= 2.5:
        step = 2.5
    elif ratio <= 5:
        step = 5.0
    else:
        step = 10.0
    return max(4.0, step * power)


def usage_axis_text(value: float) -> str:
    """Y 轴刻度文字：1e6 以上用 M，1e3 以上用 k，其余取整。"""
    value = _number(value)
    if value >= 1e6:
        unit = value / 1e6
        return f"{unit:.1f}".rstrip("0").rstrip(".") + "M"
    if value >= 1e3:
        unit = value / 1e3
        return f"{unit:.1f}".rstrip("0").rstrip(".") + "k"
    return str(round(value))


def render_usage_charts_png(
    rows: Sequence[Mapping[str, Any]], *, show_brand: bool = True
) -> bytes | None:
    """把逐日用量渲染成上下两张折线图；无字体/异常返回 None。"""
    if not ensure_font_probed():
        return None
    try:
        return _encode(_render_image(rows, show_brand=show_brand))
    except Exception:
        logger.warning("usage charts render failed", exc_info=True)
        return None


def render_usage_report_png(
    table_png: bytes, rows: Sequence[Mapping[str, Any]]
) -> bytes | None:
    """把统计表与近 7 天趋势图合成一张图：表在上、折线图在下。

    ``/usage`` 只需要发一张图，避免 QQ 端把表和图拆成两条消息。表与图共用
    一条品牌栏，合并失败时退化为只有表（趋势图是附加信息，不能拖垮命令）。
    """
    if not ensure_font_probed():
        return None
    try:
        with Image.open(io.BytesIO(table_png)) as src:
            table_img = src.convert("RGB")
    except Exception:
        logger.warning("usage report: table decode failed", exc_info=True)
        return None

    try:
        chart_img: Image.Image | None = _render_image(rows, show_brand=False)
    except Exception:
        logger.warning("usage report: chart render failed; table only", exc_info=True)
        chart_img = None

    width = max(W, table_img.width)
    table_x = (width - table_img.width) // 2
    height = PAD + table_img.height
    if chart_img is not None:
        height += REPORT_GAP + chart_img.height
    else:
        height += PAD
    out = Image.new("RGB", (width, height), PAPER)
    out.paste(table_img, (table_x, PAD))
    if chart_img is not None:
        out.paste(
            chart_img,
            ((width - chart_img.width) // 2, PAD + table_img.height + REPORT_GAP),
        )
    out = add_brand_bar(out, pad=PAD, right_text="")
    return _encode(out)


def _number(value: Any) -> float:
    """只接受有限数字；bool/字符串/None 一律按 0（账本损坏时不画 NaN）。"""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    out = float(value)
    return out if math.isfinite(out) else 0.0


def _day_label(row: Mapping[str, Any]) -> str:
    text = str(row.get("date") or "")
    return text[5:] if len(text) >= 10 else text


def _values(rows: Sequence[Mapping[str, Any]], key: str) -> list[float]:
    return [max(0.0, _number(row.get(key))) for row in rows]


def _fit(
    draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_w: int
) -> str:
    if max_w <= 0 or draw.textlength(text, font=f) <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + "…", font=f) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo] + "…") if lo > 0 else "…"


def _dashed_line(
    draw: ImageDraw.ImageDraw,
    points: Sequence[tuple[float, float]],
    fill: tuple[int, int, int],
    *,
    width: int = 2,
    dash: float = 7.0,
    gap: float = 5.0,
) -> None:
    """折线版虚线：逐段按 dash/gap 切分（Pillow 没有 stroke-dasharray）。"""
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length <= 0:
            continue
        pos = 0.0
        while pos < length:
            end = min(length, pos + dash)
            draw.line(
                [
                    (x0 + dx * pos / length, y0 + dy * pos / length),
                    (x0 + dx * end / length, y0 + dy * end / length),
                ],
                fill=fill,
                width=width,
            )
            pos += dash + gap


def _draw_legend(
    draw: ImageDraw.ImageDraw,
    right: int,
    y: int,
    items: Sequence[tuple[str, tuple[int, int, int], bool]],
) -> None:
    cursor = right
    for label, color, dashed in reversed(items):
        f = font_for(label, LEGEND_SIZE)
        width = int(draw.textlength(label, font=f))
        draw.text((cursor, y), label, font=f, fill=MUTED, anchor="rm")
        cursor -= width
        line_y = y - 1
        if dashed:
            _dashed_line(
                draw,
                [
                    (cursor - 24, line_y),
                    (cursor - 8, line_y),
                ],
                color,
                width=2,
                dash=4,
                gap=4,
            )
        else:
            draw.line(
                [(cursor - 24, line_y), (cursor - 8, line_y)], fill=color, width=2
            )
        cursor -= 34


def _draw_chart(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    panel_title: str,
    days: Sequence[str],
    series: Sequence[tuple[str, list[float], tuple[int, int, int], bool]],
) -> None:
    x0, y0, x1, y1 = box
    draw.rectangle((x0, y0, x1, y1), outline=INK, width=1)
    draw.line([(x0, y0 + HEADER_H), (x1, y0 + HEADER_H)], fill=LINE_SOFT)

    f_title = _font(PANEL_TITLE_SIZE, bold=True)
    draw.text(
        (x0 + 12, y0 + HEADER_H / 2), panel_title, font=f_title, fill=INK, anchor="lm"
    )
    _draw_legend(
        draw,
        x1 - 12,
        int(y0 + HEADER_H / 2),
        [(label, color, dashed) for label, _, color, dashed in series],
    )

    left, right = x0 + 56, x1 - 18
    top, bottom = y0 + PLOT_TOP_OFF, y0 + PLOT_TOP_OFF + PLOT_H
    peak = max((value for _, values, _, _ in series for value in values), default=0.0)
    axis_max = usage_axis_max(peak)

    f_axis = font_for("0123456789.kM", AXIS_SIZE)
    for k in range(GRID_LINES + 1):
        gy = top + PLOT_H * k / GRID_LINES
        draw.line(
            [(left, gy), (right, gy)], fill=PAPER_2 if k == GRID_LINES else LINE_SOFT
        )
        draw.text(
            (left - 8, gy),
            usage_axis_text(axis_max * (1 - k / GRID_LINES)),
            font=f_axis,
            fill=MUTED,
            anchor="rm",
        )

    n = len(days)
    if n:
        for index, day in enumerate(days):
            f_day = font_for(day, DAY_SIZE)
            if n == 1:
                px = (left + right) / 2
            else:
                px = left + (right - left) * index / (n - 1)
            if index == 0:
                anchor = "la"
            elif index == n - 1:
                anchor = "ra"
            else:
                anchor = "ma"
            draw.text(
                (px, bottom + 8),
                _fit(draw, day, f_day, 48),
                font=f_day,
                fill=MUTED,
                anchor=anchor,
            )

    if peak <= 0:
        f_empty = font_for("暂无用量", AXIS_SIZE + 1)
        draw.text(
            ((left + right) / 2, (top + bottom) / 2),
            "暂无用量",
            font=f_empty,
            fill=MUTED,
            anchor="mm",
        )
        return

    for _, values, color, dashed in series:
        points: list[tuple[float, float]] = []
        for index, value in enumerate(values):
            px = (
                (left + right) / 2
                if n == 1
                else left + (right - left) * index / max(1, n - 1)
            )
            py = bottom - PLOT_H * (value / axis_max)
            points.append((px, py))
        if len(points) >= 2:
            if dashed:
                _dashed_line(draw, points, color)
            else:
                draw.line(points, fill=color, width=2, joint="curve")
        for px, py in points:
            draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=color)


def _render_image(
    rows: Sequence[Mapping[str, Any]], *, show_brand: bool = True
) -> Image.Image:
    days = [_day_label(row) for row in rows]
    token_series = [
        ("对话 token", _values(rows, "total"), SERIES_COLOR, False),
        ("embedding token", _values(rows, "embedding_tokens"), SERIES_ALT_COLOR, True),
    ]
    request_series = [
        ("对话请求", _values(rows, "chat_requests"), SERIES_COLOR, False),
        ("embedding 请求", _values(rows, "embedding_requests"), SERIES_ALT_COLOR, True),
    ]

    img = Image.new("RGB", (W, CONTENT_H), PAPER)
    draw = ImageDraw.Draw(img)

    f_title = _font(TITLE_SIZE)
    draw.rectangle(
        [PAD, PAD + 3, PAD + 4, PAD + 3 + TITLE_SIZE], fill=INK
    )  # 与统计表标题条同款
    draw.text((HEADING_LEFT, PAD), "用量趋势", font=f_title, fill=INK, anchor="la")
    note = f"近 {len(rows)} 天"
    if days:
        note += f" · {days[0]} ~ {days[-1]}"
    f_note = font_for(note, 13)
    draw.text(
        (W - PAD, PAD + TITLE_H / 2),
        _fit(draw, note, f_note, 360),
        font=f_note,
        fill=MUTED,
        anchor="rm",
    )

    first_top = PAD + TITLE_H + TITLE_GAP
    _draw_chart(
        draw,
        (PAD, first_top, W - PAD, first_top + PANEL_H),
        "TOKEN 用量",
        days,
        token_series,
    )
    second_top = first_top + PANEL_H + PANEL_GAP
    _draw_chart(
        draw,
        (PAD, second_top, W - PAD, second_top + PANEL_H),
        "请求数",
        days,
        request_series,
    )

    if show_brand:
        img = add_brand_bar(img, pad=PAD, right_text="")
    return img


def _encode(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
