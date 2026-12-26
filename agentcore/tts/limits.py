"""TTS 字符配额与冷却：跨进程原子预留，确定未合成时精确回滚。"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from agentcore.tz import day_key

logger = logging.getLogger(__name__)

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows 无 fcntl
    _fcntl = None

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_PROCESS_LOCK = threading.RLock()
_FCNTL_WARNED = False

# 冷却时间戳只服务当日配额；按用户上限保留，避免长生命周期进程被历史用户撑大。
_MAX_USER_ENTRIES = 4096


class UsageError(RuntimeError):
    """用量记录不可读/损坏；必须 fail-closed。"""


class LimitError(RuntimeError):
    """冷却或字符配额拒绝。"""

    def __init__(self, reason: str, retry_after: int = 0):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = max(0, int(retry_after))


@dataclass(frozen=True)
class Reservation:
    store: UsageStore
    day: str
    chars: int
    user_id: str
    group_id: str
    account_ts: float
    user_ts: float

    def release(self) -> None:
        self.store.release(self)


def _empty(day: str) -> dict:
    return {
        "version": 1,
        "day": day,
        "global_chars": 0,
        "group_chars": {},
        "last_account_ts": 0.0,
        "last_user_ts": {},
    }


def _nonnegative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _timestamp(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0
    )


def _validate(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise UsageError("TTS 用量结构损坏")
    if raw.get("version") != 1 or not isinstance(raw.get("day"), str):
        raise UsageError("TTS 用量版本或日期损坏")
    if not _nonnegative_int(raw.get("global_chars")):
        raise UsageError("TTS 全局计数损坏")
    groups = raw.get("group_chars")
    users = raw.get("last_user_ts")
    if not isinstance(groups, dict) or not isinstance(users, dict):
        raise UsageError("TTS 分组计数或冷却损坏")
    for key, value in groups.items():
        if not isinstance(key, str) or not _nonnegative_int(value):
            raise UsageError("TTS 群计数损坏")
    for key, value in users.items():
        if not isinstance(key, str) or not _timestamp(value):
            raise UsageError("TTS 用户冷却损坏")
    if not _timestamp(raw.get("last_account_ts")):
        raise UsageError("TTS 账号冷却损坏")
    return raw


def _trim_users(users: dict[str, float]) -> None:
    """仅淘汰最旧条目；同时间戳时淘汰字典里较早的条目，结果确定。"""
    while len(users) > _MAX_USER_ENTRIES:
        oldest = min(users, key=lambda key: (users[key], key))
        users.pop(oldest)


class UsageStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _load(self, today: str, *, reset_day: bool = True) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _empty(today)
        except Exception as exc:
            raise UsageError("TTS 用量读取失败") from exc
        data = _validate(raw)
        if reset_day and data["day"] != today:
            data["day"] = today
            data["global_chars"] = 0
            data["group_chars"] = {}
            # 冷却是日配额的一部分，跨日不能把昨天的冷却带到今天。
            data["last_account_ts"] = 0.0
            data["last_user_ts"] = {}
        _trim_users(data["last_user_ts"])
        return data

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_name(self.path.name + ".part")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _NOFOLLOW, 0o600)
        try:
            fchmod = getattr(os, "fchmod", None)
            if fchmod is not None:
                fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    @contextmanager
    def _locked(self):
        global _FCNTL_WARNED
        with _PROCESS_LOCK:
            if _fcntl is None:
                if not _FCNTL_WARNED:
                    logger.warning("TTS 用量：fcntl 不可用，退进程内锁")
                    _FCNTL_WARNED = True
                yield
                return
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            lock_path = self.path.with_name(self.path.name + ".lock")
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

    async def reserve_async(
        self,
        chars: int,
        *,
        user_id: str,
        group_id: str = "",
        account_cooldown: float = 0.0,
        user_cooldown: float = 0.0,
        group_daily_chars: int = 0,
        global_daily_chars: int = 0,
        now: float | None = None,
    ) -> Reservation:
        """事件循环入口：整段锁/读写/fsync 留在工作线程，进程内串行语义不变。"""
        task = asyncio.create_task(
            asyncio.to_thread(
                self.reserve,
                chars,
                user_id=user_id,
                group_id=group_id,
                account_cooldown=account_cooldown,
                user_cooldown=user_cooldown,
                group_daily_chars=group_daily_chars,
                global_daily_chars=global_daily_chars,
                now=now,
            )
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            # to_thread 取消只会丢弃 future，线程仍会写盘；等它完成并回滚，
            # 避免调用方已取消却留下无法定位的配额预留。
            reservation = await task
            try:
                await self.release_async(reservation)
            except UsageError:
                logger.warning("TTS 配额回滚失败（预留任务已取消）")
            raise

    def reserve(
        self,
        chars: int,
        *,
        user_id: str,
        group_id: str = "",
        account_cooldown: float = 0.0,
        user_cooldown: float = 0.0,
        group_daily_chars: int = 0,
        global_daily_chars: int = 0,
        now: float | None = None,
    ) -> Reservation:
        if chars <= 0:
            raise ValueError("chars must be positive")
        ts = time.time() if now is None else float(now)
        today = day_key(ts)
        with self._locked():
            data = self._load(today)
            last_account = float(data["last_account_ts"])
            if (
                account_cooldown > 0
                and last_account > 0
                and ts - last_account < account_cooldown
            ):
                raise LimitError(
                    "account_cooldown",
                    math.ceil(account_cooldown - (ts - last_account)),
                )
            last_user = float(data["last_user_ts"].get(user_id, 0.0))
            if user_cooldown > 0 and last_user > 0 and ts - last_user < user_cooldown:
                raise LimitError(
                    "user_cooldown",
                    math.ceil(user_cooldown - (ts - last_user)),
                )
            used_group = int(data["group_chars"].get(group_id, 0)) if group_id else 0
            if (
                group_id
                and group_daily_chars > 0
                and used_group + chars > group_daily_chars
            ):
                raise LimitError("group_daily_chars")
            used_global = int(data["global_chars"])
            if global_daily_chars > 0 and used_global + chars > global_daily_chars:
                raise LimitError("global_daily_chars")

            data["global_chars"] = used_global + chars
            if group_id:
                data["group_chars"][group_id] = used_group + chars
            data["last_account_ts"] = ts
            data["last_user_ts"][user_id] = ts
            _trim_users(data["last_user_ts"])
            try:
                self._save(data)
            except Exception as exc:
                raise UsageError("TTS 用量写入失败") from exc
            return Reservation(
                store=self,
                day=today,
                chars=chars,
                user_id=user_id,
                group_id=group_id,
                account_ts=ts,
                user_ts=ts,
            )

    async def release_async(self, reservation: Reservation) -> None:
        """与 :meth:`reserve_async` 同口径，回滚也不阻塞事件循环。"""
        await asyncio.to_thread(self.release, reservation)

    def release(self, reservation: Reservation) -> None:
        with self._locked():
            # 回滚要对照预留当日的记录；不能把跨日回滚写进今天的新配额。
            data = self._load(day_key(), reset_day=False)
            if data["day"] != reservation.day:
                return
            if data["day"] == reservation.day:
                data["global_chars"] = max(
                    0, int(data["global_chars"]) - reservation.chars
                )
                if reservation.group_id:
                    remaining = max(
                        0,
                        int(data["group_chars"].get(reservation.group_id, 0))
                        - reservation.chars,
                    )
                    if remaining:
                        data["group_chars"][reservation.group_id] = remaining
                    else:
                        data["group_chars"].pop(reservation.group_id, None)
            if float(data["last_account_ts"]) == reservation.account_ts:
                data["last_account_ts"] = 0.0
            if (
                float(data["last_user_ts"].get(reservation.user_id, 0.0))
                == reservation.user_ts
            ):
                data["last_user_ts"].pop(reservation.user_id, None)
            try:
                self._save(data)
            except Exception as exc:
                raise UsageError("TTS 用量回滚失败") from exc
