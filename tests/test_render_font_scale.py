"""AGENT_RENDER_FONT_SCALE：渲染图字号倍率的解析与三张图的落地效果。

倍率在 import 期固化进 text_card/table 的排版常量，故这里用 reload 验证；每个
用例结束都恢复默认 env 并重载，避免 1.5× 常量泄漏到其它测试。
"""

from __future__ import annotations

import importlib
import io

import pytest

pytest.importorskip("PIL")

from PIL import Image  # noqa: E402

from agentcore.render import style  # noqa: E402

_ENV = "AGENT_RENDER_FONT_SCALE"


def test_font_scale_parses_and_rejects_out_of_range(monkeypatch):
    monkeypatch.delenv(_ENV, raising=False)
    assert style.font_scale() == 1.0

    monkeypatch.setenv(_ENV, "1.25")
    assert style.font_scale() == 1.25
    monkeypatch.setenv(_ENV, "1.5")
    assert style.font_scale() == 1.5

    for raw in ("1.6", "0.5", "abc", "", "   "):
        monkeypatch.setenv(_ENV, raw)
        assert style.font_scale() == 1.0, raw


def test_scale_px_rounds_half_up():
    assert style.scale_px(19, 1.25) == 24
    assert style.scale_px(19, 1.5) == 29
    assert style.scale_px(32, 1.5) == 48


def test_text_card_scales_fonts_but_keeps_width(monkeypatch):
    import agentcore.render.text_card as tc

    monkeypatch.setenv(_ENV, "1.5")
    try:
        tc = importlib.reload(tc)
        assert tc._SCALE == 1.5
        assert tc.W == 900  # 画布宽度不随字号放大
        assert tc.BODY_SIZE == 29
        assert tc.BODY_LINE_H == 48

        result = tc.render_text_card_png("正文一行\n\n第二段。", title="标题")
        assert result.png
        width, _height = Image.open(io.BytesIO(result.png)).size
        assert width == 900
    finally:
        monkeypatch.delenv(_ENV, raising=False)
        importlib.reload(tc)
    assert tc.BODY_SIZE == 19


def test_table_scales_base_font(monkeypatch):
    import agentcore.render.table as table
    import agentcore.render.text_card as tc

    monkeypatch.setenv(_ENV, "1.5")
    try:
        table = importlib.reload(table)
        tc = importlib.reload(tc)  # text_card 持有 table 的函数引用，按依赖顺序重载
        assert table._BASE_FONT_SIZE == 24
        assert table._MIN_FONT_SIZE == 15
        assert table._MAX_WIDTH == 1600  # 宽度上限不放大

        png = table.render_table_png("# 表\n\n| a | b |\n|---|---|\n| 1 | 2 |")
        assert png
        width, _height = Image.open(io.BytesIO(png)).size
        assert 0 < width <= table._MAX_WIDTH
    finally:
        monkeypatch.delenv(_ENV, raising=False)
        table = importlib.reload(table)
        importlib.reload(tc)
    assert table._BASE_FONT_SIZE == 16


def test_help_image_scales_whole_canvas(monkeypatch):
    import plugins.qq_agent_adapter.help_render as help_render

    monkeypatch.setenv(_ENV, "1.0")
    base = help_render.render_help_image()
    monkeypatch.setenv(_ENV, "1.5")
    png = help_render.render_help_image()
    if base is None or png is None:
        pytest.skip("本机无中文字体或未启用帮助图片")

    base_w, base_h = Image.open(io.BytesIO(base)).size
    width, height = Image.open(io.BytesIO(png)).size
    # 帮助菜单整图等比放大：880 → 1320，高度随版式一起变高
    assert base_w == 880
    assert width == 1320
    assert height > base_h
