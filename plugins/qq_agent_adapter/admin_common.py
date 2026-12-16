"""管理命令共享的纯 helper。"""

from __future__ import annotations

import logging

from nonebot.adapters.onebot.v11 import MessageEvent

from . import _get_driver

logger = logging.getLogger("plugins.qq_agent_adapter.admin")


def _live_registry():
    """取启动时注入的 live registry。

    「from agentcore.skills import registry」会在 import 时捕获单例，而插件启动
    阶段会 swap 成真实实例（`_skill_mod.registry = skill_registry`），捕获到的
    是空注册表。这里从 driver 上读真实 engine.skills，避免陈旧引用。
    """
    engine = getattr(_get_driver(), "_agent_engine", None)
    if engine is not None and getattr(engine, "skills", None) is not None:
        return engine.skills
    # 兜底：取模块级单例（用 importlib 绕过包 __init__ 对子模块名的遮蔽）
    import importlib

    return importlib.import_module("agentcore.skills.registry").registry


def _not_self_message(event: MessageEvent) -> bool:
    """排除 bot 自身消息（协议端上报自身消息时回传的事件，user_id == self_id）。

    评审 L-2：与 matcher._is_self_message 同一判据；matcher 无法反向 import，
    此处独立实现（判据两行，不值得引入模块耦合）。
    """
    self_id = str(getattr(event, "self_id", "") or "")
    return not (self_id and str(event.get_user_id()) == self_id)


def _skill_arg(raw: str, command_words: set[str]) -> str:
    """从消息文本剥掉命令词后取第一个参数；无参数返回空串。

    旧实现取 parts[-1]：`/skill install`（缺参）会静默去找名为 "install"
    的技能，`/skill install a b` 会装成 b。
    """
    tokens = [
        t.strip().lstrip("@")
        for t in (raw or "").split()
        if t not in command_words and t.lower() not in command_words
    ]
    return tokens[0] if tokens else ""
