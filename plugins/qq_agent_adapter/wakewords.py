"""兼容旧导入路径：唤醒词实现已迁移到 ``plugins.agent_runtime.wakewords``。"""

from plugins.agent_runtime.wakewords import (
    load_wake_words,
    match_wake_word,
    strip_wake_word,
)

__all__ = ["load_wake_words", "match_wake_word", "strip_wake_word"]
