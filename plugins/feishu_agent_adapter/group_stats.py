"""飞书群统计命令：/发言榜、/词云（复用 agentcore 数据与渲染）。"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from agentcore import groupstats
from agentcore.groupstats import ranking, review
from agentcore.groupstats import tokenize as gs_tokenize
from agentcore.render.cloud import render_cloud_png
from agentcore.render.rank import RankRow, render_rank_png
from agentcore.render.review import render_review_png

from . import outbound
from .outbound_queue import OutboundQueueFull

logger = logging.getLogger(__name__)

_MIN_USERS = 3
_MIN_MSGS = 10
_THIS_WEEK_HINTS = ("本周", "这周", "current")
_cooldowns: dict[str, float] = {}


def _wants_current_week(text: str) -> bool:
    return any(text.startswith(h) or f" {h}" in text for h in _THIS_WEEK_HINTS)


def _cooling_down(group_id: str) -> bool:
    seconds = groupstats.cooldown()
    if seconds <= 0:
        return False
    now = time.monotonic()
    until = _cooldowns.get(group_id, 0.0)
    if now < until:
        return True
    _cooldowns[group_id] = now + seconds
    if len(_cooldowns) > 512:
        for key in [key for key, value in _cooldowns.items() if value < now]:
            del _cooldowns[key]
    return False


async def _rank_png(store: Any, group_id: str, start, end, title: str):
    top_n = groupstats.top_n()
    rows = await store.user_ranking(group_id, start, end, top_n)
    if len(rows) < _MIN_USERS:
        return None, "人数太少"
    total = await store.window_total(group_id, start, end)
    if total < _MIN_MSGS:
        return None, "条数太少"
    prev_start = start - timedelta(days=7)
    prev_rows = await store.user_ranking(
        group_id, prev_start, prev_start + timedelta(days=6), top_n
    )
    entries, _ = ranking.build_leaderboard(rows, prev_rows, top_n, total=total)
    names = await store.nicknames(group_id, start, end)
    hist = await store.hour_histogram(group_id, start, end)
    card_rows = [
        RankRow(
            rank=entry.rank,
            nickname=names.get(entry.user_id) or entry.user_id,
            msgs=entry.msgs,
            pct=entry.pct,
            is_new=entry.is_new,
            delta=entry.delta,
        )
        for entry in entries
    ]
    png = await asyncio.to_thread(
        render_rank_png,
        title,
        card_rows,
        total=total,
        peak_text=ranking.fmt_peak(ranking.peak_hour(hist)),
    )
    return png, None if png else "渲染失败"


async def _cloud_png(store: Any, group_id: str, start, end, title: str):
    limit = groupstats.words()
    raw = await store.word_freq(group_id, start, end, max(limit * 6, 180))
    counts = dict(raw)
    words = [
        (word, counts[word])
        for word in gs_tokenize.filter_words(
            counts, groupstats.extra_stopwords(), limit=limit
        )
    ]
    if not words:
        return None, "没有可统计的词", []
    png = await asyncio.to_thread(render_cloud_png, title, words, max_words=limit)
    return png, None if png else "渲染失败", words


def _rank_text(rows: list[dict], total: int) -> str:
    lines = [f"发言榜（共 {total} 条）："]
    for index, row in enumerate(rows, 1):
        lines.append(f"{index}. {row.get('user_id')}：{row.get('msgs')} 条")
    return "\n".join(lines)


def _cloud_text(words: list[tuple[str, int]]) -> str:
    return "群聊词云：" + "、".join(f"{word}({count})" for word, count in words)


async def _send_image(
    channel: Any,
    *,
    user_id: str,
    group_id: str | None,
    png: bytes,
    outbound_queue: Any = None,
):
    if outbound_queue is None:
        return await outbound.send_image(
            channel, user_id=user_id, group_id=group_id, image=png
        )
    from .handler import chat_key

    return await outbound_queue.submit(
        chat_key(user_id, group_id),
        lambda: outbound.send_image(
            channel, user_id=user_id, group_id=group_id, image=png
        ),
    )


async def handle_command(
    parsed: Any,
    *,
    channel: Any,
    store: Any,
    outbound_queue: Any = None,
) -> str | None:
    """执行群统计命令；返回 None 表示已发图或结果不确定，不要再发文本。"""
    group_id = str(parsed.group_id or "")
    if store is None or not groupstats.enabled():
        return "发言统计未开启（AGENT_GROUP_STATS=0）。"
    if _cooling_down(group_id):
        return f"榜图每 {groupstats.cooldown()}s 最多刷新一次。"
    if parsed.command == "/词云":
        start, end = ranking.rolling_7d()
        title = f"群聊词云 | {ranking.fmt_range(start, end)}"
        png, why, cloud_words = await _cloud_png(store, group_id, start, end, title)
        fallback = _cloud_text(cloud_words) if png is None else ""
    else:
        start, end = (
            ranking.current_week()
            if _wants_current_week(parsed.text)
            else ranking.previous_week()
        )
        title = f"发言榜 | {ranking.fmt_range(start, end)}"
        png, why = await _rank_png(store, group_id, start, end, title)
        total = await store.window_total(group_id, start, end)
        rows = await store.user_ranking(group_id, start, end, groupstats.top_n())
        fallback = _rank_text(rows, total)
    if png is None:
        return (
            f"这段时间的群数据还太少（{why}），再等等。" if not fallback else fallback
        )
    try:
        outcome = await _send_image(
            channel,
            user_id=parsed.user_id,
            group_id=parsed.group_id,
            png=png,
            outbound_queue=outbound_queue,
        )
    except OutboundQueueFull:
        logger.warning("飞书群统计图片出站队列已满/关闭，降级文本")
        return fallback or "群统计图发送失败，请稍后再试。"
    if outcome.sent:
        return None
    if outcome.uncertain:
        logger.info("飞书群统计图片投递不确定，不重发（%s）", outcome.detail)
        return None
    logger.warning("飞书群统计图片发送失败，降级文本（%s）", outcome.detail)
    return fallback or "群统计图发送失败，请稍后再试。"


# ---------------------------------------------------------------- 个人点评

_review_cooldowns: dict[str, float] = {}


def _review_text(start, end, facts: dict, comment: str) -> str:
    lines = [
        f"你的群周报（{ranking.fmt_range(start, end)}）：",
        (
            f"{facts.get('msgs') or 0} 条 · {facts.get('chars') or 0} 字 · "
            f"第 {facts.get('rank') or 0}/{facts.get('users') or 0} 名 · "
            f"活跃 {facts.get('days') or 0} 天 · 最热 {facts.get('peak_text') or '数据不足'}"
        ),
    ]
    if comment:
        lines.append(f"锐评：{comment}")
    return "\n".join(lines)


async def _send_review_card(
    channel: Any,
    *,
    user_id: str,
    group_id: str,
    start,
    end,
    facts: dict,
    comment: str,
    outbound_queue: Any = None,
) -> str:
    title = f"我的群周报 | {ranking.fmt_range(start, end)}"
    png = await asyncio.to_thread(
        render_review_png,
        title,
        facts,
        comment,
        words=list(facts.get("words") or []),
        words_label="群话题",
    )
    if png is None:
        return _review_text(start, end, facts, comment)
    try:
        outcome = await _send_image(
            channel,
            user_id=user_id,
            group_id=group_id,
            png=png,
            outbound_queue=outbound_queue,
        )
    except OutboundQueueFull:
        logger.warning("飞书个人点评图片出站队列已满/关闭，降级文本")
        return _review_text(start, end, facts, comment)
    if outcome.sent:
        return "已经做好你的群周报卡片了，看图～"
    if outcome.uncertain:
        return "卡片已发送（投递状态不确定，没收到就稍后再试一次）。"
    return _review_text(start, end, facts, comment)


async def _handle_review(
    store: Any,
    llm: Any,
    channel: Any,
    window: str,
    user_id: str,
    group_id: str | None,
    outbound_queue: Any = None,
) -> str:
    if group_id is None:
        return "这是群功能：在群聊里 @ 我并说「点评我一下」，才能看你的群周报。"
    if store is None or not groupstats.enabled():
        return "发言统计未开启（AGENT_GROUP_STATS=0）。"
    gid, uid = str(group_id), str(user_id)
    seconds = groupstats.review_cooldown()
    key = f"{gid}:{uid}"
    now = time.monotonic()
    if seconds > 0 and now < _review_cooldowns.get(key, 0.0):
        return f"点评每 {seconds}s 最多一次，稍后再来。"
    if seconds > 0:
        _review_cooldowns[key] = now + seconds
    if len(_review_cooldowns) > 512:
        for old_key in [k for k, value in _review_cooldowns.items() if value < now]:
            del _review_cooldowns[old_key]

    current_week = str(window or "").startswith(("本周", "这周", "current"))
    start, end = ranking.current_week() if current_week else ranking.previous_week()
    try:
        stats = await store.user_window_stats(gid, uid, start, end)
        if int(stats.get("msgs") or 0) < groupstats.review_min_msgs():
            return f"上周你在群里发言较少（{stats.get('msgs') or 0} 条），咱不评价。"
        cached = None if current_week else await store.get_review(gid, start, uid)
        if cached is not None:
            return await _send_review_card(
                channel,
                user_id=uid,
                group_id=gid,
                start=start,
                end=end,
                facts=cached.get("stats") or stats,
                comment=cached.get("text") or "",
                outbound_queue=outbound_queue,
            )
        names = await store.nicknames(gid, start, end)
        raw_words = await store.word_freq(gid, start, end, 60)
        words = gs_tokenize.filter_words(
            [word for word, _ in raw_words],
            groupstats.extra_stopwords(),
            limit=10,
        )
        hist = await store.user_hour_histogram(gid, uid, start, end)
        facts = {
            "nickname": names.get(uid) or "",
            "msgs": stats.get("msgs") or 0,
            "chars": stats.get("chars") or 0,
            "rank": stats.get("rank") or 0,
            "users": stats.get("users") or 0,
            "days": stats.get("days") or 0,
            "peak_text": ranking.fmt_peak(ranking.peak_hour(hist)),
            "words": words,
        }
        comment = await review.generate(
            llm, facts, max_chars=groupstats.review_max_chars()
        )
        if comment:
            await store.upsert_review(gid, start, uid, comment, dict(facts))
        return await _send_review_card(
            channel,
            user_id=uid,
            group_id=gid,
            start=start,
            end=end,
            facts=facts,
            comment=comment or "",
            outbound_queue=outbound_queue,
        )
    except Exception:
        logger.exception("飞书个人点评流程失败")
        return "点评生成失败了，稍后再试。"


def register_review_skill(
    registry: Any,
    store: Any,
    llm: Any,
    channel_getter,
    outbound_queue: Any = None,
) -> None:
    """注册飞书版 ``my_group_review``：只评当前会话用户。"""

    @registry.register(
        "my_group_review",
        "查看/生成自己的群发言周点评（LLM 锐评，渲染成卡片图）。"
        "用户说『点评我一下』『我这周表现如何』『锐评我』『我的群周报』时调用。"
        "仅群聊可用；默认上一个完整周；上周发言不足 10 条不评。",
        {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string",
                    "description": "可选：传『本周』看进行中的周；不传=上一个完整周",
                }
            },
            "required": [],
        },
        permission="public",
        group_member_allowed=True,
        platforms=frozenset({"feishu"}),
        merge_platforms=True,
    )
    async def my_group_review_skill(
        window: str = "", user_id: str = "", group_id: str | None = None
    ) -> str:
        channel = channel_getter()
        if channel is None:
            return "飞书通道尚未就绪，请稍后再试。"
        return await _handle_review(
            store, llm, channel, window, user_id, group_id, outbound_queue
        )
