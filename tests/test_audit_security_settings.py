"""Audit M03/M04/M05/M06/M08/M09/L01/L02/L03/L05 + M54 settings/totp 回归。"""

import hashlib
import hmac
import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentcore import totp
from plugins.qq_agent_adapter import config_write as cw
from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env  # noqa: F401 - autouse fixture
from tests.web_support import _login

WRITE = f"{web.PREFIX}/api/settings/write"
PREVIEW = f"{web.PREFIX}/api/settings/preview"


def _make_client(
    monkeypatch,
    tmp_path,
    *,
    env_text="AGENT_VISION=false\n",
    cidrs="10.0.0.0/8",
    trusted=None,
    addr=("10.1.2.3", 5000),
    xff=None,
):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    envf = tmp_path / ".env"
    envf.write_text(env_text, encoding="utf-8")
    monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
    monkeypatch.setenv("AGENT_WEB_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
    if cidrs is None:
        monkeypatch.delenv("AGENT_WEB_ALLOW_CIDRS", raising=False)
    else:
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", cidrs)
    if trusted is None:
        monkeypatch.delenv("AGENT_WEB_TRUSTED_PROXIES", raising=False)
    else:
        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", trusted)
    monkeypatch.setenv("AGENT_WEB_WRITE", "1")
    app = FastAPI()
    assert web.mount_web(app) is True
    headers = {"Authorization": "Bearer t0ken"}
    if xff:
        headers["X-Forwarded-For"] = xff
    raw = TestClient(app, headers=headers, client=addr)
    session = _login(app, token="t0ken", client=raw)
    auth = {"Authorization": f"Bearer {session}"}
    if xff:
        auth["X-Forwarded-For"] = xff
    return TestClient(app, headers=auth, client=addr), envf, app


class TestM04SecretRev:
    def test_secret_rev_is_keyed_hmac_not_plain_sha256(self, monkeypatch, tmp_path):
        envf = tmp_path / ".env"
        envf.write_text("LLM_API_KEY=shortsecret\n", encoding="utf-8")
        monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
        monkeypatch.setenv("AGENT_WEB_TOKEN", "0123456789abcdef")
        rev = web._settings_rev("LLM_API_KEY")
        plain = hashlib.sha256(b"env:LLM_API_KEY=shortsecret").hexdigest()[:16]
        assert rev != plain
        expected = hmac.new(
            b"0123456789abcdef",
            b"env:LLM_API_KEY=shortsecret",
            hashlib.sha256,
        ).hexdigest()[:16]
        assert rev == expected
        # 值变化 rev 必变；同值稳定
        assert web._settings_rev("LLM_API_KEY") == rev
        envf.write_text("LLM_API_KEY=othersecret\n", encoding="utf-8")
        assert web._settings_rev("LLM_API_KEY") != rev
        # token 变化 rev 也随之变化（仅只读会话拿不到 HMAC key）
        monkeypatch.setenv("AGENT_WEB_TOKEN", "fedcba9876543210")
        envf.write_text("LLM_API_KEY=shortsecret\n", encoding="utf-8")
        assert web._settings_rev("LLM_API_KEY") != rev

    def test_non_secret_rev_keeps_plain_digest(self, monkeypatch, tmp_path):
        envf = tmp_path / ".env"
        envf.write_text("AGENT_VISION=false\n", encoding="utf-8")
        monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
        expected = hashlib.sha256(b"env:AGENT_VISION=false").hexdigest()[:16]
        assert web._settings_rev("AGENT_VISION") == expected


class TestM05M06M54ConfigGuards:
    @pytest.mark.parametrize(
        "filename",
        [
            "llm-providers.json",
            "search-providers.json",
            "mcp-servers.json",
            "2fa.json",
            "config.json",
        ],
    )
    def test_2fa_secret_file_requires_dedicated_filename(self, tmp_path, filename):
        with pytest.raises(
            cw.ValueValidationError, match="guard_2fa_secret_dedicated_file_required"
        ):
            cw.validate_value("AGENT_2FA_SECRET_FILE", str(tmp_path / filename))

    def test_route_rejects_2fa_secret_pointing_at_provider_json(
        self, monkeypatch, tmp_path
    ):
        c, _envf, _app = _make_client(monkeypatch, tmp_path)
        target = tmp_path / "llm-providers.json"
        target.write_text(json.dumps({"providers": []}), encoding="utf-8")
        r = c.post(WRITE, json={"key": "AGENT_2FA_SECRET_FILE", "value": str(target)})
        assert r.status_code == 422
        assert r.json()["detail"] == "guard_2fa_secret_dedicated_file_required"
        assert target.read_text(encoding="utf-8") == json.dumps({"providers": []})

    @pytest.mark.parametrize(
        "raw",
        [
            "x" * 15,
            "x" * 16 + "é",
            "abcd efgh ijkl mnop",
            "abcdefghijklmnop\tq",
            "abcdefghijklmnop\x00q",
        ],
    )
    def test_web_token_rejects_short_non_ascii_whitespace_control(self, raw):
        with pytest.raises(cw.ValueValidationError):
            cw.validate_value("AGENT_WEB_TOKEN", raw)

    def test_web_token_accepts_ascii_16_plus_and_route_rejects_bad(
        self, monkeypatch, tmp_path
    ):
        _, normalized, _ = cw.validate_value("AGENT_WEB_TOKEN", "A" * 16)
        assert normalized == "A" * 16
        c, _envf, _app = _make_client(monkeypatch, tmp_path)
        bad = c.post(WRITE, json={"key": "AGENT_WEB_TOKEN", "value": "令牌" * 10})
        assert bad.status_code == 422
        assert bad.json()["detail"] == "guard_token_invalid_chars"
        ok = c.post(WRITE, json={"key": "AGENT_WEB_TOKEN", "value": "A" * 16})
        assert ok.status_code == 200 and ok.json()["need_confirm"] is True

    @pytest.mark.parametrize(
        "original",
        [
            "{bad json",
            '{"providers": []}',
            '{"secret": "abc@@@"}',
            "[]",
        ],
    )
    def test_totp_existing_invalid_file_fails_closed_without_overwrite(
        self, monkeypatch, tmp_path, original
    ):
        p = tmp_path / "2fa-secret.json"
        p.write_text(original, encoding="utf-8")
        monkeypatch.setenv("AGENT_2FA_SECRET_FILE", str(p))
        first = totp.load_or_create_secret()
        assert len(first) == 32
        assert p.read_text(encoding="utf-8") == original
        assert totp.load_or_create_secret() == first
        assert not list(tmp_path.glob("*.tmp"))

    def test_m54_windows_missing_fchmod_and_nofollow(self, monkeypatch, tmp_path):
        monkeypatch.delattr(os, "fchmod", raising=False)
        monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
        src = tmp_path / "src.txt"
        src.write_text("hello", encoding="utf-8")
        dst = tmp_path / "dst.txt"
        cw._copy2_0600(src, dst)
        assert dst.read_text(encoding="utf-8") == "hello"
        cw.atomic_write(src, "updated")
        assert src.read_text(encoding="utf-8") == "updated"
        secret_path = tmp_path / "2fa-secret.json"
        monkeypatch.setenv("AGENT_2FA_SECRET_FILE", str(secret_path))
        secret = totp.load_or_create_secret()
        assert secret_path.exists() and len(secret) == 32


class TestM03PreviewAndClear:
    def test_masked_empty_secret_has_unset_semantics(self):
        assert cw.masked("", secret=True) == ""
        assert cw.masked(None, secret=True) == ""
        assert cw.masked("value", secret=True) == "***"

    def test_preview_supports_clear_and_reports_secret_is_set(
        self, monkeypatch, tmp_path
    ):
        c, envf, _app = _make_client(
            monkeypatch,
            tmp_path,
            env_text="AGENT_VISION=false\nLLM_API_KEY=sk-old-secret\n",
        )
        r = c.post(PREVIEW, json={"key": "LLM_API_KEY", "value": "", "clear": True})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["clear"] is True
        assert j["new_value"] == ""
        assert j["current_file"] is True and j["current_runtime"] is True
        assert "sk-old-secret" not in r.text

        # 未设置 secret：布尔 false 语义清晰（前端按 false 显示未设置）
        r2 = c.post(PREVIEW, json={"key": "EMBEDDING_API_KEY", "value": "secret-x"})
        assert r2.status_code == 200, r2.text
        assert r2.json()["current_file"] is False
        assert r2.json()["new_value"] == "***"
        assert "secret-x" not in r2.text

        # 自锁键仍不允许清除
        r3 = c.post(
            PREVIEW, json={"key": "AGENT_WEB_TOKEN", "value": "", "clear": True}
        )
        assert r3.status_code == 422
        assert r3.json()["detail"] == "guard_clear_not_allowed"
        assert "LLM_API_KEY=sk-old-secret" in envf.read_text(encoding="utf-8")

    def test_secret_clear_confirmation_marks_clear_and_redacts(
        self, monkeypatch, tmp_path
    ):
        c, envf, _app = _make_client(
            monkeypatch,
            tmp_path,
            env_text="AGENT_VISION=false\nLLM_API_KEY=sk-old-secret\n",
        )
        r1 = c.post(WRITE, json={"key": "LLM_API_KEY", "value": "", "clear": True})
        assert r1.status_code == 200, r1.text
        j = r1.json()
        assert j["clear"] is True and j["secret"] is True
        assert j["old"] == "***" and j["new"] == ""
        assert "sk-old-secret" not in r1.text
        r2 = c.post(
            WRITE,
            json={
                "key": "LLM_API_KEY",
                "value": "",
                "clear": True,
                "confirm_token": j["confirm_token"],
                "confirm_nonce": j["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["new"] == ""
        assert "LLM_API_KEY=sk-old-secret" not in envf.read_text(encoding="utf-8")


class TestL01L02L05:
    @pytest.mark.parametrize("raw", ["[]", "null", '"x"', "123"])
    def test_non_object_bodies_return_422_not_500(self, monkeypatch, tmp_path, raw):
        c, _envf, _app = _make_client(monkeypatch, tmp_path)
        for url in (PREVIEW, WRITE):
            r = c.post(url, content=raw, headers={"Content-Type": "application/json"})
            assert r.status_code == 422, (url, raw, r.status_code, r.text)
            assert r.json()["detail"] == "not_an_object"

    @pytest.mark.parametrize("bad", ["nan", "NaN", "inf", "-inf", "Infinity"])
    def test_float_nan_inf_rejected(self, monkeypatch, tmp_path, bad):
        with pytest.raises(cw.ValueValidationError, match="float_not_finite"):
            cw.validate_value("AGENT_SELF_MESSAGE_TTL", bad)
        c, _envf, _app = _make_client(monkeypatch, tmp_path)
        r = c.post(PREVIEW, json={"key": "AGENT_SELF_MESSAGE_TTL", "value": bad})
        assert r.status_code == 422
        assert r.json()["detail"] == "float_not_finite"
        _, value, file_text = cw.validate_value("AGENT_SELF_MESSAGE_TTL", "1.5")
        assert value == 1.5 and file_text == "1.5"

    def test_stale_revision_rejects_unknown_base_rev(self, monkeypatch, tmp_path):
        envf = tmp_path / ".env"
        monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
        envf.write_text("AGENT_VISION=false\n", encoding="utf-8")
        assert web._stale_revision("AGENT_VISION", "") is False
        rev = web._settings_rev("AGENT_VISION")
        assert web._stale_revision("AGENT_VISION", rev) is False
        # 文件缺失 → rev == unknown，连 base_rev="unknown" 也必须拒
        envf.unlink()
        assert web._settings_rev("AGENT_VISION") == "unknown"
        assert web._stale_revision("AGENT_VISION", "unknown") is True
        assert web._stale_revision("AGENT_VISION", "deadbeefdeadbeef") is True


class TestL03ModelEndpointRedaction:
    def _fake_llm(self, monkeypatch):
        import agentcore.skills.registry  # noqa: F401
        from plugins.qq_agent_adapter import model_switch

        class FakeLLM:
            def set_active(self, entry):
                self.active = entry

            @staticmethod
            def resolve_entry(entry):
                return entry

        fake = FakeLLM()
        monkeypatch.setattr(
            sys.modules["agentcore.skills.registry"],
            "get_shared_llm_client",
            lambda: fake,
        )

        async def fake_probe(_entry):
            return ""

        monkeypatch.setattr(model_switch, "probe_failure_detail", fake_probe)
        return fake

    def test_settings_preview_and_write_never_echo_model_endpoint(
        self, monkeypatch, tmp_path
    ):
        self._fake_llm(monkeypatch)
        env_text = (
            "AGENT_VISION=false\nLLM_MODEL=old-model@https://old.internal.example/v1\n"
        )
        c, envf, _app = _make_client(monkeypatch, tmp_path, env_text=env_text)
        monkeypatch.setenv("LLM_MODEL", "old-model@https://old.internal.example/v1")

        settings = c.get(f"{web.PREFIX}/api/settings")
        assert settings.status_code == 200
        assert "old.internal.example" not in settings.text
        items = {
            i["key"]: i
            for g in settings.json()["settings"]["groups"]
            for i in g["items"]
        }
        assert items["LLM_MODEL"]["value"] == "old-model@***"

        preview = c.post(
            PREVIEW,
            json={
                "key": "LLM_MODEL",
                "value": "new-model@https://new.internal.example/v1",
            },
        )
        assert preview.status_code == 200, preview.text
        assert "old.internal.example" not in preview.text
        assert "new.internal.example" not in preview.text
        assert preview.json()["current_file"] == "old-model@***"
        assert preview.json()["new_value"] == "new-model@***"

        r1 = c.post(
            WRITE,
            json={
                "key": "LLM_MODEL",
                "value": "new-model@https://new.internal.example/v1",
            },
        )
        assert r1.status_code == 200, r1.text
        assert "old.internal.example" not in r1.text
        assert "new.internal.example" not in r1.text
        assert r1.json()["old"] == "old-model@***"
        assert r1.json()["new"] == "new-model@***"

        full = c.post(
            WRITE,
            json={
                "key": "LLM_MODEL",
                "value": "new-model@https://new.internal.example/v1",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert full.status_code == 200, full.text
        assert "old.internal.example" not in full.text
        assert "new.internal.example" not in full.text
        assert full.json()["old"] == "old-model@***"
        assert full.json()["new"] == "new-model@***"
        assert "new-model@https://new.internal.example/v1" in envf.read_text(
            encoding="utf-8"
        )

        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        events = [
            e
            for e in _recent(10)
            if e["kind"] == "config_write" and e.get("key") == "LLM_MODEL"
        ]
        assert events, "config_write 审计应写入"
        assert "old.internal.example" not in json.dumps(events)
        assert "new.internal.example" not in json.dumps(events)
        assert (
            events[0]["old"] == "old-model@***" and events[0]["new"] == "new-model@***"
        )
        _clear()

    def test_overview_recent_events_redacts_model_endpoints(
        self, monkeypatch, tmp_path
    ):
        c, _envf, _app = _make_client(monkeypatch, tmp_path)
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import record as _record

        _clear()
        _record(
            "config_write",
            key="LLM_MODEL",
            old="old@https://old.internal.example/v1",
            new="new@https://new.internal.example/v1",
        )
        _record(
            "model_switch",
            old="old@https://old.internal.example/v1",
            new="new@https://new.internal.example/v1",
            by="10001",
        )
        r = c.get(f"{web.PREFIX}/api/overview")
        assert r.status_code == 200
        events = r.json()["recent_events"]
        blob = json.dumps(events, ensure_ascii=False)
        assert "internal.example" not in blob
        cfg = next(e for e in events if e["kind"] == "config_write")
        assert cfg["new"] == "new@***"
        sw = next(e for e in events if e["kind"] == "model_switch")
        assert sw["old"] == "old@***" and sw["new"] == "new@***"
        _clear()


class TestM08M09ClientIp:
    def test_write_audit_uses_real_client_ip_behind_trusted_proxy(
        self, monkeypatch, tmp_path
    ):
        c, _envf, _app = _make_client(
            monkeypatch,
            tmp_path,
            cidrs="203.0.113.0/24",
            trusted="10.0.0.0/8",
            xff="203.0.113.9",
        )
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        _clear()
        r1 = c.post(WRITE, json={"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 200, r1.text
        r2 = c.post(
            WRITE,
            json={
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        ev = [e for e in _recent(10) if e["kind"] == "config_write"][0]
        assert ev["source_ip"] == "203.0.113.9"
        assert ev["confirm_nonce"] == r1.json()["confirm_nonce"]
        _clear()

    def test_auth_uses_real_client_ip_when_whitelist_has_client_cidr(
        self, monkeypatch, tmp_path
    ):
        c, _envf, app = _make_client(
            monkeypatch,
            tmp_path,
            cidrs="203.0.113.0/24",
            trusted="10.0.0.0/8",
            xff="203.0.113.9",
        )
        assert c.get(f"{web.PREFIX}/api/overview").status_code == 200
        # 同一会话换一个不在白名单的真实客户端 IP → 403（只看 XFF，不看反代 peer）
        denied = TestClient(
            app,
            headers={
                "Authorization": c.headers.get("authorization", ""),
                "X-Forwarded-For": "198.51.100.7",
            },
            client=("10.1.2.3", 5000),
        )
        assert denied.get(f"{web.PREFIX}/api/overview").status_code == 403

    def test_auth_rejects_real_client_even_if_proxy_peer_in_whitelist(
        self, monkeypatch, tmp_path
    ):
        c, _envf, app = _make_client(
            monkeypatch,
            tmp_path,
            cidrs="203.0.113.0/24",
            trusted="10.0.0.0/8",
            xff="203.0.113.9",
        )
        # 使用合法会话，但把可信代理后的真实客户端改成白名单外地址
        denied = TestClient(
            app,
            headers={
                "Authorization": c.headers.get("authorization", ""),
                "X-Forwarded-For": "198.51.100.7",
            },
            client=("10.1.2.3", 5000),
        )
        assert denied.get(f"{web.PREFIX}/api/overview").status_code == 403

    def test_context_guard_cidr_uses_real_client_ip(self, monkeypatch, tmp_path):
        c, _envf, _app = _make_client(
            monkeypatch,
            tmp_path,
            cidrs="203.0.113.0/24",
            trusted="10.0.0.0/8",
            xff="203.0.113.9",
        )
        # 新白名单只含代理 peer（10/8）不含真实客户端 203.0.113.9 → 必须拒
        r = c.post(WRITE, json={"key": "AGENT_WEB_ALLOW_CIDRS", "value": "10.0.0.0/8"})
        assert r.status_code == 400
        assert r.json()["detail"] == "guard_current_ip_required"
        # 含真实客户端 IP → 放行第一段
        ok = c.post(
            WRITE,
            json={"key": "AGENT_WEB_ALLOW_CIDRS", "value": "203.0.113.0/24,10.0.0.0/8"},
        )
        assert ok.status_code == 200 and ok.json()["need_confirm"] is True
