"""同一聊天轮次的 TTS 使用标记。

ContextVar 持有可变 dict，让引擎内并行工具任务对父任务可见；布尔值在子任务
里重新绑定不会传播，会导致显式语音后自动语音再把确认文字读一遍。
"""

from __future__ import annotations

from contextvars import ContextVar

_turn_state: ContextVar[dict[str, bool] | None] = ContextVar(
    "tts_turn_state", default=None
)


def tts_turn_state() -> dict[str, bool]:
    """返回轮次状态容器；未进入聊天轮次时提供一次性空容器。"""
    state = _turn_state.get()
    return state if state is not None else {}


def tts_turn_var():
    return _turn_state


def begin_tts_turn() -> dict[str, bool]:
    return {"used": False}


def mark_tts_used() -> None:
    state = _turn_state.get()
    if state is not None:
        state["used"] = True


def tts_used_this_turn() -> bool:
    state = _turn_state.get()
    return bool(state and state.get("used"))
