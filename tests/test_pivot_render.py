"""透视报告渲染：固定宽度、图表类型、失败原因与降级前约束。"""

from __future__ import annotations

import io

import pytest

from agentcore.pivot import build_pivot
from agentcore.render import pivot_report as pr

pytest.importorskip("PIL")


def _base_args(**overrides):
    args = {
        "title": "透视报告",
        "columns": ["日期", "渠道", "金额"],
        "rows": [
            ["12-01", "A", 100],
            ["12-01", "B", 50],
            ["12-02", "A", 30],
        ],
        "row_fields": ["日期"],
        "column_field": None,
        "values": [{"field": "金额", "agg": "sum"}],
        "chart_type": None,
    }
    args.update(overrides)
    return args


@pytest.mark.parametrize("chart_type", [None, "line", "bar"])
def test_report_renders_table_and_chart_types(chart_type):
    from PIL import Image

    result = build_pivot(**_base_args(chart_type=chart_type))
    rendered = pr.render_pivot_report(result)
    assert rendered.png is not None, rendered.reason
    assert rendered.width == pr.REPORT_WIDTH == 900
    assert 0 < rendered.height <= pr.MAX_HEIGHT
    with Image.open(io.BytesIO(rendered.png)) as image:
        assert image.format == "PNG"
        assert image.size == (rendered.width, rendered.height)


def test_report_renders_pie_chart():
    from PIL import Image

    result = build_pivot(
        **_base_args(
            columns=["渠道", "金额"],
            rows=[["A", 100], ["B", 30], ["C", 0]],
            row_fields=["渠道"],
            values=[{"field": "金额", "agg": "sum"}],
            chart_type="pie",
        )
    )
    rendered = pr.render_pivot_report(result)
    assert rendered.png is not None, rendered.reason
    with Image.open(io.BytesIO(rendered.png)) as image:
        assert image.format == "PNG"


def test_cross_tab_missing_values_renders_with_chart():
    result = build_pivot(
        **_base_args(
            row_fields=["日期"],
            column_field="渠道",
            values=[{"field": "金额", "agg": "sum"}],
            chart_type="line",
        )
    )
    assert any(value is None for series in result.series for value in series.values)
    rendered = pr.render_pivot_report(result)
    assert rendered.png is not None, rendered.reason


def test_no_font_returns_reason(monkeypatch):
    result = build_pivot(**_base_args())
    monkeypatch.setattr(pr, "ensure_font_probed", lambda: False)
    rendered = pr.render_pivot_report(result)
    assert rendered.png is None
    assert rendered.reason == "no_font"


def test_too_large_returns_reason(monkeypatch):
    result = build_pivot(**_base_args(chart_type="line"))
    monkeypatch.setattr(pr, "MAX_HEIGHT", 100)
    rendered = pr.render_pivot_report(result)
    assert rendered.png is None
    assert rendered.reason == "too_large"


def test_render_exception_returns_reason_without_leaking_data(monkeypatch, caplog):
    result = build_pivot(**_base_args())
    marker = "LEAK-MARKER-731"

    def boom(*args, **kwargs):
        raise RuntimeError(f"render failed with {marker}")

    monkeypatch.setattr(pr, "render_table_png", boom)
    with caplog.at_level("WARNING"):
        rendered = pr.render_pivot_report(result)
    assert rendered.png is None
    assert rendered.reason == "render_error"
    assert marker not in caplog.text


def test_title_note_is_drawn_without_failure():
    result = build_pivot(**_base_args(title="题" * 120))
    assert result.notes
    rendered = pr.render_pivot_report(result)
    assert rendered.png is not None, rendered.reason
