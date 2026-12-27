"""Web 面板 nudge 接口。公共脚手架见 ``tests/web_support.py``。"""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.test_web_settings_write import TestSettingsWrite as _TestSettingsWrite
from tests.web_support import _clean_env as _clean_env


class TestNudgeWeb:
    """主动联系 Web 面：只读状态 + 配置写入（2FA/审计/改前备份）+ 试发。"""

    GET = f"{web.PREFIX}/api/nudge"
    SAVE = f"{web.PREFIX}/api/nudge/save"
    RUN = f"{web.PREFIX}/api/nudge/run"

    def _mount(self, monkeypatch, tmp_path):
        web._confirm_bases.clear()
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data").mkdir(exist_ok=True)
        monkeypatch.setenv("AGENT_NUDGE_CONFIG", str(tmp_path / "data" / "nudge.json"))
        monkeypatch.setenv("AGENT_NUDGE_HOTSPOT_FILE", str(tmp_path / "hot.json"))
        # 造一个"已启用"的配置，让服务能注册（mount 时读到的就是它）
        from agentcore.scheduler.nudge import NudgeConfig, save_nudge_config

        save_nudge_config(
            tmp_path / "data" / "nudge.json",
            NudgeConfig(enabled=True, targets=["private:10001"]),
        )
        return _TestSettingsWrite()._mount_write(monkeypatch, tmp_path)

    def _cfg(self, **over):
        base = {
            "enabled": True,
            "targets": ["private:10001"],
            "quiet_start": "23:30",
            "quiet_end": "10:00",
            "max_chars": 60,
            "hot_topics": False,
            "memory_events": False,
        }
        base.update(over)
        return base

    def test_get_requires_auth(self, monkeypatch, tmp_path):
        monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
        app = FastAPI()
        assert web.mount_web(app) is True
        # 错误登录凭证 → 换不到会话；伪造会话直连同样 401
        assert (
            TestClient(app, headers={"Authorization": "Bearer wrong"})
            .post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
            .status_code
            == 401
        )
        c = TestClient(app, headers={"Authorization": "Bearer wrong"})
        assert c.get(self.GET).status_code == 401

    def test_get_returns_config_and_status(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.get(self.GET)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["available"] is False, "测试环境没有 driver 注入的服务"
        assert d["config"]["targets"] == ["private:10001"]
        assert d["config"]["quiet_end"] == "10:00"
        assert d["revision"]
        # 不得泄漏任何凭据类字段
        assert "api_key" not in json.dumps(d, ensure_ascii=False)

    def test_save_requires_two_phase_confirm(self, monkeypatch, tmp_path):
        """两段确认（challenge 绑定配置文本）仍在；2FA 已前移到登录
        （2026-10-31）——会话内写不再逐个收码。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        r1 = c.post(self.SAVE, json={"config": self._cfg(max_chars=80)})
        assert r1.status_code == 200
        data = r1.json()
        assert data["need_confirm"] is True
        assert data["preview"]["max_chars"] == 80
        assert data["preview"]["target"] == "private:10001"
        assert data["preview"]["revision"] == data["revision"]

        # 无 challenge → 拒（不许一段直写）
        r_nophase = c.post(self.SAVE, json={"config": self._cfg(max_chars=80)})
        assert r_nophase.status_code == 200
        assert r_nophase.json()["need_confirm"] is True

        # 第二段带 challenge → 落盘 + 备份（不需要 totp_code）
        r3 = c.post(
            self.SAVE,
            json={
                "config": self._cfg(max_chars=80),
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        assert r3.status_code == 200, r3.text
        assert r3.json()["ok"] is True
        saved = json.loads(
            (tmp_path / "data" / "nudge.json").read_text(encoding="utf-8")
        )
        assert saved["max_chars"] == 80
        assert (tmp_path / "bk").exists()
        assert list((tmp_path / "bk").glob("nudge-*.json")), "改前必须备份"

        # 篡改值 → challenge 失效（HMAC 绑定配置文本）
        r4 = c.post(
            self.SAVE,
            json={
                "config": self._cfg(max_chars=10),
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        assert r4.status_code == 400
        assert r4.json()["detail"] == "confirm_invalid_or_expired"

    def test_save_rejects_empty_targets(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.post(self.SAVE, json={"config": self._cfg(targets=[])})
        assert r.status_code == 422
        assert "targets_empty" in r.json()["detail"]

    def test_save_clamps_bad_values(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        r1 = c.post(
            self.SAVE,
            json={"config": self._cfg(quiet_start="99:99", max_chars=99999)},
        )
        assert r1.status_code == 200
        r2 = c.post(
            self.SAVE,
            json={
                "config": self._cfg(quiet_start="99:99", max_chars=99999),
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        saved = json.loads(
            (tmp_path / "data" / "nudge.json").read_text(encoding="utf-8")
        )
        assert saved["quiet_start"] == "23:30", "非法时刻回退默认"
        assert saved["max_chars"] == 500, "越界值被钳制"

    def test_save_keeps_keys_that_ui_does_not_render(self, monkeypatch, tmp_path):
        """前端只提交 NUDGE_FIELDS；缺的键必须沿用当前配置，不能掉回默认。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        path = tmp_path / "data" / "nudge.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["max_failures"] = 9
        data["retry_delay_seconds"] = 42
        path.write_text(json.dumps(data), encoding="utf-8")

        r1 = c.post(self.SAVE, json={"config": self._cfg(max_chars=80)})
        assert r1.status_code == 200
        r2 = c.post(
            self.SAVE,
            json={
                "config": self._cfg(max_chars=80),
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["max_chars"] == 80
        assert saved["max_failures"] == 9, "没上 UI 的键不能被静默重置"
        assert saved["retry_delay_seconds"] == 42

    def test_save_rejects_config_path_outside_data(self, monkeypatch, tmp_path):
        """M23：即使 env 被改坏，Web 也不能借 nudge 保存覆盖 .env/jobs.json。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        target = tmp_path / ".env"
        target.write_text("LLM_API_KEY=keep-me\n", encoding="utf-8")
        monkeypatch.setenv("AGENT_NUDGE_CONFIG", str(target))
        r = c.post(self.SAVE, json={"config": self._cfg()})
        assert r.status_code == 422
        assert r.json()["detail"] == "nudge_config_outside_data"
        assert target.read_text(encoding="utf-8") == "LLM_API_KEY=keep-me\n"

    def test_save_rejects_symlink_escape(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        outside = tmp_path / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        link = tmp_path / "data" / "link.json"
        link.symlink_to(outside)
        monkeypatch.setenv("AGENT_NUDGE_CONFIG", str(link))
        r = c.post(self.SAVE, json={"config": self._cfg()})
        assert r.status_code == 422
        assert outside.read_text(encoding="utf-8") == "{}"

    def test_run_requires_confirm_and_audits(self, monkeypatch, tmp_path):
        """试发仍走两段确认（challenge 防重放/防篡改）+ 审计；2FA 已前移到
        登录——这条链路的 2FA 语义由「run 路由只认会话」承担。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        r1 = c.post(self.RUN, json={"kind": "normal"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = c.post(
            self.RUN,
            json={
                "kind": "normal",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        # 测试环境没有 driver 注入的服务 → 409（确认链路本身已通过）
        assert r2.status_code == 409 and r2.json()["detail"] == "nudge_not_initialized"

        # challenge 单次消费：重放同一 nonce 拒
        r3 = c.post(
            self.RUN,
            json={
                "kind": "normal",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r3.status_code == 400 and r3.json()["detail"] == "confirm_reused"

        # 未登录（仅持原始 token）连确认链路都进不来
        r4 = TestClient(
            c.app, headers={"Authorization": "Bearer t0ken"}, client=("10.1.2.3", 5000)
        ).post(self.RUN, json={"kind": "normal"})
        assert r4.status_code == 401

    def test_save_rejects_confirmation_after_config_changed(
        self, monkeypatch, tmp_path
    ):
        from agentcore.scheduler.nudge import NudgeConfig, save_nudge_config

        c, _ = self._mount(monkeypatch, tmp_path)
        pv = c.post(self.SAVE, json={"config": self._cfg(max_chars=80)})
        assert pv.status_code == 200, pv.text
        path = tmp_path / "data" / "nudge.json"
        save_nudge_config(
            path,
            NudgeConfig(
                enabled=True,
                targets=["private:20002"],
                max_chars=120,
                quiet_start="23:30",
                quiet_end="10:00",
            ),
        )
        stale = c.post(
            self.SAVE,
            json={
                "config": self._cfg(max_chars=80),
                "confirm_token": pv.json()["confirm_token"],
                "confirm_nonce": pv.json()["confirm_nonce"],
            },
        )
        assert stale.status_code == 409
        assert stale.json()["detail"] == "stale_revision"
        assert pv.json()["confirm_nonce"] not in web._used_confirms
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["targets"] == ["private:20002"]
        assert saved["max_chars"] == 120

    def test_run_binds_target_and_revision(self, monkeypatch, tmp_path):
        from agentcore.scheduler.nudge import NudgeConfig, save_nudge_config

        class _Service:
            def __init__(self):
                self.calls = []

            async def run_now(self, kind, *, target=None, revision=None):
                self.calls.append((kind, target, revision))
                return "已发送"

        svc = _Service()
        monkeypatch.setattr(web, "_nudge_service", lambda: svc)
        c, _ = self._mount(monkeypatch, tmp_path)
        pv = c.post(self.RUN, json={"kind": "normal"})
        assert pv.status_code == 200, pv.text
        assert pv.json()["preview"]["target"] == "private:10001"
        assert pv.json()["preview"]["revision"] == pv.json()["revision"]

        path = tmp_path / "data" / "nudge.json"
        save_nudge_config(
            path,
            NudgeConfig(
                enabled=True,
                targets=["private:20002"],
                quiet_start="23:30",
                quiet_end="10:00",
            ),
        )
        stale = c.post(
            self.RUN,
            json={
                "kind": "normal",
                "confirm_token": pv.json()["confirm_token"],
                "confirm_nonce": pv.json()["confirm_nonce"],
            },
        )
        assert stale.status_code == 409
        assert stale.json()["detail"] == "stale_revision"
        assert pv.json()["confirm_nonce"] not in web._used_confirms
        assert svc.calls == []

        fresh = c.post(self.RUN, json={"kind": "normal"})
        assert fresh.status_code == 200, fresh.text
        wrong_target = c.post(
            self.RUN,
            json={
                "kind": "normal",
                "target": "private:99999",
                "confirm_token": fresh.json()["confirm_token"],
                "confirm_nonce": fresh.json()["confirm_nonce"],
            },
        )
        assert wrong_target.status_code == 409
        assert wrong_target.json()["detail"] == "target_changed"
        assert svc.calls == []

        fresh2 = c.post(self.RUN, json={"kind": "normal"})
        ok = c.post(
            self.RUN,
            json={
                "kind": "normal",
                "target": fresh2.json()["preview"]["target"],
                "revision": fresh2.json()["preview"]["revision"],
                "confirm_token": fresh2.json()["confirm_token"],
                "confirm_nonce": fresh2.json()["confirm_nonce"],
            },
        )
        assert ok.status_code == 200, ok.text
        assert svc.calls == [
            ("normal", "private:20002", fresh2.json()["preview"]["revision"])
        ]


class TestNudgeWebFixes(TestNudgeWeb):
    def test_env_overrides_not_written_back_to_file(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        path = tmp_path / "data" / "nudge.json"
        monkeypatch.setenv("AGENT_NUDGE_ENABLED", "0")
        monkeypatch.setenv("AGENT_NUDGE_TICK", "120")

        d = c.get(self.GET).json()
        assert d["config"]["enabled"] is False
        assert d["config"]["tick_seconds"] == 120
        assert d["file_config"]["enabled"] is True
        assert d["file_config"]["tick_seconds"] == 600
        assert set(d["env_overrides"]) >= {"enabled", "tick_seconds"}

        # 旧客户端可能回传完整 effective 配置：env 覆盖字段未真正改动时保留文件原值
        full = {**d["config"], "max_chars": 80}
        r1 = c.post(self.SAVE, json={"config": full})
        assert r1.status_code == 200, r1.text
        r2 = c.post(
            self.SAVE,
            json={
                "config": full,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["max_chars"] == 80
        assert saved["enabled"] is True, "env 覆盖值不得写回文件"
        assert saved["tick_seconds"] == 600, "env 覆盖值不得写回文件"

        # 只提交实际修改字段（前端新行为）同样以文件层为基线
        rev = c.get(self.GET).json()["revision"]
        r3 = c.post(self.SAVE, json={"config": {"max_chars": 90}, "revision": rev})
        assert r3.status_code == 200, r3.text
        r4 = c.post(
            self.SAVE,
            json={
                "config": {"max_chars": 90},
                "revision": rev,
                "confirm_token": r3.json()["confirm_token"],
                "confirm_nonce": r3.json()["confirm_nonce"],
            },
        )
        assert r4.status_code == 200, r4.text
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["max_chars"] == 90
        assert saved["enabled"] is True and saved["tick_seconds"] == 600

    def test_backup_filename_unique_same_second(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        import plugins.qq_agent_adapter.web_routes_nudge as routes

        monkeypatch.setattr(routes.time, "strftime", lambda fmt: "20261227-120000")
        monkeypatch.setattr(routes.time, "time_ns", lambda: 123456789)

        def save(max_chars: int):
            rev = c.get(self.GET).json()["revision"]
            cfg = self._cfg(max_chars=max_chars)
            r1 = c.post(self.SAVE, json={"config": cfg, "revision": rev})
            assert r1.status_code == 200, r1.text
            r2 = c.post(
                self.SAVE,
                json={
                    "config": cfg,
                    "revision": rev,
                    "confirm_token": r1.json()["confirm_token"],
                    "confirm_nonce": r1.json()["confirm_nonce"],
                },
            )
            assert r2.status_code == 200, r2.text
            return r2.json()["backup"]

        b1 = save(70)
        b2 = save(90)
        assert b1 != b2
        backups = list((tmp_path / "bk").glob("nudge-*.json"))
        assert len(backups) >= 2

    def test_get_rejects_config_path_outside_data(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        outside = tmp_path / "outside.json"
        outside.write_text('{"enabled": true}', encoding="utf-8")
        monkeypatch.setenv("AGENT_NUDGE_CONFIG", str(outside))
        r = c.get(self.GET)
        assert r.status_code == 422
        assert r.json()["detail"] == "nudge_config_outside_data"
