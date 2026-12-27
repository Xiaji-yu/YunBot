"""Web 访问密码：首次登录强制改密、摘要持久化与更新隔离。"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web, web_password
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _mount as _mount

PRE = f"{web.PREFIX}/api"
PASSWORD = "NewPassword-12345"


@pytest.fixture(autouse=True)
def _fresh_password_file():
    if os.path.lexists(web_password.PASSWORD_FILE):
        Path(web_password.PASSWORD_FILE).unlink()


def _raw(app, token="t0ken"):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def _login(client, totp=""):
    return client.post(f"{PRE}/login", json={"totp_code": totp})


def _change(client, current, new):
    return client.post(
        f"{PRE}/account/password",
        json={"current_password": current, "new_password": new},
    )


class TestInitialPasswordFlow:
    def test_first_login_must_change_before_data_access(self, monkeypatch):
        app = _mount(monkeypatch)
        raw = _raw(app)
        response = _login(raw)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["must_change_password"] is True
        old_session = data["session"]
        client = TestClient(app, headers={"Authorization": f"Bearer {old_session}"})

        denied = client.get(f"{PRE}/overview")
        assert denied.status_code == 403
        assert denied.json()["detail"] == "password_change_required"

        wrong = _change(client, "wrong-password", PASSWORD)
        assert wrong.status_code == 400
        assert wrong.json()["detail"] == "current_password_invalid"
        assert not web_password.configured()

        short = _change(client, "t0ken", "short")
        assert short.status_code == 422
        assert short.json()["detail"] == "password_too_short"
        whitespace = _change(client, "t0ken", "Valid Password 123")
        assert whitespace.status_code == 422
        assert whitespace.json()["detail"] == "password_invalid_chars"

        changed = _change(client, "t0ken", PASSWORD)
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert body["ok"] is True
        assert body["must_change_password"] is False
        new_session = body["session"]
        assert new_session != old_session

        # 改密使所有旧会话失效，新会话可正常读数据面。
        assert client.get(f"{PRE}/overview").status_code == 401
        fresh = TestClient(app, headers={"Authorization": f"Bearer {new_session}"})
        assert fresh.get(f"{PRE}/overview").status_code == 200

        # 旧初始 token 不再能登录；新密码登录不再要求改密。
        assert _login(_raw(app), "t0ken").status_code == 401
        second = _login(_raw(app, PASSWORD))
        assert second.status_code == 200
        assert second.json()["must_change_password"] is False

    def test_password_file_is_salted_hash_private_and_not_plaintext(self, monkeypatch):
        app = _mount(monkeypatch)
        session = _login(_raw(app)).json()["session"]
        client = TestClient(app, headers={"Authorization": f"Bearer {session}"})
        assert _change(client, "t0ken", PASSWORD).status_code == 200
        path = Path(web_password.PASSWORD_FILE)
        assert path.is_file()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        raw_text = path.read_text(encoding="utf-8")
        assert PASSWORD not in raw_text
        record = json.loads(raw_text)
        assert record["algorithm"] == "pbkdf2_sha256"
        assert record["salt"] and record["hash"]
        assert web_password.verify_stored_password(PASSWORD) is True
        assert web_password.verify_stored_password("wrong-password") is False

    def test_changing_stored_password_requires_current_and_invalidates_old(
        self, monkeypatch
    ):
        app = _mount(monkeypatch)
        first = _change(
            TestClient(
                app,
                headers={
                    "Authorization": f"Bearer {_login(_raw(app)).json()['session']}"
                },
            ),
            "t0ken",
            PASSWORD,
        )
        assert first.status_code == 200, first.text
        first_session = first.json()["session"]
        client = TestClient(app, headers={"Authorization": f"Bearer {first_session}"})

        assert (
            _change(client, "wrong-password", "SecondPassword-678").json()["detail"]
            == "current_password_invalid"
        )
        unchanged = _change(client, PASSWORD, PASSWORD)
        assert unchanged.status_code == 422
        assert unchanged.json()["detail"] == "password_unchanged"

        second = _change(client, PASSWORD, "SecondPassword-678")
        assert second.status_code == 200
        assert second.json()["session"] != first_session
        assert client.get(f"{PRE}/overview").status_code == 401
        assert _login(_raw(app, PASSWORD)).status_code == 401
        assert _login(_raw(app, "SecondPassword-678")).status_code == 200

    def test_logout_allowed_while_password_change_required(self, monkeypatch):
        app = _mount(monkeypatch)
        session = _login(_raw(app)).json()["session"]
        client = TestClient(app, headers={"Authorization": f"Bearer {session}"})
        assert client.post(f"{PRE}/logout").status_code == 200
        assert client.get(f"{PRE}/overview").status_code == 401

    def test_corrupt_or_symlink_password_file_fails_closed(self, monkeypatch, tmp_path):
        app = _mount(monkeypatch)
        path = Path(web_password.PASSWORD_FILE)
        path.write_text("not-json", encoding="utf-8")
        assert _login(_raw(app)).status_code == 401
        path.unlink()

        target = tmp_path / "somewhere.json"
        target.write_text("{}", encoding="utf-8")
        path.symlink_to(target)
        assert _login(_raw(app)).status_code == 401
        with pytest.raises(ValueError, match="password_store_invalid"):
            web_password.set_password(PASSWORD)
        assert target.read_text(encoding="utf-8") == "{}"


class TestUpdateIsolation:
    def test_default_password_path_is_ignored_runtime_state(self):
        assert (
            web_password.DEFAULT_PASSWORD_FILE.as_posix()
            == "data/state/web-password.json"
        )
        import importlib.util

        root = Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location(
            "self_update_for_password_test", root / "scripts" / "self_update.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        path = web_password.DEFAULT_PASSWORD_FILE.as_posix()
        assert module.blocking_dirty([path]) == []
        # 状态文件未跟踪，不在回滚备份/清理的已跟踪路径范围。
        assert not any(
            path.startswith(prefix) for prefix in ("plugins/", "web/", "scripts/")
        )
