"""Web「定时」页：频率 → cron 表达式、表单校验、jobs.json 落盘。

重点锁三件容易漂移的事：
- 星期字段是 **APScheduler** 口径（0=周一，不是传统 cron 的 0=周日）；
- 单双日是「日期单双号」，不是隔天；
- 新建/编辑后要写 sidecar 的下次时间，否则 tick 会把 next_run=0 当
  「立即跑一次」——Web 保存任务不该在保存瞬间投递一条消息。
"""

import datetime as dt
import json

import pytest

from plugins.qq_agent_adapter import cron_web

NOW = dt.datetime(2026, 11, 6, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))  # 周五


def _base(**kw):
    p = {
        "kind": "agent_turn",
        "name": "测试任务",
        "message": "做点事",
        "target": "private:10000",
        "freq": "daily",
        "time": "14:30",
    }
    p.update(kw)
    return p


class TestSchedule:
    def test_daily(self):
        s = cron_web.build_schedule(_base(), now=NOW)
        assert s["cron"] == "30 14 * * *"
        assert s["delete_after_run"] is False
        assert s["next_run"] == dt.datetime(2026, 11, 6, 14, 30, tzinfo=NOW.tzinfo)

    def test_weekly_uses_apscheduler_weekday(self):
        # 0=周一 … 6=周日。周五 10:00 + 周一/三 14:30 → 下周一。
        s = cron_web.build_schedule(_base(freq="weekly", weekdays=[0, 2]), now=NOW)
        assert s["cron"] == "30 14 * * 0,2"
        assert s["next_run"].weekday() == 0

    def test_weekdays_and_weekends(self):
        assert (
            cron_web.build_schedule(_base(freq="weekdays"), now=NOW)["cron"]
            == "30 14 * * 0-4"
        )
        assert (
            cron_web.build_schedule(_base(freq="weekends"), now=NOW)["cron"]
            == "30 14 * * 5,6"
        )

    def test_odd_even_are_calendar_days(self):
        assert (
            cron_web.build_schedule(_base(freq="odd"), now=NOW)["cron"]
            == "30 14 1-31/2 * *"
        )
        assert (
            cron_web.build_schedule(_base(freq="even"), now=NOW)["cron"]
            == "30 14 2-30/2 * *"
        )

    def test_monthly(self):
        s = cron_web.build_schedule(_base(freq="monthly", day=15), now=NOW)
        assert s["cron"] == "30 14 15 * *"

    def test_once_preserves_year(self):
        # REVIEW-web-overhaul M5
        s = cron_web.build_schedule(_base(freq="once", date="2029-11-10"), now=NOW)
        assert s["next_run"].year == 2029

    def test_once_future(self):
        s = cron_web.build_schedule(_base(freq="once", date="2026-11-10"), now=NOW)
        assert s["cron"] == "30 14 10 11 *"
        assert s["delete_after_run"] is True
        assert s["next_run"].day == 10

    def test_once_past_rejected(self):
        with pytest.raises(cron_web.CronWebError):
            cron_web.build_schedule(_base(freq="once", date="2026-11-01"), now=NOW)

    def test_custom_cron(self):
        s = cron_web.build_schedule(_base(freq="custom", cron="0 9 * * 6"), now=NOW)
        assert s["cron"] == "0 9 * * 6"
        assert s["next_run"].weekday() == 6  # 周日

    def test_custom_schedule_uses_requested_timezone(self):
        s = cron_web.build_schedule(
            _base(freq="custom", cron="0 9 * * *", tz="America/New_York")
        )
        assert s["tz"] == "America/New_York"
        assert str(s["next_run"].tzinfo) == "America/New_York"

    def test_bad_inputs_rejected(self):
        for bad in (
            _base(time="25:00"),
            _base(freq="weekly", weekdays=[]),
            _base(freq="weekly", weekdays=[7]),
            _base(freq="monthly", day=32),
            _base(freq="custom", cron=""),
            _base(freq="nope"),
        ):
            with pytest.raises(cron_web.CronWebError):
                cron_web.build_schedule(bad, now=NOW)


class TestNormalize:
    def test_defaults(self):
        item = cron_web.normalize_payload(_base(), {"10000"})
        assert item["enabled"] is True
        assert item["owner"] == "10000"
        assert item["cron"] == "30 14 * * *"
        assert item["next_run_ts"] > 0

    def test_trusted_requires_superuser_owner(self):
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(_base(trusted=True), {"10000"})
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(_base(trusted=True, owner="20000"), {"10000"})

    @pytest.mark.parametrize("raw", ["false", "0", "off", "disabled", "nope"])
    def test_trusted_dirty_strings_fail_closed(self, raw):
        item = cron_web.normalize_payload(_base(trusted=raw, owner="10000"), {"10000"})
        assert item["trusted"] is False
        assert item["enabled"] is True

    def test_enabled_dirty_string_fails_closed(self):
        item = cron_web.normalize_payload(_base(enabled="false"), {"10000"})
        assert item["enabled"] is False

    def test_trusted_defaults_disabled(self):
        item = cron_web.normalize_payload(_base(trusted=True, owner="10000"), {"10000"})
        assert item["enabled"] is False
        explicit = cron_web.normalize_payload(
            _base(trusted=True, owner="10000", enabled=True), {"10000"}
        )
        assert explicit["enabled"] is True

    def test_owner_must_be_ascii_digits(self):
        for bad in ("not-a-number", "abc123", "１２３"):
            with pytest.raises(cron_web.CronWebError):
                cron_web.normalize_payload(_base(owner=bad), {"10000"})

    def test_custom_once_preserves_absolute_time_and_timezone(self):
        from zoneinfo import ZoneInfo

        from agentcore import tz

        zone = ZoneInfo("America/New_York")
        day = (tz.now().astimezone(zone) + dt.timedelta(days=1)).date()
        once_at_ms = int(
            dt.datetime.combine(day, dt.time(9, 0), tzinfo=zone).timestamp() * 1000
        )
        item = cron_web.normalize_payload(
            _base(
                id="job-1",
                freq="custom",
                cron="0 9 * * *",
                delete_after_run=True,
                once_at_ms=once_at_ms,
                tz="America/New_York",
                owner="10000",
            ),
            {"10000"},
        )
        assert item["once_at_ms"] == once_at_ms
        assert item["next_run_ts"] == pytest.approx(once_at_ms / 1000)
        assert item["tz"] == "America/New_York"
        assert item["owner"] == "10000"

    def test_custom_once_edit_recomputes_when_instant_omitted(self):
        item = cron_web.normalize_payload(
            _base(
                id="job-1",
                freq="custom",
                cron="0 9 * * *",
                delete_after_run=True,
                tz="America/New_York",
            ),
            {"10000"},
        )
        assert item["once_at_ms"] == int(item["next_run_ts"] * 1000)
        assert item["once_at_ms"] > 0

    def test_custom_once_rejects_inconsistent_instant(self):
        with pytest.raises(cron_web.CronWebError, match="once_at_ms"):
            cron_web.normalize_payload(
                _base(
                    id="job-1",
                    freq="custom",
                    cron="0 9 * * *",
                    delete_after_run=True,
                    once_at_ms=int((NOW + dt.timedelta(hours=2)).timestamp() * 1000),
                    tz="Asia/Shanghai",
                ),
                {"10000"},
            )

    def test_invalid_iana_timezone_rejected(self):
        with pytest.raises(cron_web.CronWebError, match="IANA"):
            cron_web.normalize_payload(_base(tz="Not/A_Zone"), {"10000"})

    @pytest.mark.asyncio
    async def test_run_agent_turn_saves_task_ref_and_hints(self, monkeypatch, tmp_path):
        """L3：试跑保存 task 引用（GC 取消风险）；once/trusted 提示文案。"""
        import asyncio

        from agentcore.scheduler import cron_admin

        monkeypatch.setenv("SUPERUSERS", "10000")
        monkeypatch.setenv("AGENT_CRON_DIR", str(tmp_path))
        from agentcore import tz

        # 一次性任务必须晚于当前时间：用相对日期，避免硬编码日期过期后
        # 每个凌晨都红（2026-11-21 实测：`date="2026-11-20"` 已过）。
        tomorrow = (tz.now().date() + dt.timedelta(days=1)).isoformat()
        item = cron_web.normalize_payload(
            _base(freq="once", date=tomorrow, trusted=True, owner="10000"),
            {"10000"},
        )
        jid = cron_web.save_agent_turn(item)
        assert jid, "save 必须返回新 id"

        calls: list[str] = []

        class _Runner:
            async def run_job(self, hit, *, run_id=None):
                calls.append(hit.id)
                return "ok"

        cron_admin._RUNNER_REF[:] = [_Runner()]
        try:
            msg = cron_web.run_agent_turn(jid)
            assert "试跑已发起" in msg
            assert "一次性任务" in msg and "停用（不删除）" in msg
            assert "权限真实执行" in msg, "trusted 试跑以 owner 权限执行，必须提示"
            assert len(cron_admin._BG_TASKS) == 1, "task 引用必须保存"
            await asyncio.sleep(0.05)
            assert calls == [jid], "试跑必须真的触发 run_job"
            assert len(cron_admin._BG_TASKS) == 0, "完成后摘除引用"
        finally:
            cron_admin._RUNNER_REF[:] = [None]

    @pytest.mark.asyncio
    async def test_qq_run_once_trusted_hints_do_not_short_circuit(
        self, monkeypatch, tmp_path
    ):
        import asyncio

        from agentcore import tz
        from agentcore.scheduler import cron_admin

        monkeypatch.setenv("SUPERUSERS", "10000")
        monkeypatch.setenv("AGENT_CRON_DIR", str(tmp_path))
        tomorrow = (tz.now().date() + dt.timedelta(days=1)).isoformat()
        item = cron_web.normalize_payload(
            _base(freq="once", date=tomorrow, trusted=True, owner="10000"),
            {"10000"},
        )
        jid = cron_web.save_agent_turn(item)

        class _Runner:
            async def run_job(self, hit):
                return "ok"

        cron_admin._RUNNER_REF[:] = [_Runner()]
        try:
            msg = cron_admin.run_cron_action("run", jid)
            assert "一次性任务" in msg and "停用（不删除）" in msg
            assert "权限真实执行" in msg
        finally:
            cron_admin._RUNNER_REF[:] = [None]
            await asyncio.sleep(0.05)

    def test_reminder_only_supports_enabled_untrusted(self):
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(_base(kind="reminder", enabled=False), {"10000"})
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(
                _base(kind="reminder", trusted=True, owner="10000"), {"10000"}
            )
        item = cron_web.normalize_payload(_base(kind="reminder"), {"10000"})
        assert item["enabled"] is True
        assert item["trusted"] is False

    def test_reminder_message_limit(self):
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(
                _base(kind="reminder", message="x" * 201), {"10000"}
            )
        item = cron_web.normalize_payload(
            _base(kind="reminder", message="喝水"), {"10000"}
        )
        assert item["kind"] == "reminder"

    def test_target_validation(self):
        for bad in ("private:abc", "group:", "private:123", "x:12345", ""):
            with pytest.raises(cron_web.CronWebError):
                cron_web.normalize_payload(_base(target=bad), {"10000"})

    def test_name_required(self):
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(_base(name="  "), {"10000"})

    def test_multi_targets_are_normalized_and_deduplicated(self):
        item = cron_web.normalize_payload(
            _base(
                targets=[
                    "private:10000",
                    "group:20000",
                    "private:10000",
                ]
            ),
            {"10000"},
        )
        assert item["target"] == "private:10000"
        assert item["targets"] == ["private:10000", "group:20000"]

    @pytest.mark.parametrize(
        "targets",
        [
            [],
            ["private:abc"],
            [f"private:{10000 + i}" for i in range(9)],
        ],
    )
    def test_invalid_multi_targets_rejected(self, targets):
        with pytest.raises(cron_web.CronWebError):
            cron_web.normalize_payload(_base(targets=targets), {"10000"})

    def test_reminder_rejects_multi_targets(self):
        with pytest.raises(cron_web.CronWebError, match="单个推送目标"):
            cron_web.normalize_payload(
                _base(kind="reminder", targets=["private:10000", "group:20000"]),
                {"10000"},
            )


@pytest.fixture
def cron_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_CRON_DIR", str(tmp_path / "cron"))
    return tmp_path / "cron"


class TestPersistence:
    def test_save_load_and_next_run(self, cron_dir):
        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(_base(), {"10000"})
        jid = cron_web.save_agent_turn(item)

        jobs, errors = jobs_mod.load()
        assert not errors
        assert [j.id for j in jobs] == [jid]
        assert jobs[0].enabled is True
        assert jobs[0].cron == "30 14 * * *"
        assert jobs[0].owner == "10000"
        assert jobs[0].trusted is False

        # 关键：sidecar 里要有下次时间，否则 tick 的 next_run=0 会立即跑一次
        state = jobs_mod._load_state(jobs_mod.state_path())
        assert state[jid]["nextRunAtMs"] == int(item["next_run_ts"] * 1000)

    def test_once_persists_absolute_execution_time(self, cron_dir):
        from agentcore import tz
        from agentcore.scheduler import jobs as jobs_mod

        tomorrow = (tz.now().date() + dt.timedelta(days=1)).isoformat()
        item = cron_web.normalize_payload(
            _base(freq="once", date=tomorrow, time="00:00"), {"10000"}
        )
        cron_web.save_agent_turn(item)
        raw = json.loads((cron_dir / "jobs.json").read_text(encoding="utf-8"))["jobs"][
            0
        ]
        assert raw["onceAtMs"] == int(item["next_run_ts"] * 1000)
        loaded, _ = jobs_mod.load()
        assert loaded[0].once_at_ms == item["once_at_ms"]

    def test_once_timezone_owner_detail_roundtrip(self, cron_dir):
        from zoneinfo import ZoneInfo

        from agentcore import tz

        zone = ZoneInfo("America/New_York")
        day = (tz.now().astimezone(zone) + dt.timedelta(days=1)).date()
        once_at_ms = int(
            dt.datetime.combine(day, dt.time(9, 0), tzinfo=zone).timestamp() * 1000
        )
        item = cron_web.normalize_payload(
            _base(
                freq="custom",
                cron="0 9 * * *",
                delete_after_run=True,
                once_at_ms=once_at_ms,
                tz="America/New_York",
                owner="10000",
                enabled=False,
            ),
            {"10000"},
        )
        jid = cron_web.save_agent_turn(item)
        detail = cron_web.agent_turn_detail(jid)
        assert detail["once_at_ms"] == once_at_ms
        assert detail["tz"] == "America/New_York"
        assert detail["owner"] == "10000"

        edit = cron_web.normalize_payload({**detail, "freq": "custom"}, {"10000"})
        assert (
            cron_web.save_agent_turn(edit, expected_revision=detail["revision"]) == jid
        )
        after = cron_web.agent_turn_detail(jid)
        assert after["once_at_ms"] == once_at_ms
        assert after["tz"] == "America/New_York"
        assert after["owner"] == "10000"
        assert after["message"] == detail["message"]
        assert after["revision"] == detail["revision"]

    def test_edit_keeps_id_and_updates_fields(self, cron_dir):
        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(_base(), {"10000"})
        jid = cron_web.save_agent_turn(item)
        item2 = cron_web.normalize_payload(
            _base(id=jid, name="改名", freq="weekdays", time="09:00"), {"10000"}
        )
        assert cron_web.save_agent_turn(item2) == jid
        jobs, _ = jobs_mod.load()
        assert len(jobs) == 1
        assert jobs[0].name == "改名"
        assert jobs[0].cron == "0 9 * * 0-4"

    def test_toggle_and_delete(self, cron_dir):
        from agentcore.scheduler import jobs as jobs_mod

        jid = cron_web.save_agent_turn(cron_web.normalize_payload(_base(), {"10000"}))
        cron_web.toggle_agent_turn(jid, False)
        jobs, _ = jobs_mod.load()
        assert jobs[0].enabled is False
        cron_web.delete_agent_turn(jid)
        assert jobs_mod.load()[0] == []
        with pytest.raises(cron_web.CronWebError):
            cron_web.delete_agent_turn(jid)

    def test_toggle_enable_repairs_missing_next_run(self, cron_dir):
        """Web 启用同样走共享激活逻辑，不能因 sidecar=0 立即执行。"""
        import time

        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(_base(enabled=False), {"10000"})
        jid = cron_web.save_agent_turn(item)
        jobs_mod.set_next_run(jid, 0)
        cron_web.toggle_agent_turn(jid, True)

        jobs, _ = jobs_mod.load()
        assert jobs[0].enabled is True
        state = jobs_mod._load_state(jobs_mod.state_path())
        assert state[jid]["nextRunAtMs"] > int(time.time() * 1000)

    def test_edit_missing_id_rejected(self, cron_dir):
        item = cron_web.normalize_payload(_base(id="nope"), {"10000"})
        with pytest.raises(cron_web.CronWebError):
            cron_web.save_agent_turn(item)

    def test_multi_target_save_and_edit_roundtrip(self, cron_dir):
        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(
            _base(targets=["private:10000", "group:20000"]), {"10000"}
        )
        jid = cron_web.save_agent_turn(item)
        jobs, errors = jobs_mod.load()
        assert not errors
        assert jobs[0].targets == ["private:10000", "group:20000"]
        assert jobs[0].to == "private:10000"

        item2 = cron_web.normalize_payload(
            _base(
                id=jid,
                name="多目标改名",
                targets=["group:20000", "private:30000"],
            ),
            {"10000"},
        )
        assert cron_web.save_agent_turn(item2) == jid
        jobs, _ = jobs_mod.load()
        assert len(jobs) == 1
        assert jobs[0].targets == ["group:20000", "private:30000"]
        assert jobs[0].to == "group:20000"

    @pytest.mark.asyncio
    async def test_partial_job_manual_run_rejected(self, monkeypatch, cron_dir):
        from agentcore.scheduler import cron_admin
        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(
            _base(targets=["private:10000", "group:20000"]), {"10000"}
        )
        jid = cron_web.save_agent_turn(item)
        jobs_mod.update_state(
            jid,
            status="partial",
            next_run_ms=jobs_mod._now_ms() + 60_000,
            last_run={
                "runId": "r1",
                "status": "partial",
                "targets": {
                    "private:10000": {"status": "sent"},
                    "group:20000": {"status": "failed"},
                },
            },
        )

        class _Runner:
            async def run_job(self, hit, *, run_id=None):
                raise AssertionError("partial 任务不应被整轮重跑")

        monkeypatch.setattr(cron_admin, "_RUNNER_REF", [_Runner()])
        with pytest.raises(cron_web.CronWebError, match="部分目标投递成功"):
            cron_web.run_agent_turn(jid)

    @pytest.mark.asyncio
    async def test_run_guard_rejects_second_confirmation_until_finished(
        self, monkeypatch, cron_dir
    ):
        import asyncio

        from agentcore.scheduler import cron_admin

        jid = cron_web.save_agent_turn(cron_web.normalize_payload(_base(), {"10000"}))
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        class _Runner:
            async def run_job(self, hit, *, run_id=None):
                nonlocal calls
                calls += 1
                if calls == 1:
                    started.set()
                    await release.wait()
                return "ok"

        monkeypatch.setattr(cron_admin, "_RUNNER_REF", [_Runner()])
        try:
            first = cron_web.start_agent_turn_run(jid)
            await asyncio.wait_for(started.wait(), timeout=1)
            with pytest.raises(cron_web.CronWebError, match="job_running"):
                cron_web.start_agent_turn_run(jid)
            assert calls == 1

            release.set()
            for _ in range(20):
                if not cron_web._INFLIGHT:
                    break
                await asyncio.sleep(0)
            assert not cron_web._INFLIGHT
            second = cron_web.start_agent_turn_run(jid)
            assert second["run_id"] != first["run_id"]
            for _ in range(20):
                if not cron_web._INFLIGHT:
                    break
                await asyncio.sleep(0)
            assert calls == 2
        finally:
            release.set()
            monkeypatch.setattr(cron_admin, "_RUNNER_REF", [None])
            await asyncio.sleep(0)

    @pytest.mark.asyncio
    async def test_web_run_id_is_written_to_last_run(self, monkeypatch, cron_dir):
        import asyncio

        from agentcore.scheduler import cron_admin
        from agentcore.scheduler import jobs as jobs_mod
        from agentcore.scheduler.agent_turn import AgentTurnRunner
        from agentcore.scheduler.notify_budget import NotifyBudget

        jid = cron_web.save_agent_turn(cron_web.normalize_payload(_base(), {"10000"}))

        class _Engine:
            async def run(self, context, message):
                return "试跑正文"

        class _Sink:
            async def send_once(self, target, message, *, ref=""):
                return "sent"

        runner = AgentTurnRunner(_Engine(), _Sink(), jobs_path=jobs_mod.jobs_path())
        runner._budget = NotifyBudget(cron_dir / "budget.json", daily_limit=8)
        monkeypatch.setattr(cron_admin, "_RUNNER_REF", [runner])
        try:
            started = cron_web.start_agent_turn_run(jid)
            for _ in range(100):
                if not cron_web._INFLIGHT:
                    break
                await asyncio.sleep(0.01)
            assert not cron_web._INFLIGHT
            loaded, _ = jobs_mod.load()
            assert loaded[0].last_run["runId"] == started["run_id"]
            assert loaded[0].last_status == "ok"
        finally:
            monkeypatch.setattr(cron_admin, "_RUNNER_REF", [None])
            await asyncio.sleep(0)


class _FakeStore:
    def __init__(self):
        self.added: list[dict] = []
        self.cancelled: list[tuple] = []
        self._next_id = 0
        self.fail_add = False
        self.fail_cancel_id: str | None = None
        self.list_include_disabled: bool | None = None

    async def schedule_add(self, **kw):
        if self.fail_add:
            raise RuntimeError("store 不可用（模拟 add 失败）")
        self.added.append(kw)
        # M9：真实 store 的 schedule_add 必返回**新** id（与旧 id 不同）——
        # 旧假 store 恒返回 "r1"，会让「先建后删」守卫把 cancel 跳过。
        self._next_id += 1
        return f"r{self._next_id}"

    async def schedule_cancel(self, sid, user_id=None, **kw):
        self.cancelled.append((sid, user_id))
        self.last_expected = kw.get("expected")
        if sid == self.fail_cancel_id:
            raise RuntimeError("cancel failed")
        return True

    async def schedule_list(self, user_id=None, include_disabled=False):
        self.list_include_disabled = include_disabled
        rows = [
            {
                "id": "r1",
                "kind": "cron",
                "target": "private:10000",
                "message": "喝水",
                "action": "remind",
                "cron": "0 9 * * *",
                "next_run": 1,
            }
        ]
        if include_disabled:
            rows.append({**rows[0], "id": "r2", "enabled": False})
        return rows


class TestReminder:
    @pytest.mark.asyncio
    async def test_cancel_false_compensates(self, monkeypatch):
        # REVIEW-web-overhaul M4
        store = _FakeStore()
        old = await store.schedule_add()

        async def cancel(sid, user_id=None, expected=None):
            store.cancelled.append(sid)
            return sid != old

        monkeypatch.setattr(store, "schedule_cancel", cancel)
        item = cron_web.normalize_payload(_base(id=old, kind="reminder"), {"10000"})
        with pytest.raises(cron_web.CronWebError, match="stale_revision"):
            await cron_web.save_reminder(item, store)
        assert store.cancelled == [old, "r2"]

    @pytest.mark.asyncio
    async def test_save_and_edit(self, cron_dir):
        store = _FakeStore()
        item = cron_web.normalize_payload(
            _base(kind="reminder", message="喝水", freq="daily", time="09:00"),
            {"10000"},
        )
        assert await cron_web.save_reminder(item, store) == "r1"
        assert store.added[0]["kind"] == "cron"
        assert store.added[0]["action"] == "remind"
        assert store.added[0]["user_id"] == "10000"
        assert store.added[0]["params"] == {}

        item2 = cron_web.normalize_payload(
            _base(id="r1", kind="reminder", message="喝水2", freq="daily"),
            {"10000"},
        )
        await cron_web.save_reminder(item2, store)
        assert store.cancelled == [("r1", None)]

    @pytest.mark.asyncio
    async def test_save_preserves_reminder_params(self, cron_dir):
        store = _FakeStore()
        params = {"note": "keep", "nested": {"count": 2}}
        item = cron_web.normalize_payload(
            _base(kind="reminder", params=params), {"10000"}
        )
        await cron_web.save_reminder(item, store)
        assert store.added[0]["params"] == params

    @pytest.mark.asyncio
    async def test_redacted_params_rejected_before_add(self, cron_dir):
        store = _FakeStore()
        item = cron_web.normalize_payload(_base(kind="reminder"), {"10000"})
        item["params"] = {"nested": ["[redacted]"]}
        with pytest.raises(cron_web.CronWebError, match="脱敏占位符"):
            await cron_web.save_reminder(item, store)
        assert store.added == []

    def test_reminder_revision_includes_params(self):
        row = {
            "id": "r1",
            "kind": "cron",
            "target": "private:10000",
            "message": "喝水",
            "user_id": "10000",
            "cron": "0 9 * * *",
            "next_run": 1,
            "enabled": True,
            "action": "remind",
            "params": {"note": "a"},
        }
        changed = {**row, "params": {"note": "b"}}
        assert cron_web.reminder_revision(row) != cron_web.reminder_revision(changed)

    @pytest.mark.asyncio
    async def test_edit_add_failure_keeps_old_reminder(self, cron_dir):
        """M9：编辑提醒时「先建后删」——add 失败不得取消旧提醒。"""
        store = _FakeStore()
        item = cron_web.normalize_payload(
            _base(kind="reminder", message="喝水", freq="daily", time="09:00"),
            {"10000"},
        )
        assert await cron_web.save_reminder(item, store) == "r1"
        store.fail_add = True
        item2 = cron_web.normalize_payload(
            _base(id="r1", kind="reminder", message="喝水2", freq="daily"),
            {"10000"},
        )
        with pytest.raises(RuntimeError):
            await cron_web.save_reminder(item2, store)
        assert store.cancelled == [], "add 失败不得动旧提醒"
        assert len(store.added) == 1, "add 失败不得留下半条新提醒"

    @pytest.mark.asyncio
    async def test_edit_cancel_failure_compensates_new_reminder(self, cron_dir):
        """M4：旧行取消失败时补偿停用新行，不能留下双活跃。"""
        store = _FakeStore()
        item = cron_web.normalize_payload(
            _base(kind="reminder", message="喝水", freq="daily", time="09:00"),
            {"10000"},
        )
        old_id = await cron_web.save_reminder(item, store)
        store.fail_cancel_id = old_id
        item2 = cron_web.normalize_payload(
            _base(id=old_id, kind="reminder", message="喝水2", freq="daily"),
            {"10000"},
        )
        with pytest.raises(RuntimeError):
            await cron_web.save_reminder(item2, store)
        assert store.cancelled[-1][0] != old_id, "必须补偿取消新提醒"
        assert len(store.added) == 2

    @pytest.mark.asyncio
    async def test_list_all_filters_reminders(self, cron_dir):
        store = _FakeStore()
        data = await cron_web.list_all(store)
        assert data["jobs"] == []
        assert len(data["reminders"]) == 1
        assert store.list_include_disabled is False


class TestBackendAuditFixes:
    """M13-M22 / L08 / L10 的定向回归。"""

    def test_sidecar_write_failure_rolls_back_new_enabled_job(
        self, cron_dir, monkeypatch
    ):
        from agentcore.scheduler import jobs as jobs_mod

        real = jobs_mod._atomic_write

        def fail_state(path, text):
            if path.name == jobs_mod.STATE_FILENAME:
                raise OSError("disk full")
            return real(path, text)

        monkeypatch.setattr(jobs_mod, "_atomic_write", fail_state)
        item = cron_web.normalize_payload(_base(enabled=True), {"10000"})
        with pytest.raises(cron_web.CronWebError, match="下次执行时间写入失败"):
            cron_web.save_agent_turn(item)
        jobs, errors = jobs_mod.load()
        assert jobs == [] and errors == [], "sidecar 写失败不得把 enabled 任务落盘"

    def test_sidecar_write_failure_keeps_old_job_unchanged(self, cron_dir, monkeypatch):
        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(_base(enabled=True), {"10000"})
        jid = cron_web.save_agent_turn(item)
        before_jobs = (cron_dir / "jobs.json").read_text(encoding="utf-8")
        before_state = (cron_dir / "state.json").read_text(encoding="utf-8")

        real = jobs_mod._atomic_write

        def fail_state(path, text):
            if path.name == jobs_mod.STATE_FILENAME:
                raise OSError("disk full")
            return real(path, text)

        monkeypatch.setattr(jobs_mod, "_atomic_write", fail_state)
        edit = cron_web.normalize_payload(
            _base(id=jid, name="改名应失败", enabled=True), {"10000"}
        )
        with pytest.raises(cron_web.CronWebError, match="下次执行时间写入失败"):
            cron_web.save_agent_turn(edit)
        assert (cron_dir / "jobs.json").read_text(encoding="utf-8") == before_jobs
        assert (cron_dir / "state.json").read_text(encoding="utf-8") == before_state

    @pytest.mark.asyncio
    async def test_custom_once_reminder_saves_as_once_and_persists_tz(self, cron_dir):
        from agentcore import tz

        store = _FakeStore()
        zone = "America/New_York"
        day = (tz.now().astimezone(dt.UTC) + dt.timedelta(days=2)).date()
        item = cron_web.normalize_payload(
            _base(
                kind="reminder",
                freq="custom",
                cron="0 9 * * *",
                delete_after_run=True,
                tz=zone,
                date=day.isoformat(),
            ),
            {"10000"},
        )
        await cron_web.save_reminder(item, store)
        added = store.added[0]
        assert added["kind"] == "once"
        assert added["cron"] == ""
        assert added["tz"] == zone
        assert added["next_run"] == pytest.approx(item["next_run_ts"])

    def test_delete_job_with_bad_entries_is_rejected(self, cron_dir):
        from agentcore.scheduler import jobs as jobs_mod

        cron_dir.mkdir(parents=True, exist_ok=True)
        good = {
            "id": "good",
            "name": "好任务",
            "enabled": True,
            "schedule": {"kind": "cron", "expr": "0 9 * * *"},
            "payload": {
                "kind": "agent_turn",
                "message": "x",
                "channel": "onebot",
                "to": "private:10000",
            },
        }
        bad = dict(good, id="bad", schedule={"kind": "cron", "expr": "不是cron"})
        path = cron_dir / "jobs.json"
        path.write_text(
            json.dumps({"version": 1, "jobs": [good, bad]}, ensure_ascii=False),
            encoding="utf-8",
        )
        with pytest.raises(cron_web.CronWebError, match="无效条目"):
            cron_web.delete_agent_turn("good")
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert [j["id"] for j in raw["jobs"]] == ["good", "bad"], (
            "坏条目不得被全量写抹掉"
        )
        assert len(jobs_mod.load()[0]) == 1

    def test_delete_job_clears_sidecar_and_recreate_gets_new_revision(self, cron_dir):
        from agentcore.scheduler import jobs as jobs_mod

        item = cron_web.normalize_payload(_base(), {"10000"})
        jid = cron_web.save_agent_turn(item)
        jobs_mod.update_state(
            jid, status="ok", next_run_ms=12345, last_run={"status": "ok"}
        )
        cron_web.delete_agent_turn(jid)
        assert jid not in jobs_mod._load_state(jobs_mod.state_path())

        rebuilt = cron_web.save_agent_turn(
            cron_web.normalize_payload(_base(id="", name=jid), {"10000"})
        )
        assert rebuilt == jid
        jobs, _ = jobs_mod.load()
        assert jobs[0].last_status == "" and jobs[0].last_run == {}
        assert jobs[0].last_run_at_ms == 0

    def test_safe_params_redacts_camel_case_credentials(self):
        params = {
            "privateKey": "secret",
            "accessKey": "secret",
            "authKey": "secret",
            "sessionId": "secret",
            "clientSecret": "secret",
            "apiKey": "secret",
            "api_key": "secret",
            "X-API-Key": "secret",
            "note": "keep",
        }
        safe = cron_web._safe_params(params)
        for key in (
            "privateKey",
            "accessKey",
            "authKey",
            "sessionId",
            "clientSecret",
            "apiKey",
            "api_key",
            "X-API-Key",
        ):
            assert safe[key] == "[redacted]", key
        assert safe["note"] == "keep"

    def test_huge_once_at_ms_rejected_without_overflow(self):
        with pytest.raises(cron_web.CronWebError, match="once_at_ms"):
            cron_web.normalize_payload(
                _base(
                    freq="custom",
                    cron="0 9 * * *",
                    delete_after_run=True,
                    once_at_ms=10**20,
                ),
                {"10000"},
            )

    @pytest.mark.asyncio
    async def test_list_all_records_schedule_list_error(self):
        class _BrokenStore:
            async def schedule_list(self, *args, **kwargs):
                raise RuntimeError("db down")

        data = await cron_web.list_all(_BrokenStore())
        assert data["reminders"] == []
        assert any("读取提醒列表失败" in err for err in data["errors"])

    @pytest.mark.asyncio
    async def test_delete_reminder_passes_cas_snapshot_and_stale_returns_error(self):
        class _Store:
            def __init__(self):
                self.rows = [
                    {
                        "id": "r1",
                        "kind": "cron",
                        "target": "private:10000",
                        "message": "喝水",
                        "user_id": "10000",
                        "cron": "0 9 * * *",
                        "next_run": 1,
                        "enabled": True,
                        "action": "remind",
                        "params": {},
                        "tz": "",
                    }
                ]
                self.seen_expected = None
                self.value = True

            async def schedule_list(self, user_id=None, include_disabled=False):
                return list(self.rows)

            async def schedule_cancel(self, sid, user_id=None, **kwargs):
                self.seen_expected = kwargs.get("expected")
                return self.value

        store = _Store()
        rev = cron_web.reminder_revision(store.rows[0])
        store.value = False
        with pytest.raises(cron_web.CronWebError, match="stale_revision"):
            await cron_web.delete_reminder("r1", store, expected_revision=rev)
        assert store.seen_expected == store.rows[0]


class TestCrossEntryAdmission:
    @pytest.mark.asyncio
    async def test_web_and_qq_run_share_runner_claim(self, monkeypatch, cron_dir):
        import asyncio

        from agentcore.scheduler import cron_admin
        from agentcore.scheduler.agent_turn import AgentTurnRunner

        jid = cron_web.save_agent_turn(cron_web.normalize_payload(_base(), {"10000"}))
        started = asyncio.Event()
        release = asyncio.Event()

        class _Engine:
            async def run(self, context, message):
                started.set()
                await release.wait()
                return "正文"

        class _Sink:
            def __init__(self):
                self.sent = []

            async def send_once(self, target, message, *, ref=""):
                self.sent.append(target)
                return "sent"

        sink = _Sink()
        runner = AgentTurnRunner(_Engine(), sink, jobs_path=cron_dir / "jobs.json")
        monkeypatch.setattr(cron_admin, "_RUNNER_REF", [runner])
        try:
            cron_web.start_agent_turn_run(jid)
            await asyncio.wait_for(started.wait(), timeout=1)
            second = cron_admin.run_cron_action(
                "run", jid, jobs_path=cron_dir / "jobs.json"
            )
            assert "正在运行" in second or "不能重复" in second
            assert sink.sent == []
            release.set()
            for _ in range(100):
                if jid not in runner._running_jobs and not cron_web._INFLIGHT:
                    break
                await asyncio.sleep(0.01)
            assert len(sink.sent) == 1
        finally:
            release.set()
            monkeypatch.setattr(cron_admin, "_RUNNER_REF", [None])
            await asyncio.sleep(0)
