"""兼容旧导入路径：群上下文实现已迁移到 ``plugins.agent_runtime.group_context``。"""

from plugins.agent_runtime.group_context import (
    MAX_CHARS_DEFAULT,
    MAX_LINES_DEFAULT,
    PER_LINE_CHARS,
    TTL_DEFAULT,
    GroupContextBuffer,
    _fmt_wall,
    _ttl,
    context_enabled,
    context_lines,
    group_context,
)

__all__ = [
    "MAX_CHARS_DEFAULT",
    "MAX_LINES_DEFAULT",
    "PER_LINE_CHARS",
    "TTL_DEFAULT",
    "GroupContextBuffer",
    "_fmt_wall",
    "_ttl",
    "context_enabled",
    "context_lines",
    "group_context",
]
