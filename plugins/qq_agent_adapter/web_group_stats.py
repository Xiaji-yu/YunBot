"""Group statistics aggregation and cache."""

from __future__ import annotations

import time

from plugins.qq_agent_adapter.web_common import logger
from plugins.qq_agent_adapter.web_state import _group_stats_cache

_GROUP_STATS_WORDS = 30

_GROUP_STATS_TTL = 60.0


async def _collect_group_stats(store, start, end) -> list[dict]:
    """一个窗口内的每群聚合（Top5 / 词 / 小时直方图）。"""
    from agentcore.groupstats import config as gs_config
    from agentcore.groupstats import tokenize as gs_tokenize

    groups: list[dict] = []
    totals = await store.group_totals(start, end)
    for row in totals:
        gid = str(row.get("group_id") or "")
        if not gid:
            continue
        top = await store.user_ranking(gid, start, end, gs_config.top_n())
        total = await store.window_total(gid, start, end)
        names = await store.nicknames(gid, start, end)
        # 多取一些再按内容词过滤：旧数据（改口径前落库）里的虚词不会占满 Top-N
        raw_words = await store.word_freq(
            gid, start, end, max(_GROUP_STATS_WORDS * 6, 180)
        )
        counts = dict(raw_words)
        words = [
            (w, counts[w])
            for w in gs_tokenize.filter_words(
                counts,
                gs_config.extra_stopwords(),
                limit=_GROUP_STATS_WORDS,
            )
        ]
        hist = await store.hour_histogram(gid, start, end)
        groups.append(
            {
                "group_id": gid,
                "msgs": int(row.get("msgs") or 0),
                "users": int(row.get("users") or 0),
                "window_total": total,
                "top": [
                    {
                        "user_id": r["user_id"],
                        "nickname": names.get(str(r["user_id"])) or "",
                        "msgs": int(r.get("msgs") or 0),
                        "pct": round(int(r.get("msgs") or 0) / total * 100, 1)
                        if total
                        else 0.0,
                    }
                    for r in top
                ],
                "words": [{"word": w, "count": c} for w, c in words],
                "hours": {str(h): n for h, n in sorted(hist.items())},
            }
        )
    return groups


async def build_group_stats() -> dict:
    """群发言统计只读数据：**上周（完整）+ 本周（进行中）**，每群 Top5/词云/直方图。

    与其它 api 面同门禁（Bearer + CIDR，见 mount_web 的 _auth）。响应只含
    **聚合数据**（条数/词频/名片快照）——不含消息正文，符合 web 面不变量。

    返回结构：
    - ``windows``：``[{key,label,start,end,groups}]``，key = last/current；
    - ``window`` / ``groups``：**上周**的旧字段（向后兼容旧脚本/旧页面）。

    统计未开启/无 store 时返回 enabled=False 的空结构（页面显示"未开启"，
    不是报错——与 build_settings 的降级口径一致）。
    """
    from agentcore.groupstats import config as gs_config
    from agentcore.groupstats import ranking

    out: dict = {
        "enabled": False,
        "window": None,
        "groups": [],
        "windows": [],
        "generated_at": time.time(),
    }
    if not gs_config.enabled():
        return out
    last_start, last_end = ranking.previous_week()
    cur_start, cur_end = ranking.current_week()
    out["enabled"] = True
    out["window"] = {"start": last_start.isoformat(), "end": last_end.isoformat()}
    out["windows"] = [
        {
            "key": "last",
            "label": "上周",
            "start": last_start.isoformat(),
            "end": last_end.isoformat(),
            "groups": [],
        },
        {
            "key": "current",
            "label": "本周（进行中）",
            "start": cur_start.isoformat(),
            "end": cur_end.isoformat(),
            "groups": [],
        },
    ]
    try:
        from nonebot import get_driver

        store = getattr(get_driver(), "_agent_group_stats_store", None)
        if store is None:
            return out  # 功能开着但 store 没装配（启动降级）：空 groups
        cache_key = (
            last_start.isoformat(),
            last_end.isoformat(),
            cur_start.isoformat(),
            cur_end.isoformat(),
        )
        now = time.monotonic()
        if (
            _group_stats_cache["store"] is store
            and _group_stats_cache["key"] == cache_key
            and now - _group_stats_cache["at"] < _GROUP_STATS_TTL
        ):
            cached = _group_stats_cache["value"]
            out["groups"] = cached["groups"]
            out["windows"][0]["groups"] = cached["windows"][0]["groups"]
            out["windows"][1]["groups"] = cached["windows"][1]["groups"]
            out["generated_at"] = time.time()
            return out
        last_groups = await _collect_group_stats(store, last_start, last_end)
        current_groups = await _collect_group_stats(store, cur_start, cur_end)
        out["groups"] = last_groups
        out["windows"][0]["groups"] = last_groups
        out["windows"][1]["groups"] = current_groups
        _group_stats_cache.update(at=now, store=store, key=cache_key, value=out)
    except Exception as e:
        # 取数失败不拖垮整个面：带上错误标记，页面其余部分照常渲染
        out["error"] = type(e).__name__
        logger.warning("build_group_stats failed", exc_info=True)
    return out
