"""主动联系的纯时间守卫与文本策略。"""

from __future__ import annotations

import datetime as dt
import logging

from agentcore import tz
from agentcore.scheduler.nudge_config import (
    _BUSY_RE,
    _CONTROL_CHAR_RE,
    _NICKNAME_RES,
    NudgeConfig,
    _minutes,
)

# 与旧模块保持同一 logger 名称，日志过滤和 caplog 约定不变。
logger = logging.getLogger("agentcore.scheduler.nudge")


# ---------------------------------------------------------------------------
# 纯函数：时间守卫 / 文本截断


def _local(ts: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(float(ts), tz.zoneinfo())


def in_quiet(cfg: NudgeConfig, ts: float) -> bool:
    """该时刻是否落在静默时段内（支持 23:30→10:00 这类跨零点窗口）。

    ``quiet_start == quiet_end`` 视为**没有静默时段**。按 ``cur >= start or
    cur < end`` 判定会把相等算成"全天静默"，而 Web 上把两个时刻填成一样正是
    用户表达"不要静默"的最自然方式；误判的后果是主动消息永远不发、``next_run``
    被一圈圈推到几天后。
    """
    cur = _local(ts).hour * 60 + _local(ts).minute
    start, end = cfg.quiet_window()
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def quiet_end_ts(cfg: NudgeConfig, ts: float) -> float:
    """ts 所在（或下一个）静默窗口的结束时刻。"""
    now = _local(ts)
    end_h, end_m = divmod(_minutes(cfg.quiet_end), 60)
    candidate = now.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
    if candidate <= now:
        candidate += dt.timedelta(days=1)
    return candidate.timestamp()


# 晚睡窗口的合理上限：它要覆盖的是「深夜尾巴」，超过半天就一定把白天工作时间
# 也算成「刚熬夜」——那是自相矛盾的配置，不是保护。
_LATE_NIGHT_MAX_MINUTES = 12 * 60
_late_night_warned = False


def after_late_night(cfg: NudgeConfig, ts: float) -> bool:
    """该时刻是否落在"凌晨窗口"内（``late_night_after`` → ``quiet_end``）。

    语义是"你刚熬到这么晚"，所以窗口右边界是静默结束：12:00 说话不算晚睡，
    23:50 说话则由静默时段本身挡住（不需要再叠一层保护）。

    ``late_night_after`` 晚于 ``quiet_end`` 时（如 quiet 23:00→00:30 配
    late_night_after 01:00）跨零点解读会把它摊成 23.5 小时，正午发言也被当成
    "刚熬夜"而白等 6 小时。窗口超过 _LATE_NIGHT_MAX_MINUTES 即判为矛盾配置：
    告警一次后按"没有晚睡保护"处理（fail-open，比乱推迟 6 小时好）。
    """
    global _late_night_warned
    cur = _local(ts).hour * 60 + _local(ts).minute
    start = _minutes(cfg.late_night_after)
    end = _minutes(cfg.quiet_end)
    if start == end:
        return False
    if start < end:
        inside = start <= cur < end
    else:
        span = (24 * 60 - start) + end
        if span > _LATE_NIGHT_MAX_MINUTES:
            if not _late_night_warned:
                _late_night_warned = True
                logger.warning(
                    "nudge: late_night_after(%s) 晚于 quiet_end(%s)，"
                    "晚睡窗口被解读成 %s 小时（自相矛盾），已按无晚睡保护处理",
                    cfg.late_night_after,
                    cfg.quiet_end,
                    round(span / 60, 1),
                )
            return False
        inside = cur >= start or cur < end
    return inside


def earliest_allowed(cfg: NudgeConfig, ts: float, last_user: float | None) -> float:
    """把计划时刻推到"允许发送"的最早位置。

    两条约束可能互相触发（晚睡保护的 6 小时落点仍在静默时段内），因此用有界
    循环反复推后而不是一次性判断——上限 6 次足以覆盖任何合法配置组合。
    """
    for _ in range(6):
        if in_quiet(cfg, ts):
            ts = quiet_end_ts(cfg, ts)
            continue
        if (
            last_user is not None
            and after_late_night(cfg, last_user)
            and ts < last_user + cfg.late_night_extra_seconds
        ):
            ts = last_user + cfg.late_night_extra_seconds
            continue
        break
    return ts


def clip_at_sentence(text: str, limit: int) -> str:
    """按句子边界截断到 limit 字；找不到边界才硬截（不切半句）。

    与 persona growth 的 `_clip_at_sentence` 同款问题：主动消息被裸切片成
    "我昨天看到个特别…" 比长一点更难读。
    """
    text = (text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    window = text[:limit]
    cut = -1
    for i, ch in enumerate(window):
        if ch in "。！？!?，,":
            cut = i
    if cut >= max(1, int(limit * 0.5)):
        return window[: cut + 1].strip()
    return window.strip()


def nickname_from_facts(facts) -> str:
    """从长期事实里取称呼；取不到返回空串（由调用方回落默认值）。

    ``store.list_facts`` 的契约是 **``list[str]``**（事实正文，最新优先）；
    dict 形态（``{"content": ...}``）也容忍——2026-10-23 线上实测：按 dict
    读会 ``AttributeError: 'str' object has no attribute 'get'``，
    把一次主动搭话整个炸掉（`/nudge run` 直接报错给用户）。
    """
    for item in facts or []:
        if isinstance(item, dict):
            content = str(item.get("content") or "")
        else:
            content = str(item or "")
        content = _CONTROL_CHAR_RE.sub("", content).strip()
        if not content:
            continue
        for pattern in _NICKNAME_RES:
            m = pattern.search(content)
            if m:
                name = m.group(1).strip("。，、；：！? ")
                if name:
                    return name[:12]
    return ""


def is_busy_reply(text: str) -> bool:
    return bool(_BUSY_RE.search(text or ""))
