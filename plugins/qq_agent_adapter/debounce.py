"""兼容旧导入路径：防抖实现已迁移到 ``plugins.agent_runtime.debounce``。"""

from plugins.agent_runtime.debounce import (
    Debouncer,
    trace,
    trace_enabled,
)

__all__ = ["Debouncer", "trace", "trace_enabled"]
