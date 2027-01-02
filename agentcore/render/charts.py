"""透视报告图表面板：折线图 / 柱状图 / 饼图（纯 Pillow，黑白灰风格）。

输入是 ``agentcore.pivot.PivotResult``，不做任何数据计算、不读环境数据、
不依赖 NoneBot。宽度固定，图例自动换行；缺失值在折线图中断线、在柱状图
中不画柱。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from agentcore.pivot import PivotResult, format_axis_number, format_number
from agentcore.render.fonts import font_for
from agentcore.render.style import (
    INK,
    INK_SOFT,
    LINE_SOFT,
    MUTED,
    PAPER,
    PAPER_2,
    font_scale,
    hatch,
    scale_px,
)

PANEL_HEADER_H = 32
PANEL_PAD = 16
PLOT_H = 172
X_LABEL_H = 34

Color = tuple[int, int, int]


@dataclass(frozen=True)
class _LineStyle:
    color: Color
    dashed: bool
    marker: str


@dataclass(frozen=True)
class _BarStyle:
    fill: Color
    hatched: bool


@dataclass(frozen=True)
class _LegendEntry:
    label: str
    x: int
    y: int
    width: int
    font: ImageFont.FreeTypeFont


_LINE_STYLES = (
    _LineStyle(INK, False, "circle"),
    _LineStyle(MUTED, True, "square"),
    _LineStyle(INK_SOFT, False, "diamond"),
    _LineStyle((0x5A, 0x58, 0x54), True, "triangle"),
    _LineStyle((0x7A, 0x77, 0x72), False, "cross"),
    _LineStyle((0xAD, 0xAB, 0xA5), True, "circle"),
)

_BAR_STYLES = (
    _BarStyle(INK, False),
    _BarStyle(MUTED, False),
    _BarStyle(PAPER_2, True),
    _BarStyle((0x6B, 0x69, 0x64), False),
    _BarStyle((0xC5, 0xC3, 0xBD), False),
    _BarStyle((0x55, 0x53, 0x4F), True),
)

_PIE_FILLS = (
    INK,
    (0xDC, 0xDA, 0xD4),
    INK_SOFT,
    (0xB7, 0xB5, 0xAF),
    MUTED,
    (0x68, 0x66, 0x62),
    (0xA5, 0xA3, 0x9D),
    PAPER_2,
)


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> str:
    if max_width <= 0:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    if draw.textlength("…", font=font) > max_width:
        return ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + "…", font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def _nice_step(raw: float) -> float:
    if raw <= 0:
        return 1.0
    exponent = math.floor(math.log10(raw))
    magnitude = 10.0**exponent
    fraction = raw / magnitude
    if fraction <= 1.0:
        nice = 1.0
    elif fraction <= 2.0:
        nice = 2.0
    elif fraction <= 2.5:
        nice = 2.5
    elif fraction <= 5.0:
        nice = 5.0
    else:
        nice = 10.0
    return nice * magnitude


def _nice_bounds(lo: float, hi: float) -> tuple[float, float, float]:
    if hi <= lo:
        hi = lo + 1.0
    step = _nice_step((hi - lo) / 4.0)
    nice_lo = math.floor(lo / step + 1e-10) * step
    nice_hi = math.ceil(hi / step - 1e-10) * step
    if nice_hi <= nice_lo:
        nice_hi = nice_lo + step
    return nice_lo, nice_hi, step


def _draw_panel_base(
    width: int,
    height: int,
    title: str,
    *,
    scale: float,
) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    header_h = scale_px(PANEL_HEADER_H, scale)
    img = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(img)
    draw.rectangle(
        [1, 1, width - 2, header_h - 1],
        fill=PAPER_2,
    )
    draw.line([(0, header_h), (width, header_h)], fill=LINE_SOFT, width=1)
    title_font = font_for(title, scale_px(15, scale), bold=True)
    draw.text(
        (scale_px(PANEL_PAD, scale), header_h / 2),
        title,
        font=title_font,
        fill=INK,
        anchor="lm",
    )
    draw.rectangle([0, 0, width - 1, height - 1], outline=INK, width=1)
    return img, draw, header_h


def _layout_legend(
    draw: ImageDraw.ImageDraw,
    names: list[str],
    x0: int,
    y0: int,
    max_width: int,
    *,
    scale: float,
) -> tuple[list[_LegendEntry], int]:
    size = scale_px(12, scale)
    swatch_w = scale_px(22, scale)
    swatch_gap = scale_px(6, scale)
    item_gap = scale_px(16, scale)
    row_h = scale_px(22, scale)
    label_max = scale_px(150, scale)
    entries: list[_LegendEntry] = []
    cx = x0
    cy = y0
    for name in names:
        font = font_for(name, size)
        label = _fit_text(draw, name, font, label_max)
        width = swatch_w + swatch_gap + int(draw.textlength(label, font=font))
        if cx > x0 and cx + width > x0 + max_width:
            cx = x0
            cy += row_h
        entries.append(
            _LegendEntry(
                label=label,
                x=cx,
                y=cy,
                width=width,
                font=font,
            )
        )
        cx += width + item_gap
    rows = ((cy - y0) // row_h + 1) if entries else 0
    return entries, rows * row_h


def _draw_legend(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    entries: list[_LegendEntry],
    styles: list[tuple[Color, bool]],
    *,
    scale: float,
) -> None:
    swatch_w = scale_px(22, scale)
    swatch_h = scale_px(8, scale)
    swatch_gap = scale_px(6, scale)
    row_h = scale_px(22, scale)
    for index, entry in enumerate(entries):
        color, dashed = styles[index % len(styles)]
        cy = entry.y + row_h // 2
        x0 = entry.x
        x1 = x0 + swatch_w
        if dashed:
            _draw_dashed_line(
                draw,
                (x0, cy),
                (x1, cy),
                fill=color,
                width=max(1, scale_px(2, scale)),
                dash=max(3, scale_px(5, scale)),
                gap=max(2, scale_px(3, scale)),
            )
        else:
            draw.rectangle(
                [x0, cy - swatch_h // 2, x1, cy + swatch_h // 2],
                fill=color,
            )
        draw.text(
            (x1 + swatch_gap, cy),
            entry.label,
            font=entry.font,
            fill=INK,
            anchor="lm",
        )
    # 让未使用变量检查安静：img 留给未来纹理图例，这里不需要。
    del img


def _draw_dashed_line(
    draw: ImageDraw.ImageDraw,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    fill: Color,
    width: int,
    dash: float,
    gap: float,
) -> None:
    x0, y0 = start
    x1, y1 = end
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    if length <= 0:
        return
    ux = dx / length
    uy = dy / length
    pos = 0.0
    while pos < length:
        seg_end = min(pos + dash, length)
        draw.line(
            [
                (x0 + ux * pos, y0 + uy * pos),
                (x0 + ux * seg_end, y0 + uy * seg_end),
            ],
            fill=fill,
            width=width,
        )
        pos += dash + gap


def _draw_marker(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    marker: str,
    color: Color,
    *,
    scale: float,
) -> None:
    r = max(2, scale_px(3, scale))
    if marker == "circle":
        draw.ellipse(
            [cx - r, cy - r, cx + r, cy + r],
            fill=PAPER,
            outline=color,
            width=1,
        )
    elif marker == "square":
        draw.rectangle(
            [cx - r, cy - r, cx + r, cy + r],
            fill=PAPER,
            outline=color,
            width=1,
        )
    elif marker == "diamond":
        draw.polygon(
            [(cx, cy - r - 1), (cx + r + 1, cy), (cx, cy + r + 1), (cx - r - 1, cy)],
            fill=PAPER,
            outline=color,
        )
    elif marker == "triangle":
        draw.polygon(
            [(cx, cy - r - 1), (cx + r + 1, cy + r), (cx - r - 1, cy + r)],
            fill=PAPER,
            outline=color,
        )
    else:
        draw.line([(cx - r, cy - r), (cx + r, cy + r)], fill=color, width=1)
        draw.line([(cx - r, cy + r), (cx + r, cy - r)], fill=color, width=1)


def _draw_cartesian(
    result: PivotResult,
    width: int,
    *,
    scale: float,
    chart_type: str,
) -> Image.Image:
    series_names = [series.name for series in result.series]
    probe_img = Image.new("RGB", (width, 4), PAPER)
    probe_draw = ImageDraw.Draw(probe_img)
    header_guess = scale_px(PANEL_HEADER_H, scale)
    legend_x0 = scale_px(PANEL_PAD, scale)
    legend_y0 = header_guess + scale_px(10, scale)
    scratch_entries, legend_h = _layout_legend(
        probe_draw,
        series_names,
        legend_x0,
        legend_y0,
        width - 2 * legend_x0,
        scale=scale,
    )
    del scratch_entries
    plot_top = header_guess + scale_px(12, scale) + legend_h + scale_px(8, scale)
    plot_h = scale_px(PLOT_H, scale)
    x_label_h = scale_px(X_LABEL_H, scale)
    height = plot_top + plot_h + x_label_h + scale_px(10, scale)
    panel_title = "折线图" if chart_type == "line" else "柱状图"
    img, draw, header_h = _draw_panel_base(width, height, panel_title, scale=scale)

    legend_entries, _ = _layout_legend(
        draw,
        series_names,
        legend_x0,
        header_h + scale_px(10, scale),
        width - 2 * legend_x0,
        scale=scale,
    )
    legend_styles = (
        [(style.color, style.dashed) for style in _LINE_STYLES]
        if chart_type == "line"
        else [
            (style.fill if not style.hatched else PAPER_2, False)
            for style in _BAR_STYLES
        ]
    )
    _draw_legend(img, draw, legend_entries, legend_styles, scale=scale)

    left = scale_px(PANEL_PAD, scale) + scale_px(58, scale)
    right = width - scale_px(PANEL_PAD, scale) - scale_px(6, scale)
    plot_w = max(1, right - left)
    plot_bottom = plot_top + plot_h

    values = [
        value
        for series in result.series
        for value in series.values
        if value is not None
    ]
    if values:
        lo_raw = min(0.0, min(float(value) for value in values))
        hi_raw = max(0.0, max(float(value) for value in values))
    else:
        lo_raw, hi_raw = 0.0, 4.0
    if lo_raw == 0.0 and hi_raw == 0.0:
        lo_raw, hi_raw = 0.0, 4.0
    nice_lo, nice_hi, step = _nice_bounds(lo_raw, hi_raw)
    tick_count = int(round((nice_hi - nice_lo) / step)) + 1
    tick_count = max(2, min(tick_count, 12))

    def y_pos(value: float) -> float:
        ratio = (value - nice_lo) / (nice_hi - nice_lo)
        return plot_bottom - ratio * plot_h

    tick_font_size = scale_px(11, scale)
    # L5：刻度文本右对齐到绘图区左缘，超长时按左侧预留宽度截断，
    # 避免越出画布被裁掉（format_axis_number 已扩到 B/T 短格式）。
    tick_avail = left - scale_px(8, scale) - scale_px(PANEL_PAD, scale)
    for index in range(tick_count):
        tick_value = nice_lo + index * step
        y = y_pos(tick_value)
        is_zero = abs(tick_value) < 1e-12
        draw.line(
            [(left, y), (right, y)],
            fill=INK_SOFT if is_zero else LINE_SOFT,
            width=1,
        )
        label = format_axis_number(tick_value)
        tick_font = font_for(label, tick_font_size)
        tick_text = _fit_text(draw, label, tick_font, tick_avail)
        if tick_text:
            draw.text(
                (left - scale_px(8, scale), y),
                tick_text,
                font=tick_font,
                fill=MUTED,
                anchor="rm",
            )

    n = len(result.row_labels)
    x_size = scale_px(11, scale)
    point_xs: list[float] = []
    if chart_type == "line":
        if n == 1:
            point_xs = [left + plot_w / 2]
        else:
            point_xs = [left + plot_w * index / (n - 1) for index in range(n)]
        for s_index, series in enumerate(result.series):
            style = _LINE_STYLES[s_index % len(_LINE_STYLES)]
            line_width = max(1, scale_px(2, scale))
            for index in range(n):
                value = series.values[index] if index < len(series.values) else None
                if value is None:
                    continue
                if index > 0:
                    prev = (
                        series.values[index - 1]
                        if index - 1 < len(series.values)
                        else None
                    )
                    if prev is not None:
                        start = (point_xs[index - 1], y_pos(float(prev)))
                        end = (point_xs[index], y_pos(float(value)))
                        if style.dashed:
                            _draw_dashed_line(
                                draw,
                                start,
                                end,
                                fill=style.color,
                                width=line_width,
                                dash=max(4, scale_px(6, scale)),
                                gap=max(2, scale_px(4, scale)),
                            )
                        else:
                            draw.line([start, end], fill=style.color, width=line_width)
            for index, value in enumerate(series.values):
                if value is None or index >= n:
                    continue
                _draw_marker(
                    draw,
                    point_xs[index],
                    y_pos(float(value)),
                    style.marker,
                    style.color,
                    scale=scale,
                )
        label_centers = point_xs
        label_band = (plot_w / max(1, n - 1)) if n > 1 else plot_w
    else:
        band_w = min(plot_w / max(1, n), scale_px(150, scale))
        label_centers = [left + plot_w * (index + 0.5) / n for index in range(n)]
        label_band = band_w
        series_count = len(result.series)
        gap_px = max(1, scale_px(2, scale))
        group_w = band_w * 0.72
        bar_w = max(
            1, int((group_w - gap_px * max(0, series_count - 1)) / max(1, series_count))
        )
        baseline_y = y_pos(0.0)
        hatch_boxes: list[tuple[tuple[int, int, int, int], Color]] = []
        outline_boxes: list[tuple[int, int, int, int]] = []
        for s_index, series in enumerate(result.series):
            style = _BAR_STYLES[s_index % len(_BAR_STYLES)]
            cluster_w = bar_w * series_count + gap_px * max(0, series_count - 1)
            for index, value in enumerate(series.values):
                if value is None or index >= n:
                    continue
                center = label_centers[index]
                x0 = int(round(center - cluster_w / 2 + s_index * (bar_w + gap_px)))
                x1 = x0 + bar_w - 1
                value_y = y_pos(float(value))
                if value >= 0:
                    y0 = int(round(min(value_y, baseline_y)))
                    y1 = int(round(max(value_y, baseline_y)))
                    if y1 <= y0:
                        y1 = y0 + 1
                else:
                    y0 = int(round(min(value_y, baseline_y)))
                    y1 = int(round(max(value_y, baseline_y)))
                    if y1 <= y0:
                        y1 = y0 + 1
                y0 = max(int(plot_top), min(y0, plot_bottom))
                y1 = max(int(plot_top), min(y1, plot_bottom))
                if y1 <= y0:
                    continue
                box = (x0, y0, x1, y1)
                draw.rectangle(box, fill=PAPER_2 if style.hatched else style.fill)
                if style.hatched:
                    hatch_boxes.append((box, INK))
                outline_boxes.append(box)
        for box, color in hatch_boxes:
            hatch(img, box, color=color, step=max(3, scale_px(4, scale)))
        for box in outline_boxes:
            draw.rectangle(box, outline=INK, width=1)

    labels = list(result.row_labels)
    if labels:
        max_label_w = 0
        label_fonts: list[ImageFont.FreeTypeFont] = []
        for label in labels:
            font = font_for(label, x_size)
            label_fonts.append(font)
            max_label_w = max(max_label_w, int(draw.textlength(label, font=font)))
        min_spacing = max(scale_px(54, scale), max_label_w + scale_px(10, scale))
        max_ticks = max(1, int(plot_w / min_spacing))
        stride = max(1, math.ceil(n / max_ticks))
        gap = scale_px(8, scale)
        pad = scale_px(PANEL_PAD, scale)
        # L5：可用宽度不得超过画布内边距之间的宽度；标签按实际文本宽度向内
        # 夹紧，避免 max_ticks=1 时首/末标签的居中锚点把文字画出画布。
        available = min(
            max(scale_px(18, scale), int(label_band * stride) - gap),
            max(1, width - 2 * pad),
        )
        for index in range(0, n, stride):
            text = _fit_text(draw, labels[index], label_fonts[index], available)
            if not text:
                continue
            half = draw.textlength(text, font=label_fonts[index]) / 2
            center = min(
                max(label_centers[index], pad + half), width - pad - half
            )
            draw.text(
                (center, plot_bottom + scale_px(10, scale)),
                text,
                font=label_fonts[index],
                fill=INK_SOFT,
                anchor="ma",
            )
    return img


def _draw_pie(
    result: PivotResult,
    width: int,
    *,
    scale: float,
) -> Image.Image:
    diameter = scale_px(196, scale)
    header_guess = scale_px(PANEL_HEADER_H, scale)
    height = header_guess + scale_px(PANEL_PAD * 2, scale) + diameter
    img, draw, header_h = _draw_panel_base(width, height, "饼图", scale=scale)
    area_top = header_h + scale_px(PANEL_PAD, scale)
    cx = scale_px(PANEL_PAD, scale) + diameter / 2
    cy = area_top + diameter / 2
    radius = diameter / 2
    values = list(result.series[0].values) if result.series else []
    labels = list(result.row_labels)
    total = sum(float(value) for value in values if value is not None and value > 0)
    if total <= 0:
        return img
    start = -90.0
    slice_items: list[tuple[int, str, float, Color]] = []
    for index, value in enumerate(values):
        if value is None or value <= 0:
            continue
        end = start + 360.0 * float(value) / total
        color = _PIE_FILLS[index % len(_PIE_FILLS)]
        draw.pieslice(
            [cx - radius, cy - radius, cx + radius, cy + radius],
            start=start,
            end=end,
            fill=color,
            outline=INK,
            width=1,
        )
        start = end
        label = labels[index] if index < len(labels) else ""
        slice_items.append((index, label, float(value), color))
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=INK,
        width=1,
    )

    legend_x = int(cx + radius + scale_px(22, scale))
    legend_right = width - scale_px(PANEL_PAD, scale)
    rows = max(1, len(slice_items))
    row_h = max(1, (diameter) // rows)
    base_size = scale_px(12, scale)
    row_font_size = max(scale_px(9, scale), min(base_size, row_h - scale_px(3, scale)))
    swatch = max(6, scale_px(10, scale))
    for row, (_, label, value, color) in enumerate(slice_items):
        y_center = area_top + row * row_h + row_h / 2
        draw.rectangle(
            [
                legend_x,
                int(y_center - swatch / 2),
                legend_x + swatch,
                int(y_center + swatch / 2),
            ],
            fill=color,
            outline=INK,
        )
        value_text = f"{format_number(value)} ({value / total * 100:.1f}%)"
        value_font = font_for(value_text, row_font_size)
        value_w = int(draw.textlength(value_text, font=value_font))
        label_x = legend_x + swatch + scale_px(7, scale)
        label_max = legend_right - label_x - value_w - scale_px(8, scale)
        label_font = font_for(label, row_font_size)
        fitted = _fit_text(draw, label, label_font, label_max)
        draw.text(
            (label_x, y_center),
            fitted,
            font=label_font,
            fill=INK,
            anchor="lm",
        )
        draw.text(
            (legend_right, y_center),
            value_text,
            font=value_font,
            fill=INK_SOFT,
            anchor="rm",
        )
    return img


def render_chart_panel(result: PivotResult, width: int) -> Image.Image:
    """按 result.chart_type 绘制面板；调用方负责保证字体可用与异常处理。"""
    if width <= 0:
        raise ValueError("chart width must be positive")
    if result.chart_type == "line":
        return _draw_cartesian(result, width, scale=font_scale(), chart_type="line")
    if result.chart_type == "bar":
        return _draw_cartesian(result, width, scale=font_scale(), chart_type="bar")
    if result.chart_type == "pie":
        return _draw_pie(result, width, scale=font_scale())
    raise ValueError(f"unsupported chart_type: {result.chart_type!r}")
