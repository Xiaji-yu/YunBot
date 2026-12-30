"""停机生命周期：顺序固定（scheduler → flush → aclose）、幂等、flush 有 deadline。

回归来源：REVIEW-a604023..679c9b3 H5（test_review_h_fixes，已并入）与
REVIEW-679c9b3..c472e56 L3（test_review_5_fixes，已并入）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat

import pytest

from plugins.qq_agent_adapter.lifecycle import shutdown_agent


# 来源: REVIEW-a604023..679c9b3 H5 TestShutdownOrder（含 _Recorder）
class _Recorder:
    def __init__(self, name, order, fail=False):
        self.name = name
        self.order = order
        self.fail = fail

    def shutdown(self, wait=False):
        self.order.append(f"{self.name}:stop")
        if self.fail:
            raise RuntimeError(f"{self.name} stop failed")

    async def flush_all(self, deadline=None):
        self.order.append(f"{self.name}:flush")
        if self.fail:
            raise RuntimeError(f"{self.name} flush failed")

    async def aclose(self):
        self.order.append(f"{self.name}:aclose")
        if self.fail:
            raise RuntimeError(f"{self.name} aclose failed")


class TestShutdownOrder:
    @pytest.mark.asyncio
    async def test_flush_before_aclose(self):
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []
        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
        )
        assert order == ["sched:stop", "deb:flush", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_scheduler_drain_precedes_flush(self):
        order: list[str] = []

        class Scheduler:
            async def drain(self, timeout):
                assert timeout > 0
                order.append("sched:drain")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=Scheduler(),
        )
        assert order == ["sched:drain", "deb:flush", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_stats_flush_between_debounce_and_aclose(self):
        """群统计 flush 必须夹在防抖 flush 与 memory.aclose 之间。

        它写自己的 PG 表（与 memory 池独立的连接），但要赶在事件循环停止前
        做完；放 extra_closers 里就排到 memory 关闭之后了（群发言统计 M3）。
        """
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []

        class StatsCollector:
            async def flush(self):
                order.append("stats:flush")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
            stats_flush=StatsCollector().flush,
        )
        assert order == ["sched:stop", "deb:flush", "stats:flush", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_stats_flush_failure_does_not_block_aclose(self):
        """stats flush 炸了也要继续 aclose（统计是增益功能，不阻断停机）。"""
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []

        async def bad_flush():
            order.append("stats:flush")
            raise RuntimeError("stats flush boom")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
            stats_flush=bad_flush,
        )
        assert order == ["sched:stop", "deb:flush", "stats:flush", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_archive_flush_after_stats_before_aclose(self):
        """原文归档 flush 夹在 stats flush 与 memory.aclose 之间（AC A9）。"""
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []

        async def stats_flush():
            order.append("stats:flush")

        async def archive_flush():
            order.append("archive:flush")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
            stats_flush=stats_flush,
            archive_flush=archive_flush,
        )
        assert order == [
            "sched:stop",
            "deb:flush",
            "stats:flush",
            "archive:flush",
            "mem:aclose",
        ]

    @pytest.mark.asyncio
    @pytest.mark.asyncio
    async def test_growth_aclose_before_memory_aclose(self):
        """E4（REVIEW 2026-11-02）：成长层在飞任务必须在 memory.aclose 之前取消。

        旧实现 growth.aclose 零生产调用方：停机窗口内在飞的人格回顾任务继续跑，
        跑完才写 PG 池 → 连接已关、提议静默丢失。
        """
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []

        async def growth_aclose():
            order.append("growth:aclose")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
            growth_aclose=growth_aclose,
        )
        assert order == ["sched:stop", "deb:flush", "growth:aclose", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_growth_aclose_failure_does_not_block_aclose(self):
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []

        async def bad_growth():
            order.append("growth:aclose")
            raise RuntimeError("growth boom")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
            growth_aclose=bad_growth,
        )
        assert order == ["sched:stop", "deb:flush", "growth:aclose", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_archive_flush_failure_does_not_block_aclose(self):
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []

        async def bad_archive():
            order.append("archive:flush")
            raise RuntimeError("archive flush boom")

        await shutdown_agent(
            debouncer=_Recorder("deb", order),
            memory=_Recorder("mem", order),
            scheduler=_Recorder("sched", order),
            archive_flush=bad_archive,
        )
        assert order == ["sched:stop", "deb:flush", "archive:flush", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_later_steps_survive_earlier_failure(self):
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []
        closed: list[str] = []

        async def closer():
            closed.append("extra")

        await shutdown_agent(
            debouncer=_Recorder("deb", order, fail=True),  # flush 抛错
            memory=_Recorder("mem", order, fail=True),  # aclose 也抛错
            scheduler=_Recorder("sched", order, fail=True),
            extra_closers=(closer,),
        )
        assert order == ["sched:stop", "deb:flush", "mem:aclose"]
        assert closed == ["extra"], "单步失败不得阻断后续收尾"

    @pytest.mark.asyncio
    async def test_idempotent_second_call(self):
        """M2：同一事件循环内两个 shutdown hook 共享预算/报告，不重复标准步骤。"""
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        order: list[str] = []
        deb, mem = _Recorder("deb", order), _Recorder("mem", order)
        await shutdown_agent(debouncer=deb, memory=mem)
        await shutdown_agent(debouncer=deb, memory=mem)
        assert order == ["deb:flush", "mem:aclose"]

    @pytest.mark.asyncio
    async def test_two_hooks_share_budget_and_report(self, monkeypatch, tmp_path):
        """M2：双 hook 不各建完整预算，报告保留两轮步骤。"""
        import time

        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        report = tmp_path / "shutdown.json"
        monkeypatch.setenv("AGENT_SHUTDOWN_REPORT", str(report))

        class SlowScheduler:
            async def drain(self, timeout):
                await asyncio.sleep(0.15)

        closed: list[str] = []

        async def first_closer():
            await asyncio.sleep(0.01)
            closed.append("first")

        async def second_closer():
            await asyncio.sleep(0.01)
            closed.append("second")

        # 给共享 deadline 留出调度抖动余量：drain 与两个 closer 都应有确定
        # 的完成窗口，不能把 ARM64 上正常的 10ms 调度延迟误判为预算耗尽。
        started = time.monotonic()
        await shutdown_agent(
            scheduler=SlowScheduler(),
            extra_closers=(first_closer,),
            budget=0.5,
            close_reserve=0.25,
        )
        await shutdown_agent(
            extra_closers=(second_closer,), budget=0.5, close_reserve=0.25
        )
        elapsed = time.monotonic() - started

        payload = json.loads(report.read_text(encoding="utf-8"))
        labels = [step["label"] for step in payload["steps"]]
        assert "scheduler.drain" in labels
        assert any(label.startswith("extra.aclose") for label in labels)
        assert elapsed < 0.4, f"双 hook 总耗时 {elapsed:.3f}s 超过共享预算"
        assert closed == ["first", "second"]

    @pytest.mark.asyncio
    async def test_invalid_report_path_does_not_block_cleanup(self, monkeypatch):
        """M3：诊断报告路径解析失败只能禁用报告，不能跳过全部 closer。"""
        import plugins.qq_agent_adapter.lifecycle as lc

        def bad_path():
            raise RuntimeError("no such user")

        monkeypatch.setattr(lc, "_report_path", bad_path)
        closed: list[str] = []

        class FakeMemory:
            async def aclose(self):
                closed.append("memory")

        await shutdown_agent(memory=FakeMemory(), budget=1.0)
        assert closed == ["memory"]

    @pytest.mark.asyncio
    async def test_none_objects_are_noop(self):
        from plugins.qq_agent_adapter.lifecycle import shutdown_agent

        await shutdown_agent()  # 不应抛错


# 来源: REVIEW-679c9b3..c472e56 L3 TestShutdownFlushDeadline
class TestShutdownFlushDeadline:
    @pytest.mark.asyncio
    async def test_flush_timeout_is_bounded_and_shutdown_continues(
        self, monkeypatch, caplog
    ):
        """到点放弃（native deadline）并继续 aclose。

        原缺陷：flush_all 无界等待——在途回复占满全局闸门时 systemd 短超时
        直接 SIGKILL。M3（REVIEW-c472e56..733f57e）起 deadline 由 flush_all
        原生执行并返回放弃计数，lifecycle 对放弃的窗口记 ERROR。
        """
        import plugins.qq_agent_adapter.lifecycle as lc

        closed: list[str] = []

        class FakeDebouncer:
            async def flush_all(self, deadline=None):
                assert deadline is not None, "deadline 必须原生传入 flush_all"
                return 1, 2  # 执行 1 个窗口、到点放弃 2 个

        class FakeMemory:
            async def aclose(self):
                closed.append("memory")

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "0.1")
        with caplog.at_level(logging.ERROR, logger=lc.logger.name):
            await shutdown_agent(
                debouncer=FakeDebouncer(), memory=FakeMemory(), scheduler=None
            )

        assert closed == ["memory"], "到点放弃后必须继续关 memory（每步独立容错）"
        assert any("放弃 2 个未完成窗口" in r.message for r in caplog.records)
        assert any("AGENT_SHUTDOWN_FLUSH_TIMEOUT" in r.message for r in caplog.records)

    @pytest.mark.asyncio
    async def test_flush_completes_within_deadline(self, monkeypatch):
        """正常路径不受影响：deadline 内 flush 完成、消息不丢、memory 照常关闭。"""
        flushed: list[str] = []
        closed: list[str] = []

        class FakeDebouncer:
            async def flush_all(self, deadline=None):
                flushed.append(deadline)

        class FakeMemory:
            async def aclose(self):
                closed.append("memory")

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "5")
        await shutdown_agent(
            debouncer=FakeDebouncer(), memory=FakeMemory(), scheduler=None
        )
        assert flushed == [5.0] and closed == ["memory"]

    @pytest.mark.asyncio
    async def test_zero_budget_never_passes_none_to_scheduler(self, monkeypatch):
        """M5：0=不限时不能把 timeout=None 传给要求有限数值的 scheduler。"""
        seen: list[float | None] = []
        closed: list[str] = []

        class FakeScheduler:
            async def drain(self, timeout):
                seen.append(timeout)
                await asyncio.sleep(0.2)

        class FakeMemory:
            async def aclose(self):
                closed.append("memory")

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "0")
        await shutdown_agent(scheduler=FakeScheduler(), memory=FakeMemory(), budget=0)
        assert None not in seen
        assert closed == ["memory"]

    @pytest.mark.asyncio
    async def test_zero_timeout_and_zero_budget_means_unlimited_legacy(
        self, monkeypatch
    ):
        """总预算也为 0 时不设 deadline；单步 0 只表示“只用剩余总预算”。"""
        flushed: list[str] = []
        closed: list[str] = []

        class FakeDebouncer:
            async def flush_all(self, deadline=None):
                assert deadline is None
                await asyncio.sleep(0.2)
                flushed.append("ok")

        class FakeMemory:
            async def aclose(self):
                closed.append("memory")

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "0")
        await shutdown_agent(
            debouncer=FakeDebouncer(),
            memory=FakeMemory(),
            scheduler=None,
            budget=0,
        )
        assert flushed == ["ok"] and closed == ["memory"]

    @pytest.mark.asyncio
    async def test_stats_archive_flush_bounded_and_shutdown_continues(
        self, monkeypatch, caplog
    ):
        """L10（REVIEW-1e0f5ae..a0a6bb4）：stats/archive flush 也受 deadline 约束。

        旧实现仅 try/except——flush 卡死（TCP 黑洞）时停机挂到 systemd
        SIGKILL。到点放弃后后续步骤（aclose）必须照常执行。
        """
        import plugins.qq_agent_adapter.lifecycle as lc

        order: list[str] = []

        async def slow_stats():
            order.append("stats:flush:start")
            await asyncio.sleep(5)  # 远超 deadline

        async def slow_archive():
            order.append("archive:flush:start")
            await asyncio.sleep(5)

        class FakeMemory:
            async def aclose(self):
                order.append("mem:aclose")

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "0.1")
        with caplog.at_level(logging.ERROR, logger=lc.logger.name):
            await shutdown_agent(
                debouncer=None,
                memory=FakeMemory(),
                scheduler=None,
                stats_flush=slow_stats,
                archive_flush=slow_archive,
            )
        assert order == [
            "stats:flush:start",
            "archive:flush:start",
            "mem:aclose",
        ], "flush 到点放弃后必须继续后续步骤"
        assert (
            sum("AGENT_SHUTDOWN_FLUSH_TIMEOUT" in r.message for r in caplog.records)
            >= 2
        )

    @pytest.mark.asyncio
    async def test_stats_archive_flush_zero_timeout_and_budget_unlimited(
        self, monkeypatch
    ):
        """总预算 0 + 单步 0 = 真不限时；有限总预算下单步 0 仍受剩余预算约束。"""
        done: list[str] = []

        async def slow_flush():
            await asyncio.sleep(0.2)
            done.append("ok")

        class FakeMemory:
            async def aclose(self):
                done.append("aclose")

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "0")
        await shutdown_agent(
            debouncer=None,
            memory=FakeMemory(),
            scheduler=None,
            stats_flush=slow_flush,
            budget=0,
        )
        assert done == ["ok", "aclose"]

    @pytest.mark.asyncio
    async def test_total_budget_reserves_time_for_memory_close(self, monkeypatch):
        """总预算共享：stats 吃满工作预算后，memory.aclose 仍应有 close reserve。"""
        import time

        events: list[tuple[str, float]] = []

        async def slow_stats():
            events.append(("stats:start", time.monotonic()))
            await asyncio.sleep(5)

        class FakeMemory:
            async def aclose(self):
                events.append(("memory:start", time.monotonic()))
                await asyncio.sleep(0.01)
                events.append(("memory:end", time.monotonic()))

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "5")
        started = time.monotonic()
        await shutdown_agent(
            debouncer=None,
            memory=FakeMemory(),
            scheduler=None,
            stats_flush=slow_stats,
            budget=1.0,
            close_reserve=0.2,
        )
        total = time.monotonic() - started
        by_label = dict(events)
        assert 0.6 <= total < 1.5, total
        assert by_label["memory:start"] - started >= 0.55
        assert by_label["memory:end"] - by_label["memory:start"] < 0.25

    @pytest.mark.asyncio
    async def test_shutdown_report_is_json_and_0600(self, monkeypatch, tmp_path):
        report = tmp_path / "shutdown.json"
        monkeypatch.setenv("AGENT_SHUTDOWN_REPORT", str(report))

        class FakeMemory:
            async def aclose(self):
                return None

        await shutdown_agent(
            debouncer=None,
            memory=FakeMemory(),
            scheduler=None,
            budget=2.0,
            close_reserve=0.5,
        )

        payload = json.loads(report.read_text(encoding="utf-8"))
        assert payload["schema"] == 1
        assert payload["budget"] == 2.0
        assert payload["close_reserve"] == 0.5
        assert payload["total_seconds"] >= 0
        assert any(step["label"] == "memory.aclose" for step in payload["steps"])
        assert all(step["status"] == "ok" for step in payload["steps"])
        assert stat.S_IMODE(os.stat(report).st_mode) == 0o600

    def test_invalid_budget_falls_back_to_60(self, monkeypatch):
        from plugins.qq_agent_adapter.lifecycle import _shutdown_budget

        monkeypatch.setenv("AGENT_SHUTDOWN_BUDGET", "abc")
        assert _shutdown_budget() == 60.0
        monkeypatch.setenv("AGENT_SHUTDOWN_BUDGET", "-3")
        assert _shutdown_budget() == 0.0

    @pytest.mark.parametrize("dirty", ["nan", "inf", "-inf"])
    def test_non_finite_budget_falls_back_to_60(self, monkeypatch, dirty):
        from plugins.qq_agent_adapter.lifecycle import _shutdown_budget

        monkeypatch.setenv("AGENT_SHUTDOWN_BUDGET", dirty)
        assert _shutdown_budget() == 60.0

    def test_invalid_timeout_falls_back_to_30(self, monkeypatch):
        from plugins.qq_agent_adapter.lifecycle import _flush_timeout

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "abc")
        assert _flush_timeout() == 30.0
        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "-3")
        assert _flush_timeout() == 0.0, "负值 = 不设限"

    @pytest.mark.parametrize("dirty", ["nan", "inf", "-inf"])
    def test_non_finite_timeout_falls_back_to_30(self, monkeypatch, dirty):
        """L6（来源: REVIEW-c472e56..733f57e）：nan/inf 不再静默退化为 0（不限时）。"""
        from plugins.qq_agent_adapter.lifecycle import _flush_timeout

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", dirty)
        assert _flush_timeout() == 30.0

    @pytest.mark.asyncio
    async def test_shutdown_waits_for_in_flight_real_debouncer(self, monkeypatch):
        """真实 Debouncer 的在飞窗口必须先完成，memory 才能关闭。"""
        from plugins.qq_agent_adapter.debounce import Debouncer

        d = Debouncer(delay=0.01)
        started = asyncio.Event()
        release = asyncio.Event()
        flush_started = asyncio.Event()
        order: list[str] = []

        async def runner(parts):
            started.set()
            await release.wait()
            order.append("runner_done")

        await d.push("k", "m", runner)
        await asyncio.wait_for(started.wait(), timeout=1)
        original_flush = d.flush_all

        async def observed_flush(deadline=None):
            flush_started.set()
            return await original_flush(deadline=deadline)

        monkeypatch.setattr(d, "flush_all", observed_flush)

        class FakeMemory:
            async def aclose(self):
                order.append("memory_closed")

        shutdown = asyncio.create_task(
            shutdown_agent(
                debouncer=d,
                memory=FakeMemory(),
                scheduler=None,
                budget=1,
                close_reserve=0,
            )
        )
        await asyncio.wait_for(flush_started.wait(), timeout=1)
        try:
            assert order == [], "flush 未完成前不得关闭 memory"
        finally:
            release.set()
            await shutdown

        assert order == ["runner_done", "memory_closed"]

    @pytest.mark.asyncio
    async def test_shutdown_deadline_bounds_real_debouncer_flush(
        self, monkeypatch, caplog
    ):
        """M3 回归（**真实 Debouncer**）：deadline 必须真正约束 flush 总时长。

        旧实现用外层 wait_for 限时，被 flush_all 逐窗口的 asyncio.shield 吞掉
        取消——0.5s 限时实等全部窗口（已复现 2.10s），TimeoutError 分支不可达、
        旧 FakeDebouncer（裸 sleep 可被 cancel）测试假通过。
        """
        import time

        from plugins.qq_agent_adapter.debounce import Debouncer

        done: list[int] = []

        async def runner(parts):
            await asyncio.sleep(0.4)
            done.append(len(parts))

        d = Debouncer(delay=60, max_parts=20)
        for i in range(6):
            await d.push(f"sess-{i}", f"m{i}", runner)

        monkeypatch.setenv("AGENT_SHUTDOWN_FLUSH_TIMEOUT", "0.5")
        import plugins.qq_agent_adapter.lifecycle as lc

        t0 = time.monotonic()
        with caplog.at_level(logging.ERROR, logger=lc.logger.name):
            await shutdown_agent(debouncer=d, memory=None, scheduler=None)
        elapsed = time.monotonic() - t0

        assert elapsed < 2.0, (
            f"deadline 必须约束总等待（旧实现实等 {elapsed:.2f}s 跑完全部窗口）"
        )
        assert len(done) <= 2, "deadline 到点后不得继续执行后续窗口"
        assert any("放弃" in r.message for r in caplog.records)
        assert d.pending_keys() == [], "窗口已出队（放弃即明确丢弃，不再滞留）"


# ---------------------------------------------------------------- L5


# ------------------------------------------------- 评审 M3：PG 回退池关闭
class TestInitMemoryFallback:
    """_init_memory：PG init 失败回退 InMemory 前必须关闭已建成的池。

    评审 M3（REVIEW-46c85d1..6ec3f7c）：旧实现直接丢弃失败的 PgMemoryStore，
    其 asyncpg 池从未 aclose → 泄漏连接伴随进程终生。
    """

    @pytest.mark.asyncio
    async def test_pg_failure_closes_pool_before_fallback(self, monkeypatch):
        from agentcore.memory.store import InMemoryMemoryStore
        from plugins.qq_agent_adapter import _init_memory

        closed = []

        class FakePg:
            def __init__(self, *a, **kw):
                self.pool = object()  # init 前或中途已建成池

            async def init(self):
                raise RuntimeError("ddl boom")

            async def aclose(self):
                closed.append(1)
                self.pool = None

        monkeypatch.setattr("agentcore.memory.store.PgMemoryStore", FakePg)
        memory = await _init_memory("postgresql://x", dim=64)
        assert isinstance(memory, InMemoryMemoryStore)
        assert memory.db_url == "postgresql://x", "M6：降级必须保留已配置 DB 标记"
        assert memory.db_mode == "memory-fallback"
        assert closed == [1], "回退前必须 aclose 失败的 PG 存储"

    @pytest.mark.asyncio
    async def test_migration_error_fails_closed(self, monkeypatch):
        """H1（REVIEW-ee39c8e..e55cab5）：迁移/修复异常统一为 MigrationError 后，
        启动必须失败而不是回退 InMemory——否则用户以为记忆在 PG，重启即丢。"""
        from agentcore.memory.migrate import MigrationError
        from plugins.qq_agent_adapter import _init_memory

        closed = []

        class FakePg:
            def __init__(self, *a, **kw):
                self.pool = object()

            async def init(self):
                raise MigrationError("ddl typo")

            async def aclose(self):
                closed.append(1)
                self.pool = None

        monkeypatch.setattr("agentcore.memory.store.PgMemoryStore", FakePg)
        with pytest.raises(MigrationError):
            await _init_memory("postgresql://x", dim=64)
        assert closed == [1], "fail-closed 前同样要关掉已建成的池"

    @pytest.mark.asyncio
    async def test_pg_init_success_returns_pg(self, monkeypatch):
        from plugins.qq_agent_adapter import _init_memory

        captured = {}

        class FakePg:
            def __init__(self, *a, **kw):
                captured.update(kw)

            async def init(self):
                pass

        monkeypatch.setattr("agentcore.memory.store.PgMemoryStore", FakePg)
        memory = await _init_memory("postgresql://x", dim=64, dim_verified=True)
        assert isinstance(memory, FakePg)
        assert captured == {"dim": 64, "dim_verified": True}, (
            "REVIEW-410762e..workdir L3：启动必须传播探测验证状态"
        )

    @pytest.mark.asyncio
    async def test_no_db_url_returns_inmemory(self):
        from agentcore.memory.store import InMemoryMemoryStore
        from plugins.qq_agent_adapter import _init_memory

        memory = await _init_memory("", dim=64)
        assert isinstance(memory, InMemoryMemoryStore)

    @pytest.mark.asyncio
    async def test_aclose_failure_does_not_block_fallback(self, monkeypatch):
        """aclose 自身失败也不能挡住回退（降级路径永不抛）。"""
        from agentcore.memory.store import InMemoryMemoryStore
        from plugins.qq_agent_adapter import _init_memory

        class FakePg:
            def __init__(self, *a, **kw):
                self.pool = object()

            async def init(self):
                raise RuntimeError("ddl boom")

            async def aclose(self):
                raise RuntimeError("aclose boom")

        monkeypatch.setattr("agentcore.memory.store.PgMemoryStore", FakePg)
        memory = await _init_memory("postgresql://x", dim=64)
        assert isinstance(memory, InMemoryMemoryStore)
