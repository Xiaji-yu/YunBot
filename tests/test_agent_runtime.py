"""共享运行时：幂等构建、双平台钩子、通知隔离与停机顺序。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from plugins.agent_runtime import extensions as ext_mod
from plugins.agent_runtime.runtime import AgentRuntime, ensure_runtime, shutdown_runtime


class _FakeScheduler:
    def __init__(self, **kw):
        self.timezone = kw.get("timezone")
        self.started = False
        self.drained = False
        self.jobs: list[tuple] = []
        self.order = None

    def add_interval(self, *a, **kw):
        self.jobs.append(("interval", a))
        return True

    def add_cron(self, *a, **kw):
        self.jobs.append(("cron", a))
        return True

    def start(self):
        self.started = True

    async def drain(self, timeout):
        self.drained = True
        if self.order is not None:
            self.order.append("scheduler.drain")


class _FakeHealth:
    def __init__(self, **kw):
        self.kw = kw
        self.stops = 0
        self.order = None

    async def start(self):
        return None

    async def stop(self):
        self.stops += 1
        if self.order is not None:
            self.order.append("health.stop")


class _RecorderDebouncer:
    def __init__(self, name, order):
        self.name = name
        self.order = order
        self.flushes = 0

    async def flush_all(self, deadline=None):
        self.flushes += 1
        self.order.append(f"{self.name}:flush")
        return 0, 0


@pytest.fixture
def isolated_runtime_env(monkeypatch, tmp_path):
    saved = dict(ext_mod._EXTENSIONS)
    ext_mod.clear_extensions()
    monkeypatch.setenv("AGENT_CONFIG", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "agent:\n  max_iterations: 2\nskills:\n  default_permission: public\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setenv("PERSONAS_DIR", str(tmp_path / "personas"))
    monkeypatch.setenv("AGENT_ARCHIVE_ENABLED", "0")
    monkeypatch.setenv("AGENT_BACKUP_ENABLED", "0")
    monkeypatch.setenv("AGENT_GROUP_STATS", "0")
    monkeypatch.setenv("AGENT_GROUP_ARCHIVE", "0")
    monkeypatch.delenv("AGENT_WEB_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # 防御：写入端点测试可能把 EMBEDDING_* 留在进程 env（见 test_web_settings_write），
    # 不清掉会让启动时的 probe_dim() 发真实请求并多发一条告警通知。
    monkeypatch.delenv("EMBEDDING_BASE_URL", raising=False)
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    import agentcore.scheduler as sched_mod
    import plugins.qq_agent_adapter.boot_marker as bm_mod
    import plugins.qq_agent_adapter.health as health_mod

    monkeypatch.setattr(sched_mod, "AgentScheduler", _FakeScheduler)
    monkeypatch.setattr(health_mod, "HealthMonitor", _FakeHealth)
    monkeypatch.setattr(bm_mod, "write_boot_marker", lambda: True)
    try:
        yield tmp_path
    finally:
        ext_mod.clear_extensions()
        for ext in saved.values():
            ext_mod.register_extension(ext)


@pytest.mark.asyncio
async def test_ensure_runtime_idempotent_concurrent_and_extension_order(
    isolated_runtime_env,
):
    events: list[str] = []

    def make_ext(name, order, fail_prepare=False):
        async def prepare(rt):
            events.append(f"{name}:prepare")

        async def skills(rt):
            events.append(f"{name}:skills")

        async def jobs(rt):
            events.append(f"{name}:jobs")

        return ext_mod.PlatformExtension(
            name=name,
            order=order,
            prepare=prepare,
            register_skills=skills,
            register_jobs=jobs,
        )

    ext_mod.register_extension(make_ext("b", 20))
    ext_mod.register_extension(make_ext("a", 10))
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))

    r1, r2 = await asyncio.gather(ensure_runtime(driver), ensure_runtime(driver))
    assert isinstance(r1, AgentRuntime) and r1 is r2
    assert driver._agent_runtime is r1
    assert r1.started and r1.memory is not None and r1.engine is not None
    assert r1.scheduler is not None and r1.scheduler.started
    assert driver._agent_memory is r1.memory
    assert driver._agent_engine is r1.engine
    assert driver._agent_scheduler is r1.scheduler
    # 任意顺序 ensure 只构建一次，hook 按 order 执行
    assert events == [
        "a:prepare",
        "b:prepare",
        "a:skills",
        "b:skills",
        "a:jobs",
        "b:jobs",
    ]
    assert await ensure_runtime(driver) is r1
    assert events.count("a:prepare") == 1


@pytest.mark.asyncio
async def test_shutdown_order_hooks_notification_isolation_and_idempotency(
    isolated_runtime_env,
):
    order: list[str] = []
    seen_notify: list[str] = []
    failures = {"a"}

    async def prepare_a(rt):
        async def notify(text):
            failures.discard("a")
            raise RuntimeError("boom")

        async def quiesce():
            order.append("a:quiesce")

        async def closer():
            order.append("a:closer")

        rt.register_notifier("a", notify)
        rt.register_quiesce("a", quiesce)
        rt.register_debouncer("a", lambda: deb_a)
        rt.register_extra_closer("a", closer)

    async def prepare_b(rt):
        async def notify(text):
            seen_notify.append(text)

        async def quiesce():
            order.append("b:quiesce")

        async def closer():
            order.append("b:closer")

        rt.register_notifier("b", notify)
        rt.register_quiesce("b", quiesce)
        rt.register_debouncer("b", lambda: deb_b)
        rt.register_extra_closer("b", closer)

    deb_a = _RecorderDebouncer("a", order)
    deb_b = _RecorderDebouncer("b", order)
    ext_mod.register_extension(
        ext_mod.PlatformExtension(name="a", order=10, prepare=prepare_a)
    )
    ext_mod.register_extension(
        ext_mod.PlatformExtension(name="b", order=20, prepare=prepare_b)
    )
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))
    rt = await ensure_runtime(driver)
    rt.scheduler.order = order  # type: ignore[attr-defined]
    rt.health.order = order  # type: ignore[attr-defined]

    # 记录 memory.aclose 在 extra closer 之前
    original_memory = rt.memory

    async def real_aclose():
        order.append("memory.aclose")

    original_memory.aclose = real_aclose

    await rt.notify_superusers("提醒")
    assert seen_notify == ["提醒"]  # a 抛错被隔离，b 仍收到

    await shutdown_runtime(driver)
    await shutdown_runtime(driver)
    assert order[0] == "scheduler.drain"
    assert order.index("scheduler.drain") < order.index("health.stop")
    assert order.index("health.stop") < order.index("a:quiesce")
    assert order.index("a:quiesce") < order.index("a:flush")
    assert order.index("b:quiesce") < order.index("b:flush")
    assert "b:quiesce" in order
    assert order.index("a:flush") < order.index("memory.aclose")
    assert order.index("memory.aclose") < order.index("a:closer")
    assert order.index("memory.aclose") < order.index("b:closer")
    assert deb_a.flushes == 1 and deb_b.flushes == 1
    assert order.count("scheduler.drain") == 1
    assert order.count("a:closer") == 1 and order.count("b:closer") == 1


@pytest.mark.asyncio
async def test_ensure_runtime_failure_is_shared_and_not_retried(
    isolated_runtime_env, monkeypatch
):
    calls = 0

    async def fail_start(self):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        raise RuntimeError("boot failed")

    monkeypatch.setattr(AgentRuntime, "start", fail_start)
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))

    first, second = await asyncio.gather(
        ensure_runtime(driver), ensure_runtime(driver), return_exceptions=True
    )
    assert calls == 1
    assert isinstance(first, RuntimeError) and first is second
    with pytest.raises(RuntimeError, match="boot failed"):
        await ensure_runtime(driver)
    assert calls == 1


@pytest.mark.asyncio
async def test_shutdown_cancellation_does_not_mark_complete_early(
    isolated_runtime_env, monkeypatch
):
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))
    rt = AgentRuntime(driver)
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_shutdown():
        started.set()
        await release.wait()

    monkeypatch.setattr(rt, "_do_shutdown", blocked_shutdown)
    task = asyncio.create_task(rt.shutdown())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert rt.shutdown_complete is False

    release.set()
    await rt.shutdown()
    assert rt.shutdown_complete is True


@pytest.mark.asyncio
@pytest.mark.parametrize("registration_order", [("feishu", "qq"), ("qq", "feishu")])
async def test_platform_startup_order_is_deterministic(
    isolated_runtime_env, registration_order
):
    events: list[str] = []

    def make_ext(name: str, order: int):
        async def prepare(_rt):
            events.append(name)

        return ext_mod.PlatformExtension(name=name, order=order, prepare=prepare)

    by_name = {"qq": make_ext("qq", 10), "feishu": make_ext("feishu", 20)}
    for name in registration_order:
        ext_mod.register_extension(by_name[name])
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))
    await ensure_runtime(driver)
    assert events == ["qq", "feishu"]
    await shutdown_runtime(driver)


@pytest.mark.asyncio
async def test_shutdown_dedupes_shared_debouncer(isolated_runtime_env):
    order: list[str] = []
    debouncer = _RecorderDebouncer("shared", order)

    async def prepare(rt):
        rt.register_debouncer("qq", lambda: debouncer)
        rt.register_debouncer("feishu", lambda: debouncer)

    ext_mod.register_extension(ext_mod.PlatformExtension(name="both", prepare=prepare))
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))
    await ensure_runtime(driver)
    await shutdown_runtime(driver)
    assert debouncer.flushes == 1


@pytest.mark.asyncio
async def test_disabled_feishu_extension_does_not_register_channel(
    isolated_runtime_env, monkeypatch
):
    # 未配置飞书凭据：飞书 extension 仍可 prepare，但 controller.start 静默跳过
    monkeypatch.delenv("FEISHU_APP_ID", raising=False)
    monkeypatch.delenv("FEISHU_APP_SECRET", raising=False)
    from plugins.agent_runtime.extensions import PlatformExtension
    from plugins.feishu_agent_adapter import FeishuPlatform, _feishu_prepare

    ext_mod.register_extension(
        PlatformExtension(name="feishu-test", order=30, prepare=_feishu_prepare)
    )
    driver = SimpleNamespace(bots={}, config=SimpleNamespace(superusers=set()))
    rt = await ensure_runtime(driver)
    controller = rt.services["feishu_controller"]
    assert isinstance(controller, FeishuPlatform)
    assert controller.config.enabled is False
    assert await controller.start() is False
    assert controller.transport is None
    await shutdown_runtime(driver)
