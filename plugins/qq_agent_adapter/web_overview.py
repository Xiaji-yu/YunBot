"""Runtime overview assembly with per-section failure isolation."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from agentcore.diagnostics import recent as _recent_events
from plugins.qq_agent_adapter.config_write import redact_model_spec
from plugins.qq_agent_adapter.web_state import _history_cache, _kb_stats_cache

_HISTORY_TTL = 60.0
_KB_STATS_TTL = 60.0


async def build_overview(
    pending_decisions: Callable[[], dict[str, Any]],
) -> dict:
    """汇总总览数据。任何一块取不到只记 ``errors``，绝不影响其他块与 HTTP 200。"""
    out: dict[str, Any] = {"generated_at": time.time(), "errors": []}

    def _fail(section: str, exc: Exception) -> None:
        out["errors"].append(f"{section}: {type(exc).__name__}")

    # LLM 主/备实时线路（刚加的能力，主页最该看的一项）
    try:
        from agentcore.skills.registry import get_shared_llm_client

        out["llm"] = get_shared_llm_client().model_status()
    except Exception as e:
        out["llm"] = None
        _fail("llm", e)

    # 协议端连接：reverse-WS 下 driver.bots 只含**已连接**的 bot，空 = 没连上
    try:
        from nonebot import get_driver

        driver = get_driver()
        out["bots"] = [
            {"self_id": str(sid)} for sid in (getattr(driver, "bots", None) or {})
        ]
    except Exception as e:
        out["bots"] = []
        _fail("bots", e)

    # 预算（今日 + 成本 + 限额；历史累计带 TTL 缓存）
    try:
        from agentcore.budget import get_budget

        b = get_budget()
        day = b.today()
        now = time.monotonic()
        if now - _history_cache["at"] > _HISTORY_TTL:
            total = b.total()
            # 先算后记账：total() 一抛就把「at=now + value=None」一起写进去，
            # 5s 轮询下预算块要闪一分钟「读取失败」且 today 数据陪着一起丢
            _history_cache["at"] = now
            _history_cache["value"] = total
        out["budget"] = {
            "today": day,
            "cost_today": b.estimate_cost(),
            "daily_tokens": b.daily_tokens,
            "enforce": b.enforce,
            "history": _history_cache["value"],
        }
        # 总览折线图：一次取 15 天，前端在 7/15 之间切换（不再追加请求）。
        try:
            out["budget"]["series"] = b.daily_series(15)
        except Exception as e:
            out["budget"]["series"] = []
            _fail("budget_series", e)
    except Exception as e:
        out["budget"] = None
        _fail("budget", e)

    # 组件：记忆后端 / 人格 / skill 数 / 知识库
    # key 先落默认值：取数失败时是 null 而不是"键不存在"（前端要能稳定渲染）
    out.setdefault("memory_backend", None)
    out.setdefault("skills", [])
    out.setdefault("persona_default", None)
    try:
        from nonebot import get_driver

        driver = get_driver()
        memory = getattr(driver, "_agent_memory", None)
        out["memory_backend"] = type(memory).__name__ if memory is not None else None
        engine = getattr(driver, "_agent_engine", None)
        skills = getattr(engine, "skills", None)
        out["skills"] = (
            [
                {"name": s.name, "permission": s.permission}
                for s in skills.skills.values()
            ]
            if skills is not None
            else []
        )
        pm = getattr(driver, "_agent_persona_manager", None)
        if pm is not None:
            default = pm.default()
            out["persona_default"] = default.name if default else None
        else:
            out["persona_default"] = None
    except Exception as e:
        _fail("components", e)

    try:
        from nonebot import get_driver

        kb = getattr(get_driver(), "_agent_kb", None)
        if kb is None:
            out["kb"] = None
        else:
            now = time.monotonic()
            if (
                _kb_stats_cache["kb"] is kb
                and now - _kb_stats_cache["at"] < _KB_STATS_TTL
            ):
                stats = _kb_stats_cache["value"]
            else:
                stats = await kb.stats()
                _kb_stats_cache.update(at=now, kb=kb, value=stats)
            out["kb"] = {"stats": stats, "describe": kb.describe()}
    except Exception as e:
        out["kb"] = None
        _fail("kb", e)

    # 运行时开关（这些函数本来就是调用时读 env，值即当前生效值）
    try:
        from plugins.qq_agent_adapter.group_context import context_enabled
        from plugins.qq_agent_adapter.pipeline import vision_enabled

        out["flags"] = {
            "group_context": context_enabled(),
            "vision": vision_enabled(),
        }
    except Exception as e:
        out["flags"] = None
        _fail("flags", e)

    # 待决定区（P4）：三类「发生了但没有结论」的悬空事项，单独成块——它们横跨
    # scheduler 与出站两个域，塞进上面任何一块都会破坏那一块的语义。取不到只进
    # errors，绝不影响其他块与 HTTP 200（与上面每一块同口径）。
    try:
        out["pending"] = pending_decisions()
    except Exception as e:
        out["pending"] = None
        _fail("pending", e)

    # L03：历史事件可能携带 LLM_MODEL 的 ``模型@端点``（含旧 QQ /model 写入
    # 事件），总览与设置页同口径：URL 类端点不回显。
    def _sanitize_event(event: dict) -> dict:
        clean = dict(event)
        if clean.get("key") == "LLM_MODEL" or clean.get("kind") == "model_switch":
            for field in ("old", "new"):
                if isinstance(clean.get(field), str):
                    clean[field] = redact_model_spec(clean[field])
        return clean

    out["recent_events"] = [_sanitize_event(e) for e in _recent_events(20)]
    return out
