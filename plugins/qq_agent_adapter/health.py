"""轻量健康心跳：把进程身份与关键组件状态写到 ``data/state/health.json``。

设计约束：

- 不监听网络端口；只落 0600 本地文件，供 ``scripts/health_check.py`` 与更新脚本读取。
- 周期任务只做标量检查：OneBot 是否已连接、Web 是否挂载、DB ``SELECT 1``、
  scheduler 是否启动且未在 drain。
- 写入失败只告警：心跳缺失让外部健康检查失败，但不应拖垮 bot 主循环。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from agentcore import build_info

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data/state/health.json"
_DB_PROBE_TIMEOUT = 5.0


def _env_interval() -> float:
    raw = (os.getenv("AGENT_HEALTH_INTERVAL") or "").strip()
    try:
        value = float(raw) if raw else 5.0
    except ValueError:
        value = 5.0
    if not math.isfinite(value) or value <= 0:
        return 5.0
    return value


class HealthMonitor:
    """周期采样关键组件并原子写心跳文件。"""

    def __init__(
        self,
        *,
        driver: Any = None,
        memory: Any = None,
        scheduler: Any = None,
        interval: float | None = None,
        path: Path | None = None,
    ) -> None:
        self._driver = driver
        self._memory = memory
        self._scheduler = scheduler
        self._interval = interval if interval and interval > 0 else _env_interval()
        self._path = path or DEFAULT_PATH
        self._task: asyncio.Task[None] | None = None
        self._shutting_down = False
        self._started_at = time.time()
        self._last: dict[str, Any] | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._shutting_down = False
        self._task = asyncio.create_task(self._loop(), name="agent-health-heartbeat")

    async def stop(self) -> None:
        self._shutting_down = True
        if self._last is not None:
            payload = dict(self._last)
            payload["shutting_down"] = True
            payload["healthy"] = False
            payload["heartbeat_at"] = time.time()
            self._write(payload)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("health heartbeat task failed during stop")
            finally:
                self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                self._last = await self._snapshot()
            except Exception as exc:
                # 单轮探测异常不能让心跳永久停写；写一个明确不健康的最小快照。
                logger.exception("health snapshot failed")
                self._last = {
                    "schema": 1,
                    "pid": os.getpid(),
                    "heartbeat_at": time.time(),
                    "healthy": False,
                    "shutting_down": self._shutting_down,
                    "errors": [f"health: {type(exc).__name__}"],
                }
            self._write(self._last)
            await asyncio.sleep(self._interval)

    async def _snapshot(self) -> dict[str, Any]:
        if self._driver is None:
            from nonebot import get_driver

            driver = get_driver()
        else:
            driver = self._driver

        errors: list[str] = []
        onebot = bool(getattr(driver, "bots", {}))
        web = getattr(driver, "_agent_web_mounted", None)
        scheduler = self._scheduler
        scheduler_ok = bool(
            scheduler is not None
            and getattr(scheduler, "_started", False)
            and not getattr(scheduler, "_draining", False)
        )

        db: bool | None = None
        db_configured = bool(getattr(self._memory, "db_url", None))
        pool = getattr(self._memory, "pool", None)
        if pool is not None:
            try:
                async with asyncio.timeout(_DB_PROBE_TIMEOUT):
                    await pool.fetchval("SELECT 1")
                db = True
            except Exception as exc:
                db = False
                errors.append(f"db: {type(exc).__name__}")
        elif db_configured:
            db = False
            errors.append("db: pool unavailable")
        db_mode = str(getattr(self._memory, "db_mode", "")) or (
            "pg" if pool is not None else "memory"
        )

        healthy = bool(
            onebot
            and scheduler_ok
            and web is not False
            and db is not False
            and not self._shutting_down
            and not errors
        )
        return {
            "schema": 1,
            "pid": os.getpid(),
            "sha": build_info.git_sha(),
            "branch": build_info.git_branch(),
            "version": build_info.version(),
            "started_at": self._started_at,
            "heartbeat_at": time.time(),
            "onebot": onebot,
            "web": web,
            "db": db,
            "db_configured": db_configured,
            "db_mode": db_mode,
            "scheduler": scheduler_ok,
            "shutting_down": self._shutting_down,
            "errors": errors,
            "healthy": healthy,
        }

    def _write(self, payload: dict[str, Any]) -> None:
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self._path.parent), prefix=".health-")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path)
        except Exception:
            logger.warning("health heartbeat write failed", exc_info=True)
        finally:
            if tmp is not None and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
