"""停机收尾顺序：**flush 防抖必须在关闭 memory 池之前**。

背景（H5，`review/REVIEW-a604023..679c9b3.md`）：NoneBot 的停机钩子按注册顺序
**逆序**执行（`nonebot/internal/driver/_lifespan.py` 用 `reversed(self._shutdown_funcs)`）。
此前插件钩子排在 bot.py 之后注册 → 先跑并关掉 PG 池，bot.py 的 `flush_all()` 才跑，
于是 flush 里首次 DB 调用即 `AttributeError`，被 matcher 兜底吞成 `[echo] 用户原话`，
这批消息与回复都不落库/归档（每次重启必现）。

修法**不依赖钩子顺序**：两个钩子都调用本函数，函数内部固定顺序，并且幂等
（`PgMemoryStore.aclose` 二次调用是 no-op，空防抖窗口的 flush 也是 no-op）。

P1（2026-12-15）：所有 flush/drain/aclose 共用一个**绝对 monotonic deadline**，
避免四段各等 30s 的串行预算超过 systemd `TimeoutStopUSec`。每步耗时、超时与异常
可写 JSON 报告（`AGENT_SHUTDOWN_REPORT`，0600），用于上线前停机实测。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import tempfile
import time
import weakref
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    """读取有限非负浮点；脏值按 default 回退（负数视为 0=不限时）。"""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r 不是数字，按 %ss 处理", name, raw, default)
        return default
    if not math.isfinite(value):
        logger.warning("%s=%r 非有限数值，按 %ss 处理", name, raw, default)
        return default
    return max(0.0, value)


def _flush_timeout() -> float:
    """停机 flush 的单步等待上限（秒）。``<=0`` 表示不设单步上限。

    总预算由 ``AGENT_SHUTDOWN_BUDGET`` 控制；只有总预算也为 0 时才真正无限等待。
    """
    return _env_float("AGENT_SHUTDOWN_FLUSH_TIMEOUT", 30.0)


def _shutdown_budget() -> float:
    """停机总预算（秒）。默认 60s；0 = 不限时（仅用于受控诊断）。"""
    return _env_float("AGENT_SHUTDOWN_BUDGET", 60.0)


def _report_path() -> Path | None:
    raw = (os.getenv("AGENT_SHUTDOWN_REPORT") or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_absolute() else Path.cwd() / path


@dataclass
class ShutdownReport:
    """停机步骤埋点：最终可原子写 0600 JSON，不含业务正文或凭据。"""

    path: Path | None = None
    pid: int = field(default_factory=os.getpid)
    started_at: float = field(default_factory=time.time)
    budget: float = 0.0
    close_reserve: float = 0.0
    steps: list[dict[str, Any]] = field(default_factory=list)

    def begin(self, label: str) -> str:
        step_id = f"{len(self.steps)}-{label}"
        self.steps.append(
            {
                "id": step_id,
                "label": label,
                "started_at": time.monotonic(),
                "status": "running",
            }
        )
        return step_id

    def finish(
        self,
        step_id: str,
        *,
        status: str,
        timeout: float | None = None,
        error: str | None = None,
    ) -> None:
        step = self.steps[-1]
        ended_at = time.monotonic()
        step.update(
            {
                "ended_at": ended_at,
                "duration": round(ended_at - step["started_at"], 3),
                "status": status,
                "timeout": timeout,
                "error": error,
            }
        )

    def write(self) -> None:
        if self.path is None:
            return
        payload = {
            "schema": 1,
            "pid": self.pid,
            "started_at": self.started_at,
            "finished_at": time.time(),
            "total_seconds": round(time.monotonic() - self.steps[0]["started_at"], 3)
            if self.steps
            else 0.0,
            "budget": self.budget,
            "close_reserve": self.close_reserve,
            "steps": self.steps,
        }
        tmp: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=str(self.path.parent), prefix=".shutdown-report-"
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except Exception:
            logger.warning("shutdown report write failed", exc_info=True)
        finally:
            if tmp is not None and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


@dataclass
class _ShutdownContext:
    report: ShutdownReport
    deadline: float | None
    work_deadline: float | None
    flush_timeout: float
    close_reserve: float
    completed: set[str] = field(default_factory=set)

    @staticmethod
    def _remaining(deadline: float | None) -> float | None:
        if deadline is None:
            return None
        return max(0.0, deadline - time.monotonic())

    def _timeout(self, deadline: float | None, per_step: float | None) -> float | None:
        """把绝对 deadline 换算成当前步骤的等待上限。

        - deadline=None + per_step=None/0 => 真无限（旧诊断行为）；
        - deadline 有限 + per_step=0 => 只用剩余总预算；
        - 否则取 min(剩余总预算, 单步上限)。
        """
        remaining = self._remaining(deadline)
        if deadline is None:
            return None if per_step in (None, 0) else per_step
        if remaining is not None and remaining <= 0:
            return 0.0
        if per_step is None or per_step <= 0:
            return remaining
        return min(remaining, per_step) if remaining is not None else per_step

    async def run(
        self,
        label: str,
        factory: Callable[..., Awaitable[Any]],
        *,
        deadline: float | None,
        per_step: float | None = None,
        native_param: str | None = None,
        native_none_ok: bool = False,
    ) -> Any:
        """执行单步；超时/异常都记账后继续。native_param 用于 debounce/drain。"""
        if label in self.completed:
            return None
        timeout = self._timeout(deadline, per_step)
        step_id = self.report.begin(label)
        if timeout is not None and timeout <= 0:
            self.completed.add(label)
            self.report.finish(step_id, status="timeout", timeout=timeout)
            logger.error("shutdown step %s 超出总预算，跳过", label)
            return None
        try:
            if native_param is not None and not (timeout is None and native_none_ok):
                # scheduler.drain(timeout=...) 要求有限数值；0=不限时不能传 None。
                if timeout is None:
                    result = await factory()
                else:
                    result = await factory(**{native_param: timeout})
            elif timeout is None:
                result = await factory()
            else:
                result = await asyncio.wait_for(factory(), timeout)
        except TimeoutError:
            self.completed.add(label)
            self.report.finish(step_id, status="timeout", timeout=timeout)
            hint = "，AGENT_SHUTDOWN_FLUSH_TIMEOUT" if per_step is not None else ""
            logger.error(
                "shutdown step %s 超时（%.3fs%s）", label, timeout or 0.0, hint
            )
        except Exception as exc:
            self.completed.add(label)
            self.report.finish(
                step_id, status="error", error=f"{type(exc).__name__}: {exc}"
            )
            logger.exception("shutdown step failed: %s", label)
        else:
            self.completed.add(label)
            self.report.finish(step_id, status="ok", timeout=timeout)
            return result
        return None


async def shutdown_agent(
    *,
    quiesce: Callable[[], Awaitable[None]] | None = None,
    debouncer: Any = None,
    debouncers: Iterable[Any] = (),
    memory: Any = None,
    scheduler: Any = None,
    stats_flush: Callable[[], Awaitable[None]] | None = None,
    archive_flush: Callable[[], Awaitable[None]] | None = None,
    # E4（REVIEW 2026-11-02）：人格成长层的在飞任务取消。必须在 memory.aclose
    # **之前**（它写 PG 池），与 stats/archive flush 同槽位。
    growth_aclose: Callable[[], Awaitable[None]] | None = None,
    # MCP 必须活到 debounce flush 之后、memory 关闭之前；确认中的工具调用可能仍在飞。
    mcp_aclose: Callable[[], Awaitable[None]] | None = None,
    extra_closers: Iterable[Callable[[], Awaitable[None]]] = (),
    budget: float | None = None,
    close_reserve: float = 10.0,
    report_path: Path | None = None,
) -> None:
    """停机收尾：停调度 → 停收入 → flush 防抖 → MCP → 统计 → 归档 → 成长 → memory → 共享连接。

    每一步都单独容错：任一步失败/超时都不能阻断后续步骤。``budget`` 是总预算
    （默认读 ``AGENT_SHUTDOWN_BUDGET=60``）；``close_reserve`` 为最后 memory/extra
    aclose 预留的时间。0 = 不限时，仅用于受控诊断。
    """
    total_budget = _shutdown_budget() if budget is None else max(0.0, float(budget))
    reserve = (
        min(max(0.0, close_reserve), total_budget / 2) if total_budget > 0 else 0.0
    )
    # 两个 NoneBot shutdown hook 在同一事件循环内顺序调用；共享绝对 deadline 与
    # 报告，标准步骤只执行一次，第二 hook 的新 closer 仍使用剩余预算。
    loop = asyncio.get_running_loop()
    ctx = _SHUTDOWN_CONTEXTS.get(loop)
    if ctx is None:
        try:
            effective_report_path = (
                report_path if report_path is not None else _report_path()
            )
        except (OSError, RuntimeError, ValueError):
            logger.warning(
                "shutdown report path invalid; report disabled", exc_info=True
            )
            effective_report_path = None
        deadline = time.monotonic() + total_budget if total_budget > 0 else None
        work_deadline = deadline - reserve if deadline is not None else None
        ctx = _ShutdownContext(
            report=ShutdownReport(
                path=effective_report_path,
                budget=total_budget,
                close_reserve=reserve,
            ),
            deadline=deadline,
            work_deadline=work_deadline,
            flush_timeout=_flush_timeout(),
            close_reserve=reserve,
        )
        _SHUTDOWN_CONTEXTS[loop] = ctx
    deadline = ctx.deadline
    work_deadline = ctx.work_deadline
    total_budget = ctx.report.budget
    reserve = ctx.report.close_reserve

    try:
        if scheduler is not None:
            drain = getattr(scheduler, "drain", None)
            if drain is not None:
                await ctx.run(
                    "scheduler.drain",
                    lambda **kw: drain(**kw),
                    deadline=work_deadline,
                    per_step=ctx.flush_timeout,
                    native_param="timeout",
                )
            else:
                shutdown = getattr(scheduler, "shutdown", None)
                if shutdown is not None:

                    async def stop_scheduler() -> None:
                        shutdown(wait=False)

                    await ctx.run(
                        "scheduler.shutdown",
                        stop_scheduler,
                        deadline=work_deadline,
                    )

        await ctx.run("quiesce", quiesce or _noop, deadline=work_deadline)

        await _flush_debouncer(ctx, "debounce.flush", debouncer, work_deadline)
        for index, extra_debouncer in enumerate(debouncers, start=1):
            await _flush_debouncer(
                ctx, f"debounce.flush:{index}", extra_debouncer, work_deadline
            )

        await ctx.run("mcp.aclose", mcp_aclose or _noop, deadline=work_deadline)
        await ctx.run(
            "stats.flush",
            stats_flush or _noop,
            deadline=work_deadline,
            per_step=ctx.flush_timeout,
        )
        await ctx.run(
            "archive.flush",
            archive_flush or _noop,
            deadline=work_deadline,
            per_step=ctx.flush_timeout,
        )
        await ctx.run("growth.aclose", growth_aclose or _noop, deadline=work_deadline)
        await ctx.run("memory.aclose", _memory_aclose(memory), deadline=deadline)
        for closer in extra_closers:
            await ctx.run(
                f"extra.aclose:{next(_EXTRA_STEP_INDEX)}", closer, deadline=deadline
            )
    finally:
        ctx.report.write()
        if ctx.report.steps:
            logger.info(
                "shutdown finished in %.3fs（budget=%ss reserve=%ss，%d steps）",
                time.monotonic() - ctx.report.steps[0]["started_at"],
                total_budget or "∞",
                reserve or "0",
                len(ctx.report.steps),
            )


async def _flush_debouncer(
    ctx: _ShutdownContext,
    label: str,
    debouncer: Any,
    work_deadline: float | None,
) -> None:
    if debouncer is None:
        return
    flush_all = getattr(debouncer, "flush_all", None)
    if flush_all is None:
        return
    if _supports_deadline(flush_all):
        result = await ctx.run(
            label,
            flush_all,
            deadline=work_deadline,
            per_step=ctx.flush_timeout,
            native_param="deadline",
            native_none_ok=True,
        )
    else:
        result = await ctx.run(
            label,
            flush_all,
            deadline=work_deadline,
            per_step=ctx.flush_timeout,
        )
    if isinstance(result, tuple) and len(result) == 2 and result[1]:
        logger.error(
            "shutdown debounce 放弃 %d 个未完成窗口（AGENT_SHUTDOWN_FLUSH_TIMEOUT）",
            result[1],
        )


async def _noop() -> None:
    return None


def _memory_aclose(memory: Any) -> Callable[[], Awaitable[None]]:
    async def close() -> None:
        aclose = getattr(memory, "aclose", None)
        if aclose is not None:
            await aclose()

    return close


# 按事件循环隔离，避免测试/热重载的独立循环互相污染；生产两个 hook 共享同一循环。
_SHUTDOWN_CONTEXTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, _ShutdownContext
] = weakref.WeakKeyDictionary()
_EXTRA_STEP_INDEX = count()


def _supports_deadline(func) -> bool:
    """flush_all 是否支持 deadline 形参（真实 Debouncer 支持；测试替身可能没有）。"""
    import inspect

    try:
        params = inspect.signature(func).parameters
    except (TypeError, ValueError):  # pragma: no cover - 内置/奇形签名
        return False
    if "deadline" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
