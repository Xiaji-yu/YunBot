import asyncio
import logging

import pytest

from plugins.qq_agent_adapter.debounce import Debouncer


@pytest.mark.asyncio
async def test_merge_quick_messages_then_single_run():
    d = Debouncer(delay=0.05)
    calls = []

    async def runner(parts):
        calls.append(parts)

    await d.push("k", {"t": "你好"}, runner)
    await asyncio.sleep(0.01)
    await d.push("k", {"t": "我补充一下"}, runner)
    await asyncio.sleep(0.15)  # 超过窗口

    assert len(calls) == 1
    assert len(calls[0]) == 2  # 两条合并
    assert calls[0][0]["t"] == "你好"
    assert calls[0][1]["t"] == "我补充一下"
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_separate_keys_do_not_merge():
    d = Debouncer(delay=0.05)
    calls = []

    async def runner(parts):
        calls.append(parts)

    await d.push("k1", {"t": "a"}, runner)
    await asyncio.sleep(0.01)
    await d.push("k2", {"t": "b"}, runner)
    await asyncio.sleep(0.15)

    assert len(calls) == 2
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_runner_exception_does_not_break():
    """runner 抛错后：防抖器必须仍然可用（后续窗口照常结算）。

    原用例两条断言恒真（pending 在执行前已 pop、calls 从未 append），
    去掉 _run_parts 的异常吞没也不会失败 —— 这里改成真正的行为断言。
    """
    d = Debouncer(delay=0.02)
    invoked = []

    async def bad_runner(parts):
        invoked.append(list(parts))
        raise RuntimeError("boom")

    async def good_runner(parts):
        invoked.append(list(parts))

    await d.push("k", {"t": "a"}, bad_runner)
    await asyncio.sleep(0.08)
    assert invoked == [[{"t": "a"}]], "失败的 runner 必须真的被调用过"

    await d.push("k", {"t": "b"}, good_runner)
    await asyncio.sleep(0.08)
    assert invoked[-1] == [{"t": "b"}], "异常之后防抖器必须仍能正常工作"
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_zero_delay_runs_immediately():
    """delay=0 必须在 push 返回**之前**同步跑完 runner（不走窗口任务）。

    原断言在 sleep(0.01) 之后计数——把实现改成 create_task 一样通过，
    「立即」这个行为没有被验证。
    """
    d = Debouncer(delay=0)
    calls = []

    async def runner(parts):
        calls.append(parts)

    await d.push("k", {"t": "a"}, runner)
    assert calls == [[{"t": "a"}]], "push 返回时 runner 必须已执行（不是排任务）"
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_zero_delay_serializes_same_key():
    """关闭防抖只关闭合并；同 key 仍必须严格 start1→done1→start2→done2。"""
    d = Debouncer(delay=0)
    order: list[tuple[str, str]] = []
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()

    async def runner(parts):
        label = parts[0]
        order.append(("start", label))
        if label == "one":
            first_started.set()
            await release_first.wait()
        else:
            second_started.set()
        order.append(("done", label))

    first = asyncio.create_task(d.push("k", "one", runner))
    await asyncio.wait_for(first_started.wait(), timeout=1)
    second = asyncio.create_task(d.push("k", "two", runner))
    try:
        await asyncio.sleep(0)  # 仅让出事件循环，等待第二个 push 排到锁上
        assert second_started.is_set() is False
        assert order == [("start", "one")]
    finally:
        release_first.set()
        await asyncio.gather(first, second, return_exceptions=True)

    assert order == [
        ("start", "one"),
        ("done", "one"),
        ("start", "two"),
        ("done", "two"),
    ]


@pytest.mark.asyncio
async def test_runner_serialized_per_key():
    # M10：LLM 长延迟下，同 key 新窗口不会与在途 runner 并发执行
    d = Debouncer(delay=0.02)
    order = []
    in_flight = False

    async def slow_runner(parts):
        nonlocal in_flight
        assert not in_flight, "同 key 不得并发执行 runner"
        in_flight = True
        order.append(("start", parts[0]["t"]))
        await asyncio.sleep(0.08)
        order.append(("end", parts[0]["t"]))
        in_flight = False

    await d.push("k", {"t": "第一段"}, slow_runner)
    await asyncio.sleep(0.05)  # 第一段已进入 runner 执行
    await d.push("k", {"t": "第二段"}, slow_runner)  # 在途时到达 → 新窗口
    await asyncio.sleep(0.2)

    assert [o[0] for o in order] == ["start", "end", "start", "end"]


@pytest.mark.asyncio
async def test_key_lock_persist_no_eviction():
    """L23：per-key 锁创建后不再淘汰。

    旧实现 runner 结束后 pop 锁：release 后、等待者唤醒前 pop 会把等待者留在
    孤儿锁上，新窗口另建新锁并发执行。改为不清理后，同 key 的锁对象跨多次
    执行保持稳定，串行不变量不依赖清理时机。
    """
    d = Debouncer(delay=0.01)
    in_flight = False

    async def runner(parts):
        nonlocal in_flight
        assert not in_flight, "同 key 不得并发执行 runner"
        in_flight = True
        await asyncio.sleep(0.02)
        in_flight = False

    for i in range(3):
        await d.push("k", {"t": i}, runner)
        await asyncio.sleep(0.05)  # 窗口到期 + runner 执行完（旧实现此刻已 pop 锁）

    assert "k" in d._key_locks, "锁不应被清理淘汰"
    lock = d._key_locks["k"]
    for i in range(3, 5):
        await d.push("k", {"t": i}, runner)
        await asyncio.sleep(0.05)
    assert d._key_locks["k"] is lock, "后续窗口必须复用同一把锁（杜绝孤儿锁竞态）"


@pytest.mark.asyncio
async def test_push_during_runner_not_split():
    # M10：窗口边界（runner 在途）到达的消息不把「半句+补充」拆成两次并发调用
    d = Debouncer(delay=0.02)
    calls = []

    async def runner(parts):
        calls.append([p["t"] for p in parts])
        await asyncio.sleep(0.05)

    await d.push("k", {"t": "半句"}, runner)
    await asyncio.sleep(0.05)  # 第一个窗口到期，runner 开始执行
    await d.push("k", {"t": "补充"}, runner)
    await asyncio.sleep(0.2)

    assert len(calls) == 2
    assert calls[0] == ["半句"]
    assert calls[1] == ["补充"]


@pytest.mark.asyncio
async def test_flush_all_runs_pending_windows():
    # L1：停机前 flush，未到期消息不静默丢失
    d = Debouncer(delay=60)  # 窗口极长，正常永远不会触发
    calls = []

    async def runner(parts):
        calls.append([p["t"] for p in parts])

    await d.push("k1", {"t": "a"}, runner)
    await d.push("k2", {"t": "b"}, runner)
    assert d.pending_keys() == ["k1", "k2"]

    await d.flush_all()
    assert sorted(calls) == [["a"], ["b"]]
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_flush_all_survives_cancelled_window():
    """M5：单个窗口被取消（CancelledError 属 BaseException）不能中断整批 flush。

    旧实现 `_run_parts` 只捕 Exception，CancelledError 会穿透 flush_all 的循环，
    导致同一批里排在后面的窗口消息仍然静默丢失——恰好是 L1 想防的那件事。
    """
    d = Debouncer(delay=60)
    flushed = []

    async def cancelling_runner(parts):
        flushed.append(parts[0]["t"])
        raise asyncio.CancelledError()

    async def normal_runner(parts):
        flushed.append(parts[0]["t"])

    await d.push("k_cancel", {"t": "被取消"}, cancelling_runner)
    await d.push("k_ok", {"t": "应仍被处理"}, normal_runner)

    await d.flush_all()

    assert "应仍被处理" in flushed, "前一个窗口被取消后，后续窗口仍必须被 flush"
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_flush_all_isolates_runner_exception():
    """M5：某个窗口抛异常也不能影响同批其它窗口。"""
    d = Debouncer(delay=60)
    flushed = []

    async def boom(parts):
        raise RuntimeError("boom")

    async def ok(parts):
        flushed.append(parts[0]["t"])

    await d.push("k1", {"t": "坏"}, boom)
    await d.push("k2", {"t": "好"}, ok)

    await d.flush_all()
    assert flushed == ["好"]
    assert d.pending_keys() == []


@pytest.mark.asyncio
async def test_flush_external_cancel_waits_for_inner_runner():
    """外部取消不能把 inner runner 留到 memory 关闭之后继续跑。"""
    d = Debouncer(delay=60)
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def runner(parts):
        started.set()
        await release.wait()
        finished.set()

    await d.push("k", {"t": "a"}, runner)
    task = asyncio.create_task(d.flush_all())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert finished.is_set() is False
    assert task.done() is False, "flush 必须等待 inner runner，而非向外抛取消"
    release.set()
    assert await task == (1, 0)
    assert finished.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("delay", [0, 0.01])
async def test_flush_all_waits_for_in_flight_runner(delay):
    """已离开 pending 的窗口必须被 flush 等待，不能返回 (0, 0) 就离场。"""
    d = Debouncer(delay=delay)
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def runner(parts):
        started.set()
        await release.wait()
        finished.set()

    push_task = asyncio.create_task(d.push("k", "m", runner))
    await asyncio.wait_for(started.wait(), timeout=1)
    if delay > 0:
        await push_task
    assert d.pending_keys() == []

    flush_task = asyncio.create_task(d.flush_all())
    try:
        await asyncio.sleep(0)  # 让 flush 快照并等待 in-flight，不依赖计时 sleep
        assert finished.is_set() is False
        assert flush_task.done() is False
    finally:
        release.set()
        await push_task
        result = await flush_task

    assert result == (1, 0)
    assert finished.is_set()


@pytest.mark.asyncio
async def test_flush_all_deadline_cancels_in_flight_runner():
    """deadline 到点必须取消在执行的 runner，并准确计为放弃。"""
    d = Debouncer(delay=0.01)
    started = asyncio.Event()
    release = asyncio.Event()
    cancelled = asyncio.Event()

    async def runner(parts):
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    await d.push("k", "m", runner)
    await asyncio.wait_for(started.wait(), timeout=1)
    try:
        assert await d.flush_all(deadline=0) == (0, 1)
        assert cancelled.is_set()
    finally:
        release.set()


@pytest.mark.asyncio
async def test_flush_all_deadline_waits_for_cancelled_runner_cleanup():
    """deadline 取消后的清理阶段也必须挡住 flush 自身的外部取消。"""
    d = Debouncer(delay=0)
    started = asyncio.Event()
    release = asyncio.Event()
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()

    async def runner(parts):
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cleanup_started.set()
            await release_cleanup.wait()
            cleanup_finished.set()
            raise

    push_task = asyncio.create_task(d.push("k", "m", runner))
    await asyncio.wait_for(started.wait(), timeout=1)
    flush_task = asyncio.create_task(d.flush_all(deadline=0))
    try:
        await asyncio.wait_for(cleanup_started.wait(), timeout=1)
        flush_task.cancel()
        for _ in range(10):
            if flush_task.done():
                break
            await asyncio.sleep(0)
        assert flush_task.done() is False, "flush 不得在 runner 清理完成前离场"
        assert cleanup_finished.is_set() is False
    finally:
        release_cleanup.set()
        release.set()
        await asyncio.gather(push_task, return_exceptions=True)
        flush_results = await asyncio.gather(flush_task, return_exceptions=True)

    assert cleanup_finished.is_set()
    assert flush_results == [(0, 1)]


@pytest.mark.asyncio
async def test_flush_all_rejects_push_while_in_flight():
    """停机 flush 开始后拒绝新派发；即使 delay=0 也不能绕过关闭状态。"""
    d = Debouncer(delay=0)
    started = asyncio.Event()
    release = asyncio.Event()
    late_calls: list[list[object]] = []

    async def runner(parts):
        started.set()
        await release.wait()

    async def late_runner(parts):
        late_calls.append(parts)

    push_task = asyncio.create_task(d.push("k", "running", runner))
    await asyncio.wait_for(started.wait(), timeout=1)
    flush_task = asyncio.create_task(d.flush_all())
    try:
        await asyncio.sleep(0)  # 让 flush 进入关闭状态并等待当前 runner
        accepted = await d.push("k", "late", late_runner)
        assert accepted is False
        assert late_calls == []
    finally:
        release.set()
        await push_task
        result = await flush_task

    assert result == (1, 0)


# ==========================================================================
# REVIEW 批次回归（原 test_review_concurrency_fixes / test_review_5_fixes）
# ==========================================================================


# 来源: REVIEW-c472e56..733f57e M3 TestFlushAllDeadline
class TestFlushAllDeadline:
    @pytest.mark.asyncio
    async def test_deadline_returns_counts_and_abandons_rest(self):
        """flush_all(deadline) 原生限时：返回 (已执行, 放弃)，到点不再排新窗口。

        旧实现 lifecycle 用外层 wait_for 限时，被逐窗口 shield 吞掉取消——
        0.5s 限时实等 2.10s 跑完全部窗口，TimeoutError 分支不可达（已复现）。
        """
        d = Debouncer(delay=60, max_parts=20)
        done: list[str] = []

        async def runner(parts):
            await asyncio.sleep(0.4)
            done.append(parts[0]["t"])

        for i in range(6):
            await d.push(f"s{i}", {"t": f"m{i}"}, runner)

        t0 = asyncio.get_running_loop().time()
        flushed, abandoned = await d.flush_all(deadline=0.5)
        elapsed = asyncio.get_running_loop().time() - t0

        assert elapsed < 2.0, f"deadline 必须约束总时长（实测 {elapsed:.2f}s）"
        assert flushed + abandoned == 6
        assert flushed <= 2, "到点后不得继续执行后续窗口"
        assert abandoned >= 4
        assert len(done) == flushed
        assert d.pending_keys() == []

    @pytest.mark.asyncio
    async def test_no_deadline_flushes_everything(self):
        """不带 deadline（timeout=0 的 lifecycle 语义）行为不变：全部跑完。"""
        d = Debouncer(delay=60, max_parts=20)
        done: list[str] = []

        async def runner(parts):
            await asyncio.sleep(0.01)
            done.append(parts[0]["t"])

        for i in range(3):
            await d.push(f"s{i}", {"t": f"m{i}"}, runner)
        flushed, abandoned = await d.flush_all()
        assert (flushed, abandoned) == (3, 0)
        assert len(done) == 3


# 来源: REVIEW-a604023..679c9b3 第三批 TestDebounceBurstCap
class TestDebounceBurstCap:
    @pytest.mark.asyncio
    async def test_burst_flushes_immediately_without_loss(self):
        """突发刷屏达到上限即结算本批（不丢内容、单窗口不膨胀）。"""
        from plugins.qq_agent_adapter.debounce import Debouncer

        seen: list[list] = []
        done = asyncio.Event()

        async def runner(parts):
            seen.append(parts)
            done.set()

        deb = Debouncer(delay=30, max_parts=3)
        for i in range(3):
            await deb.push("k", i, runner)

        await asyncio.wait_for(done.wait(), timeout=2)
        assert len(seen) == 1
        assert seen[0] == [0, 1, 2], "达到上限应立即结算，且内容完整"
        assert deb.pending_keys() == [], "结算后应开新窗口（旧窗口已清空）"

    @pytest.mark.asyncio
    async def test_below_cap_still_debounces(self):
        from plugins.qq_agent_adapter.debounce import Debouncer

        seen: list[list] = []

        async def runner(parts):
            seen.append(parts)

        deb = Debouncer(delay=0.05, max_parts=10)
        await deb.push("k", 1, runner)
        await asyncio.sleep(0.12)
        assert len(seen) == 1 and seen[0] == [1]


# 来源: REVIEW-679c9b3..c472e56 第五批 TestDebounceMaxPartsOne / TestBurstTaskKeepsReference
class TestDebounceMaxPartsOne:
    @pytest.mark.asyncio
    async def test_max_parts_one_does_not_crash_and_delivers(self):
        """max_parts=1 是文档化合法配置（每条消息独立请求）。

        原缺陷：burst 分支对新建 entry 的 task=None 调 cancel() 抛 AttributeError，
        且抛在 pop 之前 → entry 残留 _pending → 该会话此后每条消息都炸（runner 0 次）。
        """
        deb = Debouncer(delay=30, max_parts=1)
        seen: list[list] = []
        first = asyncio.Event()
        second = asyncio.Event()

        async def runner(parts):
            seen.append(list(parts))
            (first if len(seen) == 1 else second).set()

        await deb.push("k", "消息1", runner)  # 修复前：AttributeError 就在这
        await asyncio.wait_for(first.wait(), timeout=2)
        await deb.push("k", "消息2", runner)  # 修复前：残留 entry 让第二条同样炸
        await asyncio.wait_for(second.wait(), timeout=2)

        assert seen == [["消息1"], ["消息2"]], "每条消息独立成批送达"
        assert deb.pending_keys() == [], "结算后不得残留窗口"

    @pytest.mark.asyncio
    async def test_max_parts_one_sequential_messages_all_delivered(self):
        """连发 5 条、每条都达到上限：5 批全部送达（不丢、不并）。"""
        deb = Debouncer(delay=30, max_parts=1)
        seen: list[list] = []

        async def runner(parts):
            seen.append(list(parts))

        for i in range(5):
            await deb.push("k", i, runner)
        await asyncio.sleep(0.05)  # burst 结算在后台跑，让出事件循环
        assert seen == [[0], [1], [2], [3], [4]]
        assert deb.pending_keys() == []


# ---------------------------------------------------------------- L4
class TestBurstTaskKeepsReference:
    @pytest.mark.asyncio
    async def test_background_tasks_tracked_and_released(self):
        """突发结算任务必须被强引用（asyncio 只持弱引用），完成后自动移除。"""
        deb = Debouncer(delay=30, max_parts=2)
        done = asyncio.Event()

        async def runner(parts):
            done.set()

        await deb.push("k", 1, runner)
        await deb.push("k", 2, runner)  # 达到上限 → burst 后台结算
        # 精确断言 **burst 位点**（_run_parts）的任务被持引用——窗口任务
        # entry["task"] 本来就有引用，若只查集合非空会把它掩盖掉
        assert any(t.get_name().startswith("debounce-burst:") for t in deb._bg_tasks), (
            f"burst 结算任务应被持引用，实际：{[t.get_name() for t in deb._bg_tasks]}"
        )
        await asyncio.wait_for(done.wait(), timeout=2)
        await asyncio.sleep(0)  # 让 done_callback 跑完
        assert deb._bg_tasks == set(), "任务完成后应从引用集合移除"

    @pytest.mark.asyncio
    async def test_burst_registered_before_pending_lock_released(self, monkeypatch):
        """burst 必须在释放 pending 锁前登记，否则停机可能漏掉刚离队的窗口。"""
        deb = Debouncer(delay=30, max_parts=1)
        original_spawn = deb._spawn_in_flight
        lock_states: list[bool] = []
        done = asyncio.Event()

        def checked_spawn(coro, key, name=None):
            lock_states.append(deb._lock.locked())
            return original_spawn(coro, key, name=name)

        async def runner(parts):
            done.set()

        monkeypatch.setattr(deb, "_spawn_in_flight", checked_spawn)
        await deb.push("k", "m", runner)
        await asyncio.wait_for(done.wait(), timeout=1)
        assert lock_states == [True], "burst 任务必须在 pending 临界区内完成登记"


# ---------------------------------------------------------------- F3
# 配置变化换实例时，旧实例的未到期窗口必须搬进新实例（否则停机 flush
# 拿的是新实例、旧窗口的消息对停机隐身：消息活着但永不被处理且无日志）。


@pytest.mark.asyncio
async def test_adopt_pending_moves_windows_and_cancels_old_jobs():
    """F3：adopt_pending 把旧实例的窗口搬进新实例并取消旧计时任务。"""
    old = Debouncer(delay=5.0)
    new = Debouncer(delay=5.0)
    calls = []

    async def runner(parts):
        calls.append(parts)

    await old.push("k", {"t": "半句"}, runner)
    assert old.pending_keys() == ["k"]
    moved = await new.adopt_pending(old)
    assert moved == 1
    # 旧实例已清空（停机 flush 只会看到新实例）
    assert old.pending_keys() == []
    assert new.pending_keys() == ["k"]
    task = new._pending["k"]["task"]
    assert task is not None and not task.done()
    task.cancel()


@pytest.mark.asyncio
async def test_config_change_keeps_pending_window_alive():
    """F3：模拟 _get_debouncer 的换实例路径——消息不得对停机隐身。"""
    old = Debouncer(delay=3.0)
    calls = []

    async def runner(parts):
        calls.append(parts)

    await old.push("g:777:u1", {"t": "在吗"}, runner)
    # 配置变化：AGENT_DEBOUNCE 3 → 5，_get_debouncer 换实例
    new = Debouncer(delay=5.0)
    await new.adopt_pending(old)
    # 停机 flush 新实例：窗口必须还在，消息被执行而不是静默丢失
    flushed, abandoned = await new.flush_all(deadline=2.0)
    assert flushed == 1, "换实例后旧窗口的消息必须仍可被 flush 到"
    assert abandoned == 0
    assert len(calls) == 1 and calls[0][0]["t"] == "在吗"


@pytest.mark.asyncio
async def test_adopt_pending_merges_same_key_without_losing_parts():
    old = Debouncer(delay=60)
    new = Debouncer(delay=60)
    calls = []

    async def runner(parts):
        calls.append(list(parts))

    await old.push("k", "old", runner)
    await new.push("k", "new", runner)
    assert await new.adopt_pending(old) == 1
    await new.flush_all()
    assert calls == [["old", "new"]]


@pytest.mark.asyncio
async def test_adopt_pending_shares_running_key_lock():
    old = Debouncer(delay=0.01)
    new = Debouncer(delay=0.01)
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()
    active = 0
    peak = 0

    async def runner(parts):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            if parts == ["old"]:
                first_started.set()
                await release_first.wait()
            else:
                second_started.set()
        finally:
            active -= 1

    await old.push("k", "old", runner)
    await asyncio.wait_for(first_started.wait(), timeout=1)
    try:
        await new.adopt_pending(old)
        await new.push("k", "new", runner)
        await asyncio.sleep(0.05)
        assert second_started.is_set() is False, "热切换后同 key runner 不得并发"
    finally:
        release_first.set()
    await asyncio.wait_for(second_started.wait(), timeout=1)
    assert peak == 1


@pytest.mark.asyncio
async def test_adopt_pending_shares_in_flight_with_new_flush():
    """热切换后，新实例的停机 flush 仍必须看到旧实例的在飞窗口。"""
    old = Debouncer(delay=0)
    new = Debouncer(delay=0)
    started = asyncio.Event()
    release = asyncio.Event()

    async def runner(parts):
        started.set()
        await release.wait()

    push_task = asyncio.create_task(old.push("k", "running", runner))
    await asyncio.wait_for(started.wait(), timeout=1)
    await new.adopt_pending(old)
    flush_task = asyncio.create_task(new.flush_all())
    try:
        await asyncio.sleep(0)
        assert flush_task.done() is False
    finally:
        release.set()
        await push_task
        result = await flush_task

    assert result == (1, 0)


@pytest.mark.asyncio
async def test_adopt_pending_inherits_closing_state():
    """旧实例已进入停机后，热切换出的新实例也必须拒绝新派发。"""
    old = Debouncer(delay=0)
    new = Debouncer(delay=0)
    calls = []

    async def runner(parts):
        calls.append(parts)

    assert await old.flush_all() == (0, 0)
    await new.adopt_pending(old)
    assert await new.push("k", "late", runner) is False
    assert calls == []


@pytest.mark.asyncio
async def test_adopted_old_instance_flush_closes_and_flushes_new_instance():
    """停机快照拿到旧实例时，热切换后的新窗口也必须被关闭并执行。"""
    old = Debouncer(delay=60)
    new = Debouncer(delay=60)
    calls: list[list[object]] = []

    async def runner(parts):
        calls.append(list(parts))

    await old.push("k", "pending", runner)
    assert await new.adopt_pending(old) == 1
    assert await old.flush_all() == (1, 0)
    assert calls == [["pending"]]
    assert new.pending_keys() == []
    assert await new.push("k", "late", runner) is False
    assert calls == [["pending"]]


def _stages(caplog) -> list[str]:
    """从 caplog 里按顺序抽出 [turn-trace] 的 stage 名。"""
    out = []
    for rec in caplog.records:
        msg = rec.getMessage()
        if msg.startswith("[turn-trace] "):
            out.append(msg.split(" ")[1])
    return out


class TestDispatchTrace:
    """派发路径埋点（2026-11-04 线上事故后加）。

    事故形态：`[msg]` 之后零日志，卡在防抖派发窗口，只能靠 DB 副作用反推。
    埋点的价值在于「看最后一条停在哪」——所以用例必须锁住两件事：
    正常路径上每一格都按顺序出现；挂住时最后一条精确指到卡住的那一格。
    """

    @pytest.mark.asyncio
    async def test_every_stage_appears_in_order(self, caplog):
        d = Debouncer(delay=0.05)
        ran = []

        async def runner(parts):
            ran.append(parts)

        with caplog.at_level(logging.INFO, logger="plugins.qq_agent_adapter.debounce"):
            await d.push("k", {"t": "hi"}, runner)
            await asyncio.sleep(0.2)

        stages = _stages(caplog)
        assert stages == [
            "push_new",
            "job_spawned",
            "job_woke",
            "job_dispatch",
            "keylock_wait",
            "keylock_acquired",
            "run_parts_done",
        ], stages
        assert len(ran) == 1

    @pytest.mark.asyncio
    async def test_trace_pins_the_stuck_stage(self, caplog):
        """runner 挂住时，最后一条必须精确指到「锁内」这一格。"""
        d = Debouncer(delay=0.05)
        release = asyncio.Event()

        async def hang(parts):
            await release.wait()

        with caplog.at_level(logging.INFO, logger="plugins.qq_agent_adapter.debounce"):
            await d.push("k", {"t": "hi"}, hang)
            await asyncio.sleep(0.2)
            stages = _stages(caplog)
            assert stages[-1] == "keylock_acquired", stages
            assert "run_parts_done" not in stages, stages
            release.set()
            await asyncio.sleep(0.05)
            assert _stages(caplog)[-1] == "run_parts_done"

    @pytest.mark.asyncio
    async def test_env_switch_silences_trace(self, monkeypatch, caplog):
        monkeypatch.setenv("AGENT_TURN_TRACE", "0")
        d = Debouncer(delay=0.05)

        async def runner(parts):
            pass

        with caplog.at_level(logging.INFO, logger="plugins.qq_agent_adapter.debounce"):
            await d.push("k", {"t": "hi"}, runner)
            await asyncio.sleep(0.2)

        assert _stages(caplog) == []
