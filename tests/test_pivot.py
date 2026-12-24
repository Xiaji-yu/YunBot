import math

import pytest

from agentcore.pivot import (
    EMPTY_DIMENSION,
    PivotError,
    build_pivot,
    format_number,
)


def _args(**overrides):
    base = {
        "title": "测试透视",
        "columns": ["日期", "渠道", "金额", "订单数"],
        "rows": [
            ["12-01", "A", 100, 2],
            ["12-01", "B", 50, 1],
            ["12-02", "A", 30, 3],
        ],
        "row_fields": ["日期"],
        "column_field": None,
        "values": [{"field": "金额", "agg": "sum"}],
        "chart_type": None,
    }
    base.update(overrides)
    return base


def test_basic_pivot_sum_and_markdown():
    result = build_pivot(**_args())
    assert result.title == "测试透视"
    assert result.row_headers == ("日期",)
    assert result.column_headers == ("金额(sum)",)
    assert result.row_dimensions == (("12-01",), ("12-02",))
    assert result.row_labels == ("12-01", "12-02")
    assert result.cells == ((150.0,), (30.0,))
    md = result.to_markdown_table(include_title=True)
    lines = md.splitlines()
    assert lines[0] == "# 测试透视"
    assert lines[1] == "| 日期 | 金额(sum) |"
    assert lines[3] == "| 12-01 | 150 |"
    assert lines[4] == "| 12-02 | 30 |"


def test_multiple_measures_and_chart_series_without_column_field():
    result = build_pivot(
        **_args(
            values=[
                {"field": "金额", "agg": "sum"},
                {"field": "订单数", "agg": "avg", "label": "平均订单"},
            ],
            chart_type="line",
        )
    )
    assert result.column_headers == ("金额(sum)", "平均订单")
    assert result.cells == ((150.0, 1.5), (30.0, 3.0))
    assert [s.name for s in result.series] == ["金额(sum)", "平均订单"]
    assert result.series[0].values == (150.0, 30.0)
    assert result.series[1].values == (1.5, 3.0)


def test_blank_dimensions_normalized_and_kept_first_seen_order():
    result = build_pivot(
        **_args(
            rows=[
                ["", "A", 1, 1],
                [None, "A", 2, 1],
                ["  ", "A", 3, 1],
                ["Q1", "A", 4, 1],
                ["", "A", 5, 1],
            ],
            row_fields=["日期"],
        )
    )
    assert result.row_dimensions == ((EMPTY_DIMENSION,), ("Q1",))
    assert result.row_labels == (EMPTY_DIMENSION, "Q1")
    assert result.cells == ((11.0,), (4.0,))


def test_numeric_dimension_precision_not_merged_by_display_rounding():
    result = build_pivot(
        **_args(
            rows=[
                [1.000001, "A", 10, 1],
                [1.000002, "A", 20, 1],
            ],
            row_fields=["日期"],
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert len(result.row_dimensions) == 2
    assert result.row_labels == ("1", "1")
    assert result.cells == ((10.0,), (20.0,))


def test_numeric_and_string_dimensions_not_merged_in_rows_and_columns():
    rows = build_pivot(
        **_args(
            rows=[
                [1, "A", 10, 1],
                ["1", "A", 20, 1],
            ],
            row_fields=["日期"],
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert len(rows.row_dimensions) == 2
    assert rows.row_labels == ("1", "1")
    assert rows.cells == ((10.0,), (20.0,))

    columns = build_pivot(
        **_args(
            rows=[
                ["12-01", 1, 10, 1],
                ["12-02", "1", 20, 1],
            ],
            row_fields=["日期"],
            column_field="渠道",
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert columns.column_headers == ("1", "1")
    assert columns.cells == ((10.0, None), (None, 20.0))


def test_tiny_numeric_dimensions_do_not_merge_with_zero():
    result = build_pivot(
        **_args(
            rows=[
                [1e-13, "A", 10, 1],
                [2e-13, "A", 20, 1],
                [0, "A", 30, 1],
            ],
            row_fields=["日期"],
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert len(result.row_dimensions) == 3
    assert result.row_labels == ("0", "0", "0")
    assert result.cells == ((10.0,), (20.0,), (30.0,))


def test_two_row_fields_labels_and_order():
    result = build_pivot(
        **_args(
            row_fields=["日期", "渠道"],
            rows=[
                ["12-02", "B", 1, 1],
                ["12-01", "A", 2, 1],
                ["12-02", "B", 3, 1],
            ],
            chart_type="bar",
        )
    )
    assert result.row_headers == ("日期", "渠道")
    assert result.row_dimensions == (
        ("12-02", "B"),
        ("12-01", "A"),
    )
    assert result.row_labels == ("12-02 / B", "12-01 / A")
    assert result.cells == ((4.0,), (2.0,))
    assert result.series[0].values == (4.0, 2.0)


def test_present_group_all_null_aggregation_semantics():
    result = build_pivot(
        **_args(
            rows=[["A", "渠道", None, 1], ["A", "渠道", None, 2]],
            values=[
                {"field": "金额", "agg": "sum"},
                {"field": "金额", "agg": "avg"},
                {"field": "金额", "agg": "min"},
            ],
            chart_type=None,
        )
    )
    # sum=0；avg/min 无有效值 -> None
    assert result.cells == ((0, None, None),)
    assert result.table_rows == (("A", "0", "—", "—"),)


def test_count_counts_non_null_and_allows_text_field():
    result = build_pivot(
        **_args(
            columns=["日期", "备注", "金额"],
            rows=[
                ["A", "x", 1],
                ["A", "", 2],
                ["A", None, 3],
                ["B", "y", 4],
            ],
            values=[{"field": "备注", "agg": "count", "label": "有备注行数"}],
            chart_type="line",
        )
    )
    assert result.cells == ((1,), (1,))
    assert result.series[0].values == (1, 1)


def test_cross_tab_missing_combo_is_none_and_series_per_column_value():
    result = build_pivot(
        **_args(
            row_fields=["日期"],
            column_field="渠道",
            rows=[
                ["12-01", "B", 10, 1],
                ["12-01", "A", 20, 1],
                ["12-02", "A", 30, 1],
            ],
            values=[{"field": "金额", "agg": "sum"}],
            chart_type="line",
        )
    )
    assert result.column_headers == ("B", "A")
    assert result.row_dimensions == (("12-01",), ("12-02",))
    assert result.cells == ((10.0, 20.0), (None, 30.0))
    assert result.table_rows == (
        ("12-01", "10", "20"),
        ("12-02", "—", "30"),
    )
    assert [s.name for s in result.series] == ["B", "A"]
    assert result.series[0].values == (10.0, None)
    assert result.series[1].values == (20.0, 30.0)


def test_cross_tab_missing_combination_all_aggs_none():
    result = build_pivot(
        **_args(
            row_fields=["日期"],
            column_field="渠道",
            rows=[["12-01", "A", 10, 1], ["12-02", "B", 20, 1]],
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert result.cells == ((10.0, None), (None, 20.0))


def test_missing_and_blank_column_dimension_values():
    result = build_pivot(
        **_args(
            rows=[["12-01", None, 1, 1], ["12-01", " ", 2, 1]],
            row_fields=["日期"],
            column_field="渠道",
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert result.column_headers == (EMPTY_DIMENSION,)
    assert result.cells == ((3.0,),)


def test_avg_min_max_and_precision():
    result = build_pivot(
        **_args(
            rows=[["A", "x", 1.5, 1], ["A", "x", 2.5, 1]],
            values=[
                {"field": "金额", "agg": "avg"},
                {"field": "金额", "agg": "min"},
                {"field": "金额", "agg": "max"},
            ],
        )
    )
    assert result.cells == ((2.0, 1.5, 2.5),)
    assert format_number(1.23456) == "1.2346"
    assert format_number(-0.0) == "0"
    assert format_number(None) == "—"


def test_markdown_table_sanitizes_pipes_and_newlines():
    result = build_pivot(
        **_args(
            row_fields=["日期"],
            rows=[["a|b\nc", "A", 1, 1]],
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    md = result.to_markdown_table()
    for line in md.splitlines():
        assert line.count("|") == 3
    assert "a｜b c" in md


def test_pie_chart_derives_series_and_ignores_zero_slice():
    result = build_pivot(
        **_args(
            rows=[["A", "x", 60, 1], ["B", "x", 40, 1], ["C", "x", 0, 1]],
            values=[{"field": "金额", "agg": "sum"}],
            chart_type="pie",
        )
    )
    assert result.chart_type == "pie"
    assert len(result.series) == 1
    assert result.series[0].name == "金额(sum)"
    assert result.series[0].values == (60.0, 40.0, 0.0)


@pytest.mark.parametrize(
    "overrides, fragment",
    [
        ({"columns": []}, "columns"),
        ({"columns": ["a", "a"]}, "重复"),
        ({"columns": [f"c{i}" for i in range(13)]}, "columns"),
        ({"columns": ["x" * 41, "金额", "订单数"]}, "列名"),
        ({"rows": []}, "rows"),
        ({"rows": [["a", "A", 1]]}, "列"),
        ({"rows": [["a", "A", True, 1]]}, "布尔"),
        ({"rows": [["a", "A", float("nan"), 1]]}, "有限数字"),
        ({"rows": [["a", "A", float("inf"), 1]]}, "有限数字"),
        ({"rows": [["a", "A", 10**16, 1]]}, "有限数字"),
        ({"rows": [["x" * 61, "A", 1, 1]]}, "60"),
        ({"rows": [["a", "A", {"x": 1}, 1]]}, "仅支持"),
        ({"rows": [["a", "A", "12", 1]]}, "不是数字"),
        ({"row_fields": []}, "row_fields"),
        ({"row_fields": ["不存在"]}, "不存在"),
        ({"row_fields": ["日期", "日期"]}, "重复"),
        ({"column_field": "日期"}, "不能与 row_fields 重复"),
        ({"values": []}, "values"),
        ({"values": [{"field": "金额", "agg": "median"}]}, "不支持"),
        (
            {
                "values": [
                    {"field": "金额", "agg": "sum"},
                    {"field": "金额", "agg": "sum"},
                ]
            },
            "重复",
        ),
        ({"chart_type": "radar"}, "chart_type"),
        (
            {
                "column_field": "渠道",
                "values": [
                    {"field": "金额", "agg": "sum"},
                    {"field": "订单数", "agg": "sum"},
                ],
            },
            "1 个指标",
        ),
        ({"column_field": "渠道", "chart_type": "pie"}, "不支持 column_field"),
        (
            {
                "values": [
                    {"field": "金额", "agg": "sum"},
                    {"field": "订单数", "agg": "sum"},
                ],
                "chart_type": "pie",
            },
            "只支持 1 个指标",
        ),
    ],
)
def test_validation_errors(overrides, fragment):
    with pytest.raises(PivotError, match=fragment):
        build_pivot(**_args(**overrides))


def test_validation_pie_negative_missing_all_zero_and_too_many_slices():
    with pytest.raises(PivotError, match="负数"):
        build_pivot(
            **_args(
                rows=[["A", "x", -1, 1]],
                values=[{"field": "金额", "agg": "sum"}],
                chart_type="pie",
            )
        )
    with pytest.raises(PivotError, match="缺失"):
        build_pivot(
            **_args(
                rows=[["A", "x", None, 1]],
                values=[{"field": "金额", "agg": "sum"}],
                chart_type="pie",
            )
        )
    with pytest.raises(PivotError, match="均为 0"):
        build_pivot(
            **_args(
                rows=[["A", "x", 0, 1]],
                values=[{"field": "金额", "agg": "sum"}],
                chart_type="pie",
            )
        )
    rows = [[f"g{i}", "x", i + 1, 1] for i in range(9)]
    with pytest.raises(PivotError, match="最多 8"):
        build_pivot(
            **_args(
                rows=rows,
                values=[{"field": "金额", "agg": "sum"}],
                chart_type="pie",
            )
        )


def test_row_column_group_and_total_char_limits():
    with pytest.raises(PivotError, match="行分组"):
        build_pivot(**_args(rows=[[f"g{i}", "x", i, 1] for i in range(31)]))
    with pytest.raises(PivotError, match="列分组"):
        build_pivot(
            **_args(
                rows=[[f"d{i % 2}", f"c{i}", i, 1] for i in range(7)],
                column_field="渠道",
                values=[{"field": "金额", "agg": "sum"}],
            )
        )
    with pytest.raises(PivotError, match="总字符数"):
        build_pivot(**_args(rows=[["a" * 60, "b" * 60, i, 1] for i in range(200)]))


def test_title_truncation_and_invalid_title():
    result = build_pivot(**_args(title="题" * 101))
    assert len(result.title) == 100
    assert result.notes == ("（标题超 100 字已截断）",)
    one = build_pivot(**_args(title="a\nb"))
    assert one.title == "a b"
    with pytest.raises(PivotError, match="title"):
        build_pivot(**_args(title=123))


def test_scientific_and_float_aggregation_finite():
    result = build_pivot(
        **_args(
            rows=[["A", "x", 1e15, 1], ["A", "x", -1e15, 1]],
            values=[{"field": "金额", "agg": "sum"}],
        )
    )
    assert math.isclose(result.cells[0][0], 0.0, abs_tol=1e-9)
