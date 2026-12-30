"""渲染层：把 Markdown 结构转成 QQ 可读的形式（表格 → PNG）。

包入口保持轻量：导入 ``agentcore.render.gate`` 等子模块不应连带加载 Pillow。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentcore.render.table import render_table_png, split_tables

__all__ = ["render_table_png", "split_tables"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from agentcore.render import table

        return getattr(table, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
