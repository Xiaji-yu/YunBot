"""纯数据透视：校验、分组聚合、交叉表和图表系列派生。

这一层不依赖 Pillow / NoneBot，输入是模型或用户提供的表格数据，输出是表格
和图表共用的确定性结果。所有规模门禁都在这里先做，渲染层不再处理不可信
的输入规模。

口径：
- 维度空值（``None`` / 空白字符串）统一显示为 ``（空）``；
- 已有分组没有有效数值时：sum=0、count=0，avg/min/max=None；
- 交叉表中不存在的组合：所有聚合都是 ``None``，避免把“没有记录”误画成 0；
- 行/列顺序沿用输入首次出现顺序，不做隐式字符串排序。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

MAX_TITLE_CHARS = 100
MAX_COLUMNS = 12
MAX_ROWS = 200
MAX_COLUMN_NAME_CHARS = 40
MAX_CELL_CHARS = 60
MAX_TOTAL_CELL_CHARS = 12000
MAX_ROW_FIELDS = 2
MAX_VALUE_FIELDS = 3
MAX_ROW_GROUPS = 30
MAX_COLUMN_GROUPS = 6
MAX_PIE_SLICES = 8
MAX_ABS_NUMBER = 1e15

AGGREGATIONS = ("sum", "avg", "count", "min", "max")
CHART_TYPES = ("line", "bar", "pie")
EMPTY_DIMENSION = "（空）"


class PivotError(ValueError):
    """输入数据或透视配置不合法，消息可直接返回给模型。"""


@dataclass(frozen=True)
class MeasureSpec:
    field: str
    agg: str
    label: str


@dataclass(frozen=True)
class PivotSeries:
    name: str
    values: tuple[float | int | None, ...]


@dataclass(frozen=True)
class PivotResult:
    title: str
    row_headers: tuple[str, ...]
    column_headers: tuple[str, ...]
    row_dimensions: tuple[tuple[str, ...], ...]
    row_labels: tuple[str, ...]
    cells: tuple[tuple[float | int | None, ...], ...]
    measures: tuple[MeasureSpec, ...]
    chart_type: str | None
    series: tuple[PivotSeries, ...]
    notes: tuple[str, ...] = ()

    @property
    def table_headers(self) -> tuple[str, ...]:
        return self.row_headers + self.column_headers

    @property
    def table_rows(self) -> tuple[tuple[str, ...], ...]:
        return tuple(
            dims + tuple(format_number(value) for value in values)
            for dims, values in zip(self.row_dimensions, self.cells, strict=False)
        )

    def to_markdown_table(self, *, include_title: bool = False) -> str:
        """生成可交给 render_table_png / 文本降级使用的 Markdown 表格。"""
        lines: list[str] = []
        if include_title and self.title:
            lines.append(f"# {_md_cell(self.title)}")
        headers = self.table_headers
        rows = self.table_rows
        lines.append("| " + " | ".join(_md_cell(cell) for cell in headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        for row in rows:
            lines.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
        return "\n".join(lines)


def _md_cell(text: str) -> str:
    # 表格渲染器按裸 | 分列且不还原转义反斜杠；用全角竖线避免破坏列结构。
    return str(text).replace("\r", " ").replace("\n", " ").replace("|", "｜")


def _flatten_text(raw: str) -> str:
    """把内部换行/制表与连续空白归并成单个空格（首尾顺带 strip）。

    L5（REVIEW-25cf3de..dae2db8）：旧实现只做 strip()，列名/单元格/指标名内部的
    换行与回车会让 Pillow 按多行绘制、越出预留标签高度，也会破坏表格行结构。
    """
    return " ".join(str(raw).split())


def _require_list(value: Any, name: str) -> list[Any]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise PivotError(f"{name} 必须是数组")
    return list(value)


def _clean_title(raw: Any) -> tuple[str, tuple[str, ...]]:
    if raw is None:
        return "", ()
    if not isinstance(raw, str):
        raise PivotError("title 必须是字符串")
    title = raw.replace("\r", " ").replace("\n", " ").strip()
    if len(title) > MAX_TITLE_CHARS:
        return (
            title[:MAX_TITLE_CHARS],
            (f"（标题超 {MAX_TITLE_CHARS} 字已截断）",),
        )
    return title, ()


def _parse_columns(raw: Any) -> list[str]:
    items = _require_list(raw, "columns")
    if not 1 <= len(items) <= MAX_COLUMNS:
        raise PivotError(f"columns 需要 1–{MAX_COLUMNS} 列，当前 {len(items)} 列")
    columns: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise PivotError("columns 每项必须是非空字符串")
        name = _flatten_text(item)
        if len(name) > MAX_COLUMN_NAME_CHARS:
            raise PivotError(f"列名 {name[:20]}… 超过 {MAX_COLUMN_NAME_CHARS} 字上限")
        if name in seen:
            raise PivotError(f"columns 存在重复列名：{name}")
        seen.add(name)
        columns.append(name)
    return columns


def _parse_rows(raw: Any, columns: list[str]) -> list[list[str | float | None]]:
    items = _require_list(raw, "rows")
    if not 1 <= len(items) <= MAX_ROWS:
        raise PivotError(f"rows 需要 1–{MAX_ROWS} 行，当前 {len(items)} 行")
    rows: list[list[str | float | None]] = []
    total_chars = 0
    for row_index, item in enumerate(items, start=1):
        cells = _require_list(item, f"rows[{row_index}]")
        if len(cells) != len(columns):
            raise PivotError(
                f"rows[{row_index}] 有 {len(cells)} 列，但 columns 有 {len(columns)} 列"
            )
        out: list[str | float | None] = []
        for col_index, cell in enumerate(cells):
            field = columns[col_index]
            if cell is None:
                out.append(None)
                continue
            if isinstance(cell, bool):
                raise PivotError(f"rows[{row_index}] 字段 {field} 不能是布尔值")
            if isinstance(cell, str):
                text = _flatten_text(cell)
                if len(text) > MAX_CELL_CHARS:
                    raise PivotError(
                        f"rows[{row_index}] 字段 {field} 超过 {MAX_CELL_CHARS} 字"
                    )
                total_chars += len(text)
                if total_chars > MAX_TOTAL_CELL_CHARS:
                    raise PivotError(f"单元格总字符数超过 {MAX_TOTAL_CELL_CHARS} 上限")
                out.append(text or None)
                continue
            if isinstance(cell, int | float):
                try:
                    number = float(cell)
                except OverflowError as exc:
                    raise PivotError(
                        f"rows[{row_index}] 字段 {field} 数值超出范围"
                    ) from exc
                if not math.isfinite(number) or abs(number) > MAX_ABS_NUMBER:
                    raise PivotError(f"rows[{row_index}] 字段 {field} 必须是有限数字")
                out.append(number)
                continue
            raise PivotError(
                f"rows[{row_index}] 字段 {field} 仅支持字符串、数字或 null"
            )
        rows.append(out)
    return rows


def _parse_measures(
    raw: Any,
    columns: list[str],
    *,
    has_column_field: bool,
) -> tuple[MeasureSpec, ...]:
    items = _require_list(raw, "values")
    if not 1 <= len(items) <= MAX_VALUE_FIELDS:
        raise PivotError(
            f"values 需要 1–{MAX_VALUE_FIELDS} 个指标，当前 {len(items)} 个"
        )
    if has_column_field and len(items) != 1:
        raise PivotError("存在 column_field 时 values 只能有 1 个指标")
    column_set = set(columns)
    measures: list[MeasureSpec] = []
    seen_pairs: set[tuple[str, str]] = set()
    seen_labels: set[str] = set()
    for item in items:
        if isinstance(item, MeasureSpec):
            field_raw: Any = item.field
            agg_raw: Any = item.agg
            label_raw: Any = item.label
        elif isinstance(item, Mapping):
            field_raw = item.get("field")
            agg_raw = item.get("agg")
            label_raw = item.get("label", "")
        else:
            raise PivotError("values 每项必须是对象，包含 field 和 agg")
        if not isinstance(field_raw, str):
            raise PivotError(f"指标字段不存在：{field_raw!r}")
        field = _flatten_text(field_raw)
        if field not in column_set:
            raise PivotError(f"指标字段不存在：{field_raw!r}")
        if not isinstance(agg_raw, str):
            raise PivotError(f"指标 {field} 的 agg 必须是字符串")
        agg = agg_raw.strip().lower()
        if agg not in AGGREGATIONS:
            raise PivotError(
                f"指标 {field} 的 agg={agg_raw!r} 不支持，可选："
                + " / ".join(AGGREGATIONS)
            )
        if label_raw is None:
            label_raw = ""
        if not isinstance(label_raw, str):
            raise PivotError(f"指标 {field} 的 label 必须是字符串")
        label = _flatten_text(label_raw)
        if len(label) > MAX_COLUMN_NAME_CHARS:
            raise PivotError(
                f"指标 {field} 的 label 超过 {MAX_COLUMN_NAME_CHARS} 字上限"
            )
        if not label:
            label = f"{field}({agg})"
        pair = (field, agg)
        if pair in seen_pairs:
            raise PivotError(f"指标重复：{field} / {agg}")
        if label in seen_labels:
            raise PivotError(f"指标显示名重复：{label}")
        seen_pairs.add(pair)
        seen_labels.add(label)
        measures.append(MeasureSpec(field=field, agg=agg, label=label))
    return tuple(measures)


def _parse_chart_type(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise PivotError("chart_type 必须是字符串")
    value = raw.strip().lower()
    if not value:
        return None
    if value not in CHART_TYPES:
        raise PivotError(f"chart_type={raw!r} 不支持，可选：" + " / ".join(CHART_TYPES))
    return value


def _dimension_text(value: str | float | None) -> str:
    if value is None:
        return EMPTY_DIMENSION
    if isinstance(value, str):
        return value
    return format_number(value)


def _aggregate(
    agg: str,
    field_index: int,
    row_indices: Sequence[int],
    rows: Sequence[Sequence[str | float | None]],
) -> float | int | None:
    if not row_indices:
        return None
    values = [
        rows[index][field_index]
        for index in row_indices
        if rows[index][field_index] is not None
    ]
    if agg == "count":
        return len(values)
    if not values:
        return 0 if agg == "sum" else None
    numbers: list[float] = []
    for value in values:
        if not isinstance(value, int | float) or isinstance(value, bool):
            raise PivotError("数值指标包含非数字值")
        numbers.append(float(value))
    if agg == "sum":
        total = math.fsum(numbers)
        return 0 if total == 0 else total
    if agg == "avg":
        total = math.fsum(numbers) / len(numbers)
        return 0 if total == 0 else total
    if agg == "min":
        return min(numbers)
    if agg == "max":
        return max(numbers)
    raise PivotError(f"未知聚合方式：{agg}")


def _validate_measure_types(
    rows: Sequence[Sequence[str | float | None]],
    columns: list[str],
    measures: Sequence[MeasureSpec],
) -> None:
    column_index = {name: index for index, name in enumerate(columns)}
    for measure in measures:
        if measure.agg == "count":
            continue
        field_index = column_index[measure.field]
        for row_index, row in enumerate(rows, start=1):
            value = row[field_index]
            if value is None:
                continue
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise PivotError(
                    f"rows[{row_index}] 字段 {measure.field} 不是数字，"
                    f"不能使用 {measure.agg} 聚合"
                )


def format_number(value: float | int | None) -> str:
    """表格与降级文本共用的数值格式：去尾零，最多 4 位小数。"""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "—"
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        return "—"
    if abs(value) < 1e-12:
        return "0"
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def format_axis_number(value: float | int | None) -> str:
    """坐标轴刻度：大数用 k/M/B/T 短格式，普通数走 format_number。

    L5：旧实现只到 M，聚合值可达 2e17 时会输出 200000000000M 这种超长刻度，
    超出图表左侧预留宽度被画布裁掉。
    """
    if value is None:
        return ""
    number = float(value)
    if not math.isfinite(number):
        return ""
    magnitude = abs(number)
    for threshold, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if magnitude >= threshold:
            return f"{number / threshold:.1f}".rstrip("0").rstrip(".") + suffix
    return format_number(number)


def build_pivot(
    *,
    title: Any = "",
    columns: Any,
    rows: Any,
    row_fields: Any,
    column_field: Any = None,
    values: Any,
    chart_type: Any = None,
) -> PivotResult:
    """校验输入并构造透视表与图表系列；非法输入抛 PivotError。"""
    clean_title, notes = _clean_title(title)
    clean_columns = _parse_columns(columns)
    column_index = {name: index for index, name in enumerate(clean_columns)}
    clean_rows = _parse_rows(rows, clean_columns)

    raw_row_fields = _require_list(row_fields, "row_fields")
    if not 1 <= len(raw_row_fields) <= MAX_ROW_FIELDS:
        raise PivotError(
            f"row_fields 需要 1–{MAX_ROW_FIELDS} 个维度，当前 {len(raw_row_fields)} 个"
        )
    clean_row_fields: list[str] = []
    for item in raw_row_fields:
        if not isinstance(item, str) or not item.strip():
            raise PivotError("row_fields 每项必须是非空字符串")
        name = _flatten_text(item)
        if name not in column_index:
            raise PivotError(f"row_fields 字段不存在：{name}")
        if name in clean_row_fields:
            raise PivotError(f"row_fields 存在重复字段：{name}")
        clean_row_fields.append(name)

    clean_column_field: str | None
    if column_field is None:
        clean_column_field = None
    else:
        if not isinstance(column_field, str) or not column_field.strip():
            raise PivotError("column_field 必须是非空字符串或 null")
        clean_column_field = _flatten_text(column_field)
        if clean_column_field not in column_index:
            raise PivotError(f"column_field 字段不存在：{clean_column_field}")
        if clean_column_field in clean_row_fields:
            raise PivotError("column_field 不能与 row_fields 重复")

    measures = _parse_measures(
        values, clean_columns, has_column_field=clean_column_field is not None
    )
    _validate_measure_types(clean_rows, clean_columns, measures)
    clean_chart_type = _parse_chart_type(chart_type)

    row_field_indices = [column_index[name] for name in clean_row_fields]
    column_field_index = (
        column_index[clean_column_field] if clean_column_field is not None else None
    )
    measure_indices = [column_index[m.field] for m in measures]

    row_groups: dict[tuple[str, ...], list[int]] = {}
    for row_index, row in enumerate(clean_rows):
        key = tuple(_dimension_text(row[index]) for index in row_field_indices)
        row_groups.setdefault(key, []).append(row_index)
    if len(row_groups) > MAX_ROW_GROUPS:
        raise PivotError(
            f"行分组有 {len(row_groups)} 个，超过上限 {MAX_ROW_GROUPS}；"
            "请先汇总或减少维度"
        )

    column_values: list[str] = []
    if column_field_index is not None:
        seen_columns: set[str] = set()
        for row in clean_rows:
            value = _dimension_text(row[column_field_index])
            if value not in seen_columns:
                seen_columns.add(value)
                column_values.append(value)
        if len(column_values) > MAX_COLUMN_GROUPS:
            raise PivotError(
                f"列分组有 {len(column_values)} 个，超过上限 {MAX_COLUMN_GROUPS}"
            )

    result_rows: list[tuple[str, ...]] = []
    row_labels: list[str] = []
    result_cells: list[tuple[float | int | None, ...]] = []
    for key, indices in row_groups.items():
        result_rows.append(key)
        row_labels.append(" / ".join(key))
        if column_field_index is not None:
            buckets: dict[str, list[int]] = {value: [] for value in column_values}
            for row_index in indices:
                label = _dimension_text(clean_rows[row_index][column_field_index])
                buckets[label].append(row_index)
            measure = measures[0]
            field_index = measure_indices[0]
            result_cells.append(
                tuple(
                    _aggregate(measure.agg, field_index, buckets[value], clean_rows)
                    for value in column_values
                )
            )
        else:
            result_cells.append(
                tuple(
                    _aggregate(
                        measure.agg,
                        field_index,
                        indices,
                        clean_rows,
                    )
                    for measure, field_index in zip(
                        measures, measure_indices, strict=True
                    )
                )
            )

    if clean_column_field is not None:
        column_headers = tuple(column_values)
    else:
        column_headers = tuple(measure.label for measure in measures)

    series: tuple[PivotSeries, ...] = ()
    if clean_chart_type in ("line", "bar"):
        # 系列数已被上游门禁钉死：交叉列最多 MAX_COLUMN_GROUPS(6) 组，
        # 无交叉列时最多 MAX_VALUE_FIELDS(3) 个指标——旧实现这里的 MAX_SERIES
        # 检查永远不可达（REVIEW-25cf3de..dae2db8 L5）。
        series = tuple(
            PivotSeries(
                name=header,
                values=tuple(row[col] for row in result_cells),
            )
            for col, header in enumerate(column_headers)
        )
    elif clean_chart_type == "pie":
        if clean_column_field is not None:
            raise PivotError("饼图不支持 column_field，请移除交叉列后再画饼图")
        if len(measures) != 1:
            raise PivotError("饼图只支持 1 个指标，请只保留一个 values 项")
        if len(result_rows) > MAX_PIE_SLICES:
            raise PivotError(
                f"饼图最多 {MAX_PIE_SLICES} 个扇区，当前 {len(result_rows)} 个；"
                "请先汇总或改用柱状图"
            )
        # L5：按聚合结果判缺失——「分组存在但全空」在 count/sum 语义下是 0
        # （文档与 test_pivot 口径），旧实现在这里按原始行预检一律报缺失值。
        pie_values: list[float | int | None] = [row[0] for row in result_cells]
        if any(value is None for value in pie_values):
            raise PivotError("饼图数据存在缺失值，无法计算比例")
        non_null = [value for value in pie_values if value is not None]
        if any(value < 0 for value in non_null):
            raise PivotError("饼图不支持负数")
        if all(value == 0 for value in non_null):
            raise PivotError("饼图所有数据均为 0，无法绘制")
        series = (PivotSeries(name=measures[0].label, values=tuple(non_null)),)

    return PivotResult(
        title=clean_title,
        row_headers=tuple(clean_row_fields),
        column_headers=column_headers,
        row_dimensions=tuple(result_rows),
        row_labels=tuple(row_labels),
        cells=tuple(result_cells),
        measures=measures,
        chart_type=clean_chart_type,
        series=series,
        notes=notes,
    )
