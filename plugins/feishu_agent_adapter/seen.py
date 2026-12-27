"""飞书入站事件幂等：仅持久化标识与状态，不保存消息正文。

dedup 是执行闸门，不是消息队列：``inflight`` 在进程崩溃后不会自动补跑。
SQLite 唯一键负责跨线程/跨进程的单次 claim；任何存储异常都由调用方
fail-closed，不能退回内存去重后继续处理。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path("data/state/feishu_seen.sqlite3")
TTL_SECONDS = 24 * 60 * 60
MAX_RECORDS = 10_000
CLEANUP_INTERVAL_SECONDS = 5 * 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS feishu_seen (
    app_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('inflight', 'done')),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (app_id, event_type, event_id)
)
"""


class SeenBackend(Protocol):
    """transport 依赖的最小去重接口，便于注入故障替身。"""

    def claim(self, app_id: str, event_type: str, event_id: str) -> bool: ...

    def done(self, app_id: str, event_type: str, event_id: str) -> None: ...

    def release(self, app_id: str, event_type: str, event_id: str) -> None: ...


class MissingEventIdentity(ValueError):
    """入站事件没有可用的事件标识，无法安全去重。"""


def event_key(
    inbound: Any, app_id: str, event_type: str = "message"
) -> tuple[str, str, str]:
    """提取去重键；chat_id 与消息正文均不进入键。"""

    def get(key: str, default: Any = None) -> Any:
        if isinstance(inbound, dict):
            return inbound.get(key, default)
        return getattr(inbound, key, default)

    event_id = str(get("id", "") or get("message_id", "") or "").strip()
    if not event_id:
        raise MissingEventIdentity("missing event id")
    return str(app_id), str(event_type), event_id


class SeenStore:
    """线程安全的 SQLite 事件状态存储；写失败抛异常，由 transport 丢弃事件。"""

    def __init__(
        self,
        app_id: str,
        *,
        db_path: str | Path | None = None,
        ttl_seconds: float = TTL_SECONDS,
        max_records: int = MAX_RECORDS,
        cleanup_interval_seconds: float = CLEANUP_INTERVAL_SECONDS,
        clock: Callable[[], float] | None = None,
    ):
        self.app_id = str(app_id)
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.ttl_seconds = ttl_seconds
        self.max_records = max_records
        self.cleanup_interval_seconds = cleanup_interval_seconds
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._next_cleanup = 0.0
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db_path.parent.chmod(0o700)
        try:
            self._connect()
        except sqlite3.DatabaseError as exc:
            # 只有文件损坏才隔离；锁定/权限/WAL 错误必须保留原文件并失败。
            code = getattr(exc, "sqlite_errorcode", 0) or 0
            message = str(exc).lower()
            if (code & 0xFF) not in {11, 26} and not any(
                marker in message for marker in ("not a database", "malformed")
            ):
                raise
            self._quarantine()
            self._connect()
        try:
            self.clean()
        except BaseException:
            self.close()
            raise

    def _connect(self) -> None:
        # 先以 0600 创建普通文件，再让 SQLite 打开；避免继承宽权限的 umask。
        fd = os.open(
            self.db_path,
            os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            fchmod = getattr(os, "fchmod", None)
            if fchmod is not None:
                fchmod(fd, 0o600)
        finally:
            os.close(fd)
        db = sqlite3.connect(
            self.db_path,
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        try:
            mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise sqlite3.OperationalError("WAL unavailable")
            db.execute("PRAGMA busy_timeout=5000")
            db.execute(_SCHEMA)
        except BaseException:
            db.close()
            raise
        self._db = db

    def _guard(self, operation: Callable[[sqlite3.Connection], Any]) -> Any:
        with self._lock:
            db = self._db
            if db is None:
                raise sqlite3.OperationalError("seen store is closed")
            try:
                return operation(db)
            except (sqlite3.Error, OSError) as exc:
                # 只记类型，SQLite 错误正文可能含任意外部标识。
                logger.warning("飞书事件去重存储失败（%s）", type(exc).__name__)
                raise

    def _maybe_clean(self, now: float) -> None:
        if now < self._next_cleanup:
            return
        self.clean(now=now)
        self._next_cleanup = now + self.cleanup_interval_seconds

    def clean(self, *, now: float | None = None) -> None:
        """删除过期记录，并把总量裁剪到上限（同时间保留最新记录）。"""

        def _clean(db: sqlite3.Connection) -> None:
            wall = self._clock() if now is None else now
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "DELETE FROM feishu_seen WHERE created_at <= ?",
                    (wall - self.ttl_seconds,),
                )
                if self.max_records > 0:
                    db.execute(
                        "DELETE FROM feishu_seen WHERE rowid NOT IN "
                        "(SELECT rowid FROM feishu_seen "
                        "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                        (self.max_records,),
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

        self._guard(_clean)
        self._next_cleanup = (self._clock() if now is None else now) + (
            self.cleanup_interval_seconds
        )

    def claim(self, app_id: str, event_type: str, event_id: str) -> bool:
        """原子领取事件；重复返回 False，存储失败抛异常。"""
        key = (str(app_id), str(event_type), str(event_id))

        def _claim(db: sqlite3.Connection) -> bool:
            self._maybe_clean(self._clock())
            now = self._clock()
            cursor = db.execute(
                "INSERT OR IGNORE INTO feishu_seen "
                "(app_id, event_type, event_id, state, created_at, updated_at) "
                "VALUES (?, ?, ?, 'inflight', ?, ?)",
                (*key, now, now),
            )
            if self.max_records > 0:
                db.execute(
                    "DELETE FROM feishu_seen WHERE rowid NOT IN "
                    "(SELECT rowid FROM feishu_seen "
                    "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                    (self.max_records,),
                )
            return cursor.rowcount == 1

        return bool(self._guard(_claim))

    def _finish(self, state: str, app_id: str, event_type: str, event_id: str) -> None:
        key = (str(app_id), str(event_type), str(event_id))

        def _finish(db: sqlite3.Connection) -> None:
            db.execute(
                "UPDATE feishu_seen SET state = ?, updated_at = ? "
                "WHERE app_id = ? AND event_type = ? AND event_id = ? "
                "AND state = 'inflight'",
                (state, self._clock(), *key),
            )

        self._guard(_finish)

    def done(self, app_id: str, event_type: str, event_id: str) -> None:
        """handler 正常返回后标记完成；已 done 的事件绝不重新执行。"""
        self._finish("done", app_id, event_type, event_id)

    def release(self, app_id: str, event_type: str, event_id: str) -> None:
        """handler 尚未产生副作用就异常时释放，允许下一次投递重新 claim。"""
        key = (str(app_id), str(event_type), str(event_id))

        def _release(db: sqlite3.Connection) -> None:
            db.execute(
                "DELETE FROM feishu_seen "
                "WHERE app_id = ? AND event_type = ? AND event_id = ? "
                "AND state = 'inflight'",
                key,
            )

        self._guard(_release)

    def close(self) -> None:
        with self._lock:
            db, self._db = self._db, None
            if db is not None:
                try:
                    db.close()
                except sqlite3.Error as exc:
                    logger.warning("飞书事件去重存储关闭失败（%s）", type(exc).__name__)

    def _quarantine(self) -> None:
        quarantined = self.db_path.with_name(
            f"{self.db_path.name}.corrupt-{time.time_ns()}"
        )
        os.replace(self.db_path, quarantined)
        for suffix in ("-wal", "-shm"):
            sidecar = self.db_path.with_name(self.db_path.name + suffix)
            if sidecar.exists():
                sidecar.unlink()
        logger.warning("飞书事件去重文件已损坏，隔离为 %s", quarantined.name)
