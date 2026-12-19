"""Memory-nebula aggregation and item detail (counts/layout only)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from typing import Any

from plugins.qq_agent_adapter.web_common import logger
from plugins.qq_agent_adapter.web_state import _nebula_cache

_NEBULA_TTL = 60.0

_NEBULA_PER_SOURCE = 40

_NEBULA_MAX_CHUNKS = 3000


def _nebula_empty(reason: str) -> dict:
    """降级形状与正常响应**同构**（前端只写一套渲染），差别只在 errors。"""
    return {
        "generated_at": time.time(),
        "cache_ttl": _NEBULA_TTL,
        "tiers": [],
        "clusters": [],
        "points": [],
        "sampling": {
            "per_source_limit": _NEBULA_PER_SOURCE,
            "max_chunks": _NEBULA_MAX_CHUNKS,
            "shown": 0,
            "facts_per_user_limit": _NEBULA_PER_SOURCE,
            "facts_max": _NEBULA_MAX_CHUNKS,
            "facts_shown": 0,
        },
        "db": dict.fromkeys(
            (
                "facts",
                "kb_chunks",
                "kb_sources",
                "messages",
                "sessions",
                "users",
                "user_state",
                "group_persona",
                "dim",
            ),
            0,
        ),
        "errors": [reason],
    }


async def build_nebula(
    memory_store: Callable[[], Any],
    refresh: bool = False,
) -> dict:
    """记忆星云数据。**只出计数与布局**——正文/向量/群号一律不进响应体。

    任何失败都降级成 ``_nebula_empty[...]``（HTTP 仍 200）：星云是观赏面，
    不该因为一次聚合超时就让整个后台看起来坏了。
    """
    from agentcore.memory.nebula import build_payload

    now = time.monotonic()
    cached = _nebula_cache["value"]
    if not refresh and cached is not None and now - _nebula_cache["at"] < _NEBULA_TTL:
        return cached

    store = memory_store()
    if store is None:
        return _nebula_empty("memory_store_unavailable")
    try:
        inventory = await store.nebula_inventory(
            per_source_limit=_NEBULA_PER_SOURCE, max_chunks=_NEBULA_MAX_CHUNKS
        )
        payload = build_payload(
            inventory,
            cache_ttl=_NEBULA_TTL,
            per_source_limit=_NEBULA_PER_SOURCE,
            max_chunks=_NEBULA_MAX_CHUNKS,
        )
    except Exception as exc:
        logger.warning("nebula build failed: %s", type(exc).__name__)
        return _nebula_empty(f"nebula_unavailable:{type(exc).__name__}")

    _nebula_cache["at"] = now
    _nebula_cache["value"] = payload
    return payload


def _nebula_user_label(uid: str) -> str:
    """与 ``agentcore.memory.nebula._short_hash`` 同一算法：详情里的用户标签
    必须和图上簇标签对得上，否则用户不知道点的是谁。"""
    h = hashlib.blake2b(str(uid).encode("utf-8"), digest_size=8).hexdigest()
    return "用户 #" + h[:4]


async def build_nebula_item(
    memory_store: Callable[[], Any],
    kind: str,
    item_id: str | int,
) -> dict | None:
    """星云点选详情：**这是 web 面唯一的记忆正文出口**。

    聚合面（``build_nebula``）不含正文，点开某个点时才会走到这里。因此这里
    必须自己承担三道责任：kind 白名单、QQ 号不进响应体、审计留痕（只记
    kind + id，不记内容——``diagnostics`` 的纪律就是不存正文）。
    ``user`` 的 item_id 是不透明 token，不是 QQ 号。
    """
    if kind not in ("fact", "kb", "session", "user"):
        return None
    store = memory_store()
    if store is None:
        return None
    try:
        item = await store.nebula_item(kind, item_id)
    except Exception as exc:
        logger.warning("nebula item failed: %s", type(exc).__name__)
        return None
    if item is None:
        return None
    # 审计只记 kind + 标识：user 用不透明 token，fact/kb/session 用数字 id。
    audit_id = item.get("id", item_id)
    if kind != "user":
        try:
            audit_id = int(audit_id)
        except (TypeError, ValueError):
            pass
    try:
        from agentcore import diagnostics

        # 字段不能叫 kind：record(kind, **fields) 的形参就是 kind，重名会
        # TypeError 并被下面的 except 吞掉（审计静默失效，用例已锁）
        diagnostics.record("nebula_item_viewed", entry=kind, item_id=audit_id)
    except Exception:
        pass  # 审计失败不得挡住用户看自己的记忆
    uid = item.pop("user_id", None)
    if uid:
        item["user_label"] = _nebula_user_label(str(uid))
    return item
