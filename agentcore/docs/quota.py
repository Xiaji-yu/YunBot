"""群聊文档解析配额：每群每天 N 次（0 = 不限）。

为什么单独落盘而不走 budget：budget 记的是 token/金额，文档解析的滥用面
是「次数」——一份 200 页 PDF 与一份 2 页 PDF 的调用次数一样，但成本差十倍；
按次限流能挡住刷屏，成本仍由全局 budget 兜底。
"""

from __future__ import annotations

import json
import logging
import os

from agentcore.tz import day_key

from .config import quota_path

logger = logging.getLogger(__name__)


def _load() -> dict:
    path = quota_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        logger.warning("doc quota 读取失败，按空计数处理", exc_info=True)
        return {}
    return raw if isinstance(raw, dict) else {}


def _save(data: dict) -> None:
    path = quota_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def used(group_id: str, day: str | None = None) -> int:
    day = day or day_key()
    raw = _load().get(day, {})
    try:
        return int(raw.get(str(group_id), 0))
    except (TypeError, ValueError):
        return 0


def check(group_id: str, limit: int, day: str | None = None) -> tuple[bool, int]:
    """返回 (是否还能解析, 今天已用次数)。limit<=0 表示不限。"""
    count = used(group_id, day)
    if limit <= 0:
        return True, count
    return count < limit, count


def consume(group_id: str, day: str | None = None) -> int:
    """记一次解析，返回记完后的次数。只保留当天数据，避免文件无限增长。"""
    day = day or day_key()
    data = _load()
    # 只留当天：跨天自动归零，不用定时任务
    today = {day: data.get(day, {})} if day in data else {day: {}}
    bucket = today[day]
    try:
        value = int(bucket.get(str(group_id), 0)) + 1
    except (TypeError, ValueError):
        value = 1
    bucket[str(group_id)] = value
    _save(today)
    return value
