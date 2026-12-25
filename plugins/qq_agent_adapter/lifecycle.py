"""兼容旧导入路径：停机编排已迁移到 ``plugins.agent_runtime.lifecycle``。"""

from plugins.agent_runtime import lifecycle as _runtime
from plugins.agent_runtime.lifecycle import (
    ShutdownReport,
    _env_float,
    _flush_timeout,
    _memory_aclose,
    _noop,
    _report_path,
    _shutdown_budget,
    _ShutdownContext,
    _supports_deadline,
    shutdown_agent,
)

logger = _runtime.logger

__all__ = [
    "ShutdownReport",
    "_ShutdownContext",
    "_env_float",
    "_flush_timeout",
    "_memory_aclose",
    "_noop",
    "_report_path",
    "_shutdown_budget",
    "_supports_deadline",
    "logger",
    "shutdown_agent",
]
