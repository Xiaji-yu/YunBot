"""群聊文档解析配额：每群每天 N 次（0 = 不限）。

为什么单独落盘而不走 budget：budget 记的是 token/金额，文档解析的滥用面
是「次数」——一份 200 页 PDF 与一份 2 页 PDF 的调用次数一样，但成本差十倍；
按次限流能挡住刷屏，成本仍由全局 budget 兜底。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import contextmanager

from agentcore.tz import day_key

from .config import quota_path

logger = logging.getLogger(__name__)

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows 无 fcntl，使用进程内锁兜底
    _fcntl = None

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_PROCESS_LOCK = threading.RLock()
_FCNTL_WARNED = False


class QuotaError(RuntimeError):
    """配额记录不可读/损坏；调用方必须 fail-closed，不能按空计数放行。"""


def _load() -> dict:
    path = quota_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as e:
        raise QuotaError("doc quota 读取失败") from e
    if not isinstance(raw, dict):
        raise QuotaError("doc quota 结构损坏")
    for day, bucket in raw.items():
        if not isinstance(day, str) or not isinstance(bucket, dict):
            raise QuotaError("doc quota 日期桶损坏")
        for group_id, count in bucket.items():
            if not isinstance(group_id, str):
                raise QuotaError("doc quota 群号损坏")
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise QuotaError("doc quota 计数损坏")
    return raw


def _save(data: dict) -> None:
    path = quota_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _NOFOLLOW, 0o600)
    try:
        fchmod = getattr(os, "fchmod", None)
        if fchmod is not None:
            fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


@contextmanager
def _locked():
    """串行化 read-check-consume；有 fcntl 时跨进程，否则退进程内锁。"""
    global _FCNTL_WARNED
    with _PROCESS_LOCK:
        if _fcntl is None:
            if not _FCNTL_WARNED:
                logger.warning(
                    "doc quota: fcntl unavailable, falling back to process-local lock"
                )
                _FCNTL_WARNED = True
            yield
            return
        path = quota_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_name(path.name + ".lock")
        fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | _NOFOLLOW, 0o600)
        try:
            fchmod = getattr(os, "fchmod", None)
            if fchmod is not None:
                fchmod(fd, 0o600)
            _fcntl.flock(fd, _fcntl.LOCK_EX)
            try:
                yield
            finally:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
        finally:
            os.close(fd)


def used(group_id: str, day: str | None = None) -> int:
    day = day or day_key()
    raw = _load().get(day, {})
    return int(raw.get(str(group_id), 0))


def check(group_id: str, limit: int, day: str | None = None) -> tuple[bool, int]:
    """返回 (是否还能解析, 今天已用次数)。limit<=0 表示不限。

    损坏/不可读时按已用完处理；调用方需要具体原因时用 ``consume_if_allowed``
    捕获 ``QuotaError``。
    """
    try:
        count = used(group_id, day)
    except QuotaError:
        return False, 0
    if limit <= 0:
        return True, count
    return count < limit, count


def consume(group_id: str, day: str | None = None) -> int:
    """记一次解析，返回记完后的次数。只保留当天数据，避免文件无限增长。"""
    day = day or day_key()
    with _locked():
        return _consume_locked(group_id, day)


def _consume_locked(group_id: str, day: str) -> int:
    data = _load()
    today = {day: data.get(day, {})} if day in data else {day: {}}
    bucket = today[day]
    value = int(bucket.get(str(group_id), 0)) + 1
    bucket[str(group_id)] = value
    _save(today)
    return value


def consume_if_allowed(
    group_id: str, limit: int, day: str | None = None
) -> tuple[bool, int]:
    """原子地检查并消费一次；limit<=0 仍记账，损坏时抛 QuotaError。"""
    day = day or day_key()
    with _locked():
        count = used(group_id, day)
        if limit > 0 and count >= limit:
            return False, count
        return True, _consume_locked(group_id, day)


def refund(group_id: str, day: str | None = None) -> int:
    """返还一次未成功完成的解析配额；不会低于 0。"""
    day = day or day_key()
    with _locked():
        data = _load()
        today = {day: data.get(day, {})} if day in data else {day: {}}
        bucket = today[day]
        key = str(group_id)
        value = max(0, int(bucket.get(key, 0)) - 1)
        if value:
            bucket[key] = value
        else:
            bucket.pop(key, None)
        _save(today)
        return value
