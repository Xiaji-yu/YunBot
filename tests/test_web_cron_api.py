"""Web 面板定时任务（cron）API。公共脚手架见 ``tests/web_support.py``。"""

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _login as _login
from tests.web_support import _mount as _mount


class TestCronAPI:
    """「定时」页：预览 → 两段确认 → 落盘；重放/非法路由/trusted 缺身份全拒。"""

    @pytest.fixture(autouse=True)
    def _cron_env(self, monkeypatch, tmp_path):
        web._confirm_bases.clear()
        monkeypatch.setenv("AGENT_WEB_WRITE", "1")
        monkeypatch.setenv("SUPERUSERS", "10000")
        monkeypatch.setenv("AGENT_CRON_DIR", str(tmp_path / "cron"))

    def _client(self, monkeypatch):
        app = _mount(monkeypatch, cidrs="10.0.0.0/8")
        addr = ("10.1.2.3", 5000)
        raw = TestClient(app, headers={"Authorization": "Bearer t0ken"}, client=addr)
        session = _login(app, client=raw)
        return TestClient(
            app, headers={"Authorization": f"Bearer {session}"}, client=addr
        )

    @staticmethod
    def _payload(**kw):
        p = {
            "kind": "agent_turn",
            "name": "定时测试",
            "message": "跑一下",
            "target": "private:10000",
            "freq": "daily",
            "time": "14:30",
            "enabled": True,
        }
        p.update(kw)
        return p

    def _save(self, c, payload):
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=payload)
        assert pv.status_code == 200, pv.text
        d = pv.json()
        r = c.post(
            f"{web.PREFIX}/api/cron/save",
            json={
                "payload": payload,
                "confirm_token": d["confirm_token"],
                "confirm_nonce": d["confirm_nonce"],
            },
        )
        assert r.status_code == 200, r.text
        return d, r

    def test_preview_save_and_replay_rejected(self, monkeypatch):
        c = self._client(monkeypatch)
        assert c.get(f"{web.PREFIX}/api/cron").json()["jobs"] == []
        d, _ = self._save(c, self._payload())
        assert d["preview"]["cron"] == "30 14 * * *"
        jobs = c.get(f"{web.PREFIX}/api/cron").json()["jobs"]
        assert len(jobs) == 1 and jobs[0]["cron"] == "30 14 * * *"

        replay = c.post(
            f"{web.PREFIX}/api/cron/save",
            json={
                "payload": self._payload(),
                "confirm_token": d["confirm_token"],
                "confirm_nonce": d["confirm_nonce"],
            },
        )
        assert replay.status_code == 400

    def test_bad_target_rejected(self, monkeypatch):
        c = self._client(monkeypatch)
        r = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json=self._payload(target="private:abc"),
        )
        assert r.status_code == 422

    def test_save_challenge_binds_value(self, monkeypatch):
        """L4：fresh nonce 的 preview(A)+save(B) 必须因绑定不符被拒。"""
        c = self._client(monkeypatch)
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=self._payload())
        assert pv.status_code == 200, pv.text
        d = pv.json()
        swapped = self._payload(name="改过的名")
        r = c.post(
            f"{web.PREFIX}/api/cron/save",
            json={
                "payload": swapped,
                "confirm_token": d["confirm_token"],
                "confirm_nonce": d["confirm_nonce"],
            },
        )
        assert r.status_code == 400
        assert c.get(f"{web.PREFIX}/api/cron").json()["jobs"] == []

    def test_trusted_requires_superuser_owner(self, monkeypatch):
        c = self._client(monkeypatch)
        bad = c.post(f"{web.PREFIX}/api/cron/preview", json=self._payload(trusted=True))
        assert bad.status_code == 422
        payload = self._payload(trusted=True, owner="10000")
        payload.pop("enabled")  # 缺省按 trusted → 停用
        ok = c.post(f"{web.PREFIX}/api/cron/preview", json=payload)
        assert ok.status_code == 200
        assert ok.json()["preview"]["enabled"] is False

    def test_reminder_save_without_store_is_409(self, monkeypatch):
        """L2：提醒存储未装配时 save 与 delete 同口径 409（修前 AttributeError → 500）。"""
        c = self._client(monkeypatch)
        payload = self._payload(kind="reminder")
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=payload)
        assert pv.status_code == 200, pv.text
        d = pv.json()
        r = c.post(
            f"{web.PREFIX}/api/cron/save",
            json={
                "payload": payload,
                "confirm_nonce": d["confirm_nonce"],
                "confirm_token": d["confirm_token"],
            },
        )
        assert r.status_code == 409
        assert "提醒存储" in r.json()["detail"]

    def test_toggle_and_delete(self, monkeypatch):
        c = self._client(monkeypatch)
        _, saved = self._save(c, self._payload())
        jid = saved.json()["id"]
        # M4：toggle/delete 与 save 同走两段确认（challenge 绑定 action+id+值）
        pv = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={
                "action": "toggle",
                "kind": "agent_turn",
                "id": jid,
                "enabled": False,
            },
        )
        assert pv.status_code == 200
        r = c.post(
            f"{web.PREFIX}/api/cron/toggle",
            json={
                "kind": "agent_turn",
                "id": jid,
                "enabled": False,
                "confirm_nonce": pv.json()["confirm_nonce"],
                "confirm_token": pv.json()["confirm_token"],
            },
        )
        assert r.status_code == 200
        assert c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]["enabled"] is False
        pv_del = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={"action": "delete", "kind": "agent_turn", "id": jid},
        )
        assert pv_del.status_code == 200
        r = c.post(
            f"{web.PREFIX}/api/cron/delete",
            json={
                "kind": "agent_turn",
                "id": jid,
                "confirm_nonce": pv_del.json()["confirm_nonce"],
                "confirm_token": pv_del.json()["confirm_token"],
            },
        )
        assert r.status_code == 200
        assert c.get(f"{web.PREFIX}/api/cron").json()["jobs"] == []

    def test_toggle_delete_require_challenge(self, monkeypatch):
        """M4/L4：无 challenge 直达、以及 preview(A)+write(B) 换值攻击，都必须 400。"""
        c = self._client(monkeypatch)
        _, saved = self._save(c, self._payload())
        jid = saved.json()["id"]
        # 无 challenge 直达（修前可行——AGENTS「两段确认」声称的缺口）
        r = c.post(
            f"{web.PREFIX}/api/cron/toggle",
            json={"kind": "agent_turn", "id": jid, "enabled": False},
        )
        assert r.status_code == 400
        r_del = c.post(
            f"{web.PREFIX}/api/cron/delete",
            json={"kind": "agent_turn", "id": jid},
        )
        assert r_del.status_code == 400
        assert c.get(f"{web.PREFIX}/api/cron").json()["jobs"] != []
        # 换值攻击：preview 的是 enabled=True，写入带 enabled=False
        pv = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={"action": "toggle", "kind": "agent_turn", "id": jid, "enabled": True},
        )
        r_swap = c.post(
            f"{web.PREFIX}/api/cron/toggle",
            json={
                "kind": "agent_turn",
                "id": jid,
                "enabled": False,
                "confirm_nonce": pv.json()["confirm_nonce"],
                "confirm_token": pv.json()["confirm_token"],
            },
        )
        assert r_swap.status_code == 400
        assert c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]["enabled"] is True

    def test_run_requires_challenge_and_calls_runner(self, monkeypatch):
        from plugins.qq_agent_adapter import cron_web

        c = self._client(monkeypatch)
        _, saved = self._save(c, self._payload())
        jid = saved.json()["id"]
        calls: list[str] = []

        def fake_run(job_id, *, expected_revision=None):
            calls.append(job_id)
            return {"message": "试跑已发起", "run_id": "run-test"}

        monkeypatch.setattr(cron_web, "start_agent_turn_run", fake_run)
        blocked = c.post(f"{web.PREFIX}/api/cron/run", json={"id": jid})
        assert blocked.status_code == 400
        assert calls == []

        pv = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={"action": "run", "kind": "agent_turn", "id": jid},
        )
        assert pv.status_code == 200, pv.text
        ok = c.post(
            f"{web.PREFIX}/api/cron/run",
            json={
                "id": jid,
                "confirm_nonce": pv.json()["confirm_nonce"],
                "confirm_token": pv.json()["confirm_token"],
            },
        )
        assert ok.status_code == 200, ok.text
        assert calls == [jid]
        assert ok.json()["run_id"] == "run-test"

    def test_list_roundtrip_fields_are_safe(self, monkeypatch):
        from agentcore import tz

        c = self._client(monkeypatch)
        tomorrow = (tz.now().date() + dt.timedelta(days=1)).isoformat()
        payload = self._payload(
            freq="once",
            date=tomorrow,
            trusted=True,
            owner="10000",
            enabled=False,
            message="SECRET-CRON-BODY",
        )
        _, saved = self._save(c, payload)
        job = c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]
        assert job["id"] == saved.json()["id"]
        assert job["owner"] == "10000"
        assert job["once_at_ms"] > 0
        assert job["tz"] == str(tz.zoneinfo())
        assert job["revision"]
        assert job["message_len"] == len("SECRET-CRON-BODY")
        assert "message" not in job and "message_head" not in job
        assert "SECRET-CRON-BODY" not in json.dumps(job, ensure_ascii=False)

    def test_stale_save_confirmation_after_same_id_recreated(self, monkeypatch):
        from plugins.qq_agent_adapter import cron_web

        c = self._client(monkeypatch)
        _, saved = self._save(c, self._payload())
        jid = saved.json()["id"]
        edited = self._payload(id=jid, name="旧确认要写入的名字")
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=edited)
        assert pv.status_code == 200, pv.text

        cron_web.delete_agent_turn(jid)
        rebuilt = self._payload(id="", name=jid, message="新正文")
        cron_web.save_agent_turn(cron_web.normalize_payload(rebuilt, {"10000"}))
        stale = c.post(
            f"{web.PREFIX}/api/cron/save",
            json={
                "payload": edited,
                "confirm_token": pv.json()["confirm_token"],
                "confirm_nonce": pv.json()["confirm_nonce"],
            },
        )
        assert stale.status_code == 409
        assert stale.json()["detail"] == "stale_revision"
        assert pv.json()["confirm_nonce"] not in web._used_confirms
        job = c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]
        assert job["name"] == jid

    @pytest.mark.parametrize("action", ["toggle", "delete", "run"])
    def test_stale_action_confirmation_rejected_before_side_effect(
        self, monkeypatch, action
    ):
        from plugins.qq_agent_adapter import cron_web

        c = self._client(monkeypatch)
        _, saved = self._save(c, self._payload())
        jid = saved.json()["id"]
        body = {"action": action, "kind": "agent_turn", "id": jid}
        if action == "toggle":
            body["enabled"] = False
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=body)
        assert pv.status_code == 200, pv.text

        changed = self._payload(id=jid, name="外部已修改")
        cron_web.save_agent_turn(cron_web.normalize_payload(changed, {"10000"}))
        calls = []
        monkeypatch.setattr(
            cron_web,
            "start_agent_turn_run",
            lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        second = {
            "kind": "agent_turn",
            "id": jid,
            "confirm_token": pv.json()["confirm_token"],
            "confirm_nonce": pv.json()["confirm_nonce"],
        }
        if action == "toggle":
            second["enabled"] = False
        r = c.post(f"{web.PREFIX}/api/cron/{action}", json=second)
        assert r.status_code == 409
        assert r.json()["detail"] == "stale_revision"
        assert pv.json()["confirm_nonce"] not in web._used_confirms
        assert calls == []
        job = c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]
        assert job["name"] == "外部已修改"
        assert job["enabled"] is True

    def test_detail_requires_session(self, monkeypatch):
        app = _mount(monkeypatch, cidrs="10.0.0.0/8")
        path = f"{web.PREFIX}/api/cron/detail/agent_turn/missing"
        addr = ("10.1.2.3", 5000)
        assert TestClient(app, client=addr).get(path).status_code == 401
        assert (
            TestClient(
                app,
                headers={"Authorization": "Bearer t0ken"},
                client=addr,
            )
            .get(path)
            .status_code
            == 401
        )

    def test_agent_turn_detail_returns_safe_edit_payload(self, monkeypatch, tmp_path):
        from agentcore import tz

        c = self._client(monkeypatch)
        tomorrow = (tz.now().date() + dt.timedelta(days=1)).isoformat()
        payload = self._payload(
            freq="once",
            date=tomorrow,
            trusted=True,
            owner="10000",
            enabled=False,
            message="完整任务正文",
        )
        _, saved = self._save(c, payload)
        jid = saved.json()["id"]

        # jobs.json 的未知扩展字段可能带凭据；详情只能走 CronJob 白名单装配。
        jobs_path = tmp_path / "cron" / "jobs.json"
        raw = json.loads(jobs_path.read_text(encoding="utf-8"))
        raw["jobs"][0]["api_key"] = "DETAIL-SECRET"
        jobs_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        listed = c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]
        r = c.get(f"{web.PREFIX}/api/cron/detail/agent_turn/{jid}")
        assert r.status_code == 200, r.text
        detail = r.json()
        assert detail["id"] == jid
        assert detail["kind"] == "agent_turn"
        assert detail["message"] == "完整任务正文"
        assert detail["target"] == "private:10000"
        assert detail["targets"] == ["private:10000"]
        assert detail["owner"] == "10000"
        assert detail["once_at_ms"] == listed["once_at_ms"]
        assert detail["tz"] == str(tz.zoneinfo())
        assert detail["revision"] == listed["revision"]
        assert "raw" not in detail and "api_key" not in detail
        assert "DETAIL-SECRET" not in json.dumps(detail, ensure_ascii=False)

    def test_once_timezone_owner_revision_roundtrip_on_edit(self, monkeypatch):
        from zoneinfo import ZoneInfo

        from agentcore import tz

        c = self._client(monkeypatch)
        zone = ZoneInfo("America/New_York")
        day = (tz.now().astimezone(zone) + dt.timedelta(days=1)).date()
        once_at_ms = int(
            dt.datetime.combine(day, dt.time(9, 0), tzinfo=zone).timestamp() * 1000
        )
        payload = self._payload(
            freq="custom",
            cron="0 9 * * *",
            delete_after_run=True,
            once_at_ms=once_at_ms,
            tz="America/New_York",
            owner="10000",
            enabled=False,
            message="自定义一次性正文",
        )
        _, saved = self._save(c, payload)
        jid = saved.json()["id"]
        detail = c.get(f"{web.PREFIX}/api/cron/detail/agent_turn/{jid}").json()
        assert detail["once_at_ms"] == once_at_ms
        assert detail["tz"] == "America/New_York"
        assert detail["owner"] == "10000"

        edit = {**detail, "freq": "custom"}
        stale_preview = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={**edit, "revision": "stale"},
        )
        assert stale_preview.status_code == 409
        assert stale_preview.json()["detail"] == "stale_revision"
        _, edited = self._save(c, edit)
        assert edited.json()["id"] == jid
        after = c.get(f"{web.PREFIX}/api/cron/detail/agent_turn/{jid}").json()
        assert after["once_at_ms"] == once_at_ms
        assert after["tz"] == "America/New_York"
        assert after["owner"] == "10000"
        assert after["message"] == "自定义一次性正文"
        assert after["revision"] == detail["revision"]

        # H3：改 cron 时前端省略旧 once_at_ms，后端按新表达式重算
        rescheduled = {
            **detail,
            "cron": "0 10 * * *",
            "freq": "custom",
        }
        rescheduled.pop("once_at_ms", None)
        _, edited = self._save(c, rescheduled)
        after2 = c.get(f"{web.PREFIX}/api/cron/detail/agent_turn/{jid}").json()
        assert after2["once_at_ms"] != once_at_ms
        assert after2["once_at_ms"] > 0

        # 旧客户端带着旧 once_at_ms 改 cron：必须 422，不能沿用旧时间
        mismatch = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={
                **after2,
                "freq": "custom",
                "cron": "0 10 * * *",
                "once_at_ms": once_at_ms,
            },
        )
        assert mismatch.status_code == 422, mismatch.text
        assert "once_at_ms" in mismatch.json()["detail"]

    def test_detail_missing_items_and_bad_kind(self, monkeypatch):
        from types import SimpleNamespace

        import nonebot

        from agentcore.memory.store import InMemoryMemoryStore

        c = self._client(monkeypatch)
        missing_job = c.get(f"{web.PREFIX}/api/cron/detail/agent_turn/not-found")
        assert missing_job.status_code == 404
        assert missing_job.json()["detail"] == "job_not_found"

        monkeypatch.setattr(
            nonebot, "_driver", SimpleNamespace(_agent_memory=InMemoryMemoryStore())
        )
        missing_reminder = c.get(f"{web.PREFIX}/api/cron/detail/reminder/not-found")
        assert missing_reminder.status_code == 404
        assert missing_reminder.json()["detail"] == "reminder_not_found"

        bad_kind = c.get(f"{web.PREFIX}/api/cron/detail/other/not-found")
        assert bad_kind.status_code == 422

    @pytest.mark.asyncio
    async def test_reminder_detail_returns_message_and_redacted_params(
        self, monkeypatch
    ):
        from types import SimpleNamespace

        import nonebot

        from agentcore import tz
        from agentcore.memory.store import InMemoryMemoryStore

        c = self._client(monkeypatch)
        store = InMemoryMemoryStore()
        monkeypatch.setattr(nonebot, "_driver", SimpleNamespace(_agent_memory=store))
        captured_params = {}
        original_add = store.schedule_add

        async def capture_add(**kwargs):
            captured_params.update(kwargs.get("params") or {})
            return await original_add(**kwargs)

        monkeypatch.setattr(store, "schedule_add", capture_add)
        reminder_id = await _schedule_add(store)

        r = c.get(f"{web.PREFIX}/api/cron/detail/reminder/{reminder_id}")
        assert r.status_code == 200, r.text
        detail = r.json()
        assert detail["id"] == reminder_id
        assert detail["kind"] == "reminder"
        assert detail["schedule_kind"] == "once"
        assert detail["message"] == "完整提醒正文"
        assert detail["target"] == "private:10000"
        assert detail["owner"] == "10000"
        assert detail["once_at_ms"] > 0
        assert detail["tz"] == str(tz.zoneinfo())
        assert detail["revision"]
        assert detail["params"]["note"] == "keep"
        assert detail["params"]["count"] == 2
        assert detail["params"]["api_key"] == "[redacted]"
        assert detail["params"]["nested"]["token"] == "[redacted]"
        assert captured_params["api_key"] not in json.dumps(detail, ensure_ascii=False)
        assert captured_params["nested"]["token"] not in json.dumps(
            detail, ensure_ascii=False
        )

        listed = c.get(f"{web.PREFIX}/api/cron").json()["reminders"][0]
        assert "message" not in listed and "params" not in listed

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", ["explicit", "omit", "clear"])
    async def test_reminder_params_roundtrip_and_redacted_rejected(
        self, monkeypatch, mode
    ):
        from types import SimpleNamespace

        import nonebot

        from agentcore import tz
        from agentcore.memory.store import InMemoryMemoryStore

        c = self._client(monkeypatch)
        store = InMemoryMemoryStore()
        monkeypatch.setattr(nonebot, "_driver", SimpleNamespace(_agent_memory=store))
        params = {"note": "keep", "nested": {"count": 2}}
        reminder_id = await store.schedule_add(
            kind="cron",
            target="private:10000",
            message="周期提醒",
            user_id="10000",
            cron="0 9 * * *",
            next_run=tz.now().timestamp() + 86400,
            action="remind",
            params=params,
        )
        detail = c.get(f"{web.PREFIX}/api/cron/detail/reminder/{reminder_id}").json()
        payload = {
            "id": detail["id"],
            "kind": "reminder",
            "name": detail["name"],
            "message": detail["message"],
            "target": detail["target"],
            "targets": detail["targets"],
            "owner": detail["owner"],
            "freq": "custom",
            "cron": detail["cron"],
            "enabled": True,
            "delete_after_run": False,
            "params": detail["params"],
            "revision": detail["revision"],
        }
        # REVIEW-web-overhaul H1：缺省保留，显式空对象清空。
        if mode == "omit":
            del payload["params"]
        elif mode == "clear":
            payload["params"] = {}
        _, saved = self._save(c, payload)
        after = c.get(
            f"{web.PREFIX}/api/cron/detail/reminder/{saved.json()['id']}"
        ).json()
        assert after["params"] == ({} if mode == "clear" else params)

        secret_id = await store.schedule_add(
            kind="cron",
            target="private:10000",
            message="含凭据提醒",
            user_id="10000",
            cron="0 10 * * *",
            next_run=tz.now().timestamp() + 86400,
            action="remind",
            params={"api_key": "dummy-api-key"},
        )
        secret_detail = c.get(
            f"{web.PREFIX}/api/cron/detail/reminder/{secret_id}"
        ).json()
        assert secret_detail["params"]["api_key"] == "[redacted]"
        safe_payload = {
            **payload,
            "id": secret_id,
            "message": secret_detail["message"],
            "cron": secret_detail["cron"],
            "revision": secret_detail["revision"],
            "params": {"note": "safe"},
        }
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=safe_payload)
        assert pv.status_code == 200, pv.text
        before = len(store.schedules)
        rejected = c.post(
            f"{web.PREFIX}/api/cron/save",
            json={
                "payload": {**safe_payload, "params": secret_detail["params"]},
                "confirm_token": pv.json()["confirm_token"],
                "confirm_nonce": pv.json()["confirm_nonce"],
            },
        )
        assert rejected.status_code == 422
        assert "脱敏占位符" in rejected.json()["detail"]
        assert len(store.schedules) == before

    @pytest.mark.parametrize("action", ["toggle", "delete", "run"])
    def test_preview_action_rejects_stale_supplied_revision(self, monkeypatch, action):
        c = self._client(monkeypatch)
        _, saved = self._save(c, self._payload())
        jid = saved.json()["id"]
        body = {
            "action": action,
            "kind": "agent_turn",
            "id": jid,
            "revision": "stale-rev",
        }
        if action == "toggle":
            body["enabled"] = False
        r = c.post(f"{web.PREFIX}/api/cron/preview", json=body)
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "stale_revision"

    def test_list_and_preview_return_effective_timezone(self, monkeypatch):
        from agentcore import tz

        c = self._client(monkeypatch)
        listed = c.get(f"{web.PREFIX}/api/cron").json()
        assert listed["default_tz"] == str(tz.zoneinfo())

        payload = self._payload(freq="custom", cron="0 9 * * *", tz="America/New_York")
        pv = c.post(f"{web.PREFIX}/api/cron/preview", json=payload)
        assert pv.status_code == 200, pv.text
        assert pv.json()["preview"]["tz"] == "America/New_York"
        _, saved = self._save(c, payload)
        jid = saved.json()["id"]
        rev = c.get(f"{web.PREFIX}/api/cron").json()["jobs"][0]["revision"]
        action_pv = c.post(
            f"{web.PREFIX}/api/cron/preview",
            json={
                "action": "toggle",
                "kind": "agent_turn",
                "id": jid,
                "enabled": False,
                "revision": rev,
            },
        )
        assert action_pv.status_code == 200, action_pv.text
        assert action_pv.json()["preview"]["tz"] == "America/New_York"

    def test_cron_write_audit_includes_source_ip_and_nonce(self, monkeypatch):
        from agentcore.diagnostics import clear as diag_clear
        from agentcore.diagnostics import recent

        c = self._client(monkeypatch)
        diag_clear()
        try:
            _, saved = self._save(c, self._payload())
        finally:
            events = recent()
        saved_events = [e for e in events if e.get("kind") == "cron_web_saved"]
        assert saved_events, events
        ev = saved_events[-1]
        assert ev.get("source_ip") == "10.1.2.3"
        assert ev.get("confirm_nonce")
        assert ev.get("id") == saved.json()["id"]


async def _schedule_add(store) -> str:
    return await store.schedule_add(
        kind="once",
        target="private:10000",
        message="完整提醒正文",
        user_id="10000",
        next_run=2_000_000_000,
        action="remind",
        params={
            "note": "keep",
            "count": 2,
            "api_key": "REMINDER-SECRET",
            "nested": {"token": "REMINDER-SECRET"},
        },
    )
