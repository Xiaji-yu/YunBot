"""Web 面板定时任务（cron）API。公共脚手架见 ``tests/web_support.py``。"""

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

        def fake_run(job_id):
            calls.append(job_id)
            return "试跑已发起"

        monkeypatch.setattr(cron_web, "run_agent_turn", fake_run)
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
