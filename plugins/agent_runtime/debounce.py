"""消息防抖：同一会话的连续消息在静默窗口内合并，到期后一次性处理。

- key 由调用方决定（如同会话同用户）
- push 合并累积并重置计时；窗口内无新消息时后台执行 runner(parts)
- runner 异常只记日志，不影响后续消息
- 同 key 的 runner 串行执行：LLM 长延迟下不会并发跑两次引擎、不会乱序回复，
  窗口边界到达的消息也不会把「半句+补充」拆成两次调用
- per-key 锁创建后**不淘汰**（L23）：release 后、等待者唤醒前 pop 会把排队中
  的等待者留在孤儿锁上，而新窗口又建新锁，破坏「同 key 串行」不变量；
  键数以会话数为上界，量级可控
- flush_all 供停机前把未到期窗口立即执行，并等待已经离开 pending 的在飞窗口；
  停机开始后拒绝新派发，单个窗口被取消不会中断整批 flush（CancelledError 逐窗口隔离）
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from agentcore.boolenv import env_bool

# 沿用旧命名空间，保证既有按 logger 名过滤的 turn-trace 诊断与回归测试不变。
logger = logging.getLogger("plugins.qq_agent_adapter.debounce")


def trace_enabled() -> bool:
    """派发路径埋点开关（2026-11-04 线上事故后新增；``AGENT_TURN_TRACE=0`` 可关）。"""
    return env_bool("AGENT_TURN_TRACE", True)


def trace(stage: str, key: str, detail: str = "") -> None:
    """派发路径逐格留痕。

    2026-11-04 线上事故：私聊全静默、**零日志**，卡点落在 ``[msg]`` 与 ``LLM step``
    之间的防抖派发窗口，而那段时间一行日志都没有，只能靠 DB 副作用反推（nudge 行有
    写入、messages 表无行）才夹窄范围。这里把每一格都打上记号：复现时看最后一条
    ``[turn-trace]`` 停在哪一格，就是卡点。
    """
    if not trace_enabled():
        return
    logger.info("[turn-trace] %s key=%s%s", stage, key, f" {detail}" if detail else "")


class Debouncer:
    def __init__(self, delay: float, max_parts: int = 20):
        self.delay = max(0.0, float(delay))
        # M（REVIEW-a604023..679c9b3）：单窗口 parts 无上限时，刷屏会把上千条消息
        # 拼成一次 LLM 请求（实测 20k 条 → 400 万字符）。达到上限即**立即结算本批**
        # 并开新窗口：既不丢内容，也不让单请求无限膨胀。
        self.max_parts = max(1, int(max_parts))
        self._pending: dict[str, dict] = {}
        # L4（REVIEW-679c9b3..c472e56）：asyncio 只持任务弱引用，无引用的后台任务
        # 理论上可能被 GC 中途回收；这里持强引用、完成后自动移除。
        self._bg_tasks: set[asyncio.Task] = set()
        # 已离开 pending 的 runner 必须单独登记，否则停机 flush 会漏掉正在执行的窗口。
        self._in_flight: dict[asyncio.Task, str] = {}
        self._closing = False
        # 热切换后旧实例仍可能被停机快照引用；旧实例的 flush 委托给新实例，
        # 避免 pending 已搬走却对旧实例的停机隐身。
        self._shutdown_target: Debouncer | None = None
        # L23：per-key 锁不淘汰（原因见模块 docstring）。_lock 只保护 _pending
        # 的登记/弹出，与服务清理无关。
        self._key_locks: dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    def _spawn(self, coro, name: str | None = None) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _track_in_flight(self, task: asyncio.Task, key: str) -> None:
        self._in_flight[task] = key
        task.add_done_callback(lambda done: self._in_flight.pop(done, None))

    def _spawn_in_flight(self, coro, key: str, name: str | None = None) -> asyncio.Task:
        task = self._spawn(coro, name=name)
        self._track_in_flight(task, key)
        return task

    def _shutdown_root(self) -> Debouncer:
        root = self
        while root._shutdown_target is not None:
            root = root._shutdown_target
        return root

    async def push(
        self,
        key: str,
        part: object,
        runner: Callable[[list[object]], Awaitable[None]],
    ) -> bool:
        """登记一条消息（part）。窗口内合并；窗口到期后台执行 runner(parts)。

        返回是否接受派发；停机 flush 开始后不再接受新消息。
        """
        direct_task: asyncio.Task | None = None
        async with self._lock:
            if self._shutdown_root()._closing:
                trace("push_rejected", key, "debouncer closing")
                return False
            if self.delay <= 0:
                # 0 只关闭合并，不绕过 per-key 会话锁；登记当前任务供停机等待。
                # 不能握着全局 _lock 跑 runner，否则停机 flush 无法进入关闭状态。
                direct_task = asyncio.current_task()
                if direct_task is not None:
                    self._track_in_flight(direct_task, key)
            else:
                entry = self._pending.get(key)
                if entry:
                    entry["task"].cancel()
                    entry["parts"].append(part)
                    trace("push_append", key, f"parts={len(entry['parts'])}")
                else:
                    entry = {"parts": [part], "runner": runner, "task": None}
                    self._pending[key] = entry
                    trace("push_new", key)
                if len(entry["parts"]) >= self.max_parts:
                    # M1（REVIEW-679c9b3..c472e56）：max_parts=1 时 entry 是刚建的，
                    # task 还是 None——直接 cancel() 抛 AttributeError 且抛在 pop 之前，
                    # entry 残留 _pending，该会话此后每条消息都炸（实测 runner 执行 0 次）。
                    # 文档化合法值 max_parts=1（每条消息独立请求）必须可用。
                    if entry["task"] is not None:
                        entry["task"].cancel()
                    self._pending.pop(key, None)
                    parts = list(entry["parts"])
                    logger.info(
                        "debounce burst: key=%s 达到 max_parts=%d，立即结算 %d 条并开新窗口",
                        key,
                        self.max_parts,
                        len(parts),
                    )
                    # 与 pop 同临界区登记，避免 flush 在锁释放后漏掉刚离队的窗口。
                    self._spawn_in_flight(
                        self._run_parts(key, runner, parts),
                        key,
                        name=f"debounce-burst:{key}",
                    )
                else:
                    entry["task"] = self._spawn(self._job(key, runner))
                    trace("job_spawned", key, f"delay={self.delay}s")
        if direct_task is not None:
            trace("push_direct", key, "delay<=0，直接串行执行")
            try:
                await self._run_parts(key, runner, [part])
            finally:
                self._in_flight.pop(direct_task, None)
            return True
        return True

    async def _job(self, key: str, runner) -> None:
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            trace("job_cancelled", key)
            return  # 窗口内又有新消息，由新 job 处理
        trace("job_woke", key)
        # pop 在锁内完成：pop 之后到达的新消息会开新窗口（并入 key 锁排队），
        # 而不是把本批 parts 拆成两次并发执行
        async with self._lock:
            entry = self._pending.pop(key, None)
            if entry and entry["parts"]:
                task = asyncio.current_task()
                if task is not None:
                    self._track_in_flight(task, key)
        if not entry or not entry["parts"]:
            trace("job_empty", key)
            return
        trace("job_dispatch", key, f"parts={len(entry['parts'])}")
        await self._run_parts(key, runner, list(entry["parts"]))

    async def _run_parts(self, key: str, runner, parts: list) -> None:
        """同 key 串行执行 runner（防抖 × LLM 长延迟竞态的收口）。

        L23：per-key 锁创建后不再 pop 清理——「release 后、等待者唤醒前淘汰」
        的竞态会让等待者挂在孤儿锁上、新窗口另建新锁并发执行。键数以会话数
        为上界，量级可控，不清理。
        """
        lock = self._key_locks.setdefault(key, asyncio.Lock())
        # keylock_wait / keylock_acquired 分开打：卡在「等锁」与卡在「锁内」是两种
        # 完全不同的病，前者说明同 key 上一个回合没出来，后者说明 runner 自己挂住
        trace("keylock_wait", key)
        try:
            async with lock:
                trace("keylock_acquired", key)
                await runner(parts)
                trace("run_parts_done", key)
        except asyncio.CancelledError:
            # 停机/被取消：不当作失败，但必须让调用方（flush_all）继续处理剩余窗口
            logger.warning("debounce runner cancelled for %s", key)
            raise
        except Exception:
            logger.exception("debounce runner failed for %s", key)

    def pending_keys(self) -> list[str]:
        return list(self._pending.keys())

    async def adopt_pending(self, source: Debouncer) -> int:
        """把另一个实例的未到期窗口搬进本实例，并取消它的计时任务。

        F3（REVIEW 2026-11-02）：``_get_debouncer`` 在 delay/max_parts 变化时
        整体换实例，旧实例的 ``_pending`` 与 ``_job`` 任务随即无人引用——停机
        flush 拿的是新实例（pending 为空），旧窗口的消息对停机**隐身**：
        消息其实活着，只是永远不会被处理也没有日志。

        这里提供搬迁入口：调用方在换实例前先把旧窗口搬过来。per-key 锁必须
        共享/迁移，否则旧实例仍在运行的 runner 与新实例会并发；同 key 的
        新旧 pending 必须合并，不能互相覆盖。
        """
        if source is None:
            return 0
        target = self._shutdown_root()
        source = source._shutdown_root()
        if source is target:
            return 0
        async with source._lock:
            # 先共享锁注册表：已经取出的锁、等待中的锁以及将来新建的锁都指向
            # 同一对象，覆盖“旧 runner 仍在跑时热切换”的窗口。
            shared_locks = target._key_locks
            for key, lock in source._key_locks.items():
                shared_locks.setdefault(key, lock)
            target._key_locks = shared_locks
            source._key_locks = shared_locks
            # 在飞窗口同样不能对停机隐身：共享注册表，并让旧任务结束时从新表清理。
            shared_in_flight = target._in_flight
            for task, key in source._in_flight.items():
                shared_in_flight.setdefault(task, key)
                task.add_done_callback(
                    lambda done, registry=shared_in_flight: registry.pop(done, None)
                )
            target._in_flight = shared_in_flight
            source._in_flight = shared_in_flight
            target._closing = target._closing or source._closing
            source._closing = target._closing
            async with target._lock:
                entries = [(k, source._pending.pop(k)) for k in list(source._pending)]
                moved = 0
                for key, old_entry in entries:
                    old_task = old_entry.get("task")
                    if old_task is not None:
                        old_task.cancel()
                    old_parts = list(old_entry.get("parts") or [])
                    if not old_parts:
                        continue
                    current = target._pending.get(key)
                    if current is None:
                        old_entry["task"] = target._spawn(
                            target._job(key, old_entry["runner"])
                        )
                        target._pending[key] = old_entry
                        moved += 1
                        continue
                    # 旧窗口的消息先到，拼在新窗口前面；保留新窗口的计时与 runner。
                    current["parts"] = old_parts + list(current.get("parts") or [])
                    moved += 1
                    if len(current["parts"]) >= target.max_parts:
                        current_task = current.get("task")
                        if current_task is not None:
                            current_task.cancel()
                        target._pending.pop(key, None)
                        target._spawn_in_flight(
                            target._run_parts(
                                key, current["runner"], list(current["parts"])
                            ),
                            key,
                            name=f"debounce-burst:{key}",
                        )
            # 停机快照可能仍持有旧实例；此后旧实例的 flush 与关闭判定都委托到新实例。
            source._shutdown_target = target
        if moved:
            logger.info(
                "debounce: 配置变化，已迁移 %d 个未到期窗口到新实例（delay=%s）",
                moved,
                target.delay,
            )
        return moved

    async def cancel_all(self) -> None:
        async with self._lock:
            for entry in self._pending.values():
                entry["task"].cancel()
            self._pending.clear()

    async def flush_all(self, deadline: float | None = None) -> tuple[int, int]:
        """立即执行所有待处理窗口，并等待已离开 pending 的在飞窗口。

        M5：单个窗口被取消（CancelledError 属 BaseException）不能中断整批 flush。
        M3（REVIEW-c472e56..733f57e）：``deadline`` 为相对当前的秒数上限；到点
        不再排新窗口、未完成任务取消并计入 abandoned。外部取消只取消 flush 自身
        的等待，不能把停机等待变成提前离场。

        返回 ``(已执行窗口数, 到点放弃窗口数)``。
        """
        started = time.monotonic()
        root = self._shutdown_root()
        if root is not self:
            delegated_deadline = (
                None
                if deadline is None
                else max(0.0, deadline - (time.monotonic() - started))
            )
            return await root.flush_all(deadline=delegated_deadline)

        def remaining() -> float | None:
            if deadline is None:
                return None
            return deadline - (time.monotonic() - started)

        async def wait_tasks(
            tasks: set[asyncio.Task],
        ) -> tuple[set[asyncio.Task], set[asyncio.Task]]:
            while True:
                timeout = remaining()
                if timeout is not None and timeout <= 0:
                    return set(), set(tasks)
                try:
                    return await asyncio.wait(tasks, timeout=timeout)
                except asyncio.CancelledError:
                    if all(task.done() for task in tasks):
                        return set(tasks), set()
                    logger.warning(
                        "debounce flush externally cancelled; waiting for %d task(s) to finish",
                        len(tasks),
                    )

        async def settle_tasks(tasks: set[asyncio.Task]) -> None:
            """等待已取消任务完成清理；外部取消不能透过 shield 打断清理。"""
            if not tasks:
                return
            grouped = asyncio.gather(*tasks, return_exceptions=True)
            while True:
                try:
                    await asyncio.shield(grouped)
                    return
                except asyncio.CancelledError:
                    if grouped.done():
                        return
                    logger.warning(
                        "debounce flush externally cancelled; waiting for %d cancelled task(s) to settle",
                        len(tasks),
                    )

        flushed = abandoned = 0
        current = asyncio.current_task()
        async with self._lock:
            self._closing = True
            entries = [(k, self._pending.pop(k)) for k in list(self._pending)]
            for _, entry in entries:
                task = entry.get("task")
                if task is not None:
                    task.cancel()
            active = {
                task
                for task in self._in_flight
                if task is not current and not task.done()
            }

        for key, entry in entries:
            if not entry["parts"]:
                continue
            window_remaining = remaining()
            if window_remaining is not None and window_remaining <= 0:
                abandoned += 1
                logger.warning(
                    "debounce flush deadline reached; abandoning window %s (%d parts)",
                    key,
                    len(entry["parts"]),
                )
                continue
            task = self._spawn_in_flight(
                self._run_parts(key, entry["runner"], list(entry["parts"])),
                key,
                name=f"debounce-flush:{key}",
            )
            done, pending = await wait_tasks({task})
            if task in done:
                if task.cancelled():
                    abandoned += 1
                    logger.warning("debounce flush cancelled while flushing %s", key)
                else:
                    flushed += 1
            else:
                task.cancel()
                await settle_tasks({task})
                abandoned += 1
                logger.warning(
                    "debounce flush window %s exceeded shutdown deadline; abandoned",
                    key,
                )

        while active:
            done, pending = await wait_tasks(active)
            for task in done:
                if task.cancelled():
                    abandoned += 1
                    logger.warning("debounce flush active window cancelled")
                else:
                    flushed += 1
            if pending:
                for task in pending:
                    task.cancel()
                await settle_tasks(pending)
                abandoned += len(pending)
                logger.warning(
                    "debounce flush cancelled %d active window(s) at shutdown deadline",
                    len(pending),
                )
                break
            active = pending
        return flushed, abandoned
