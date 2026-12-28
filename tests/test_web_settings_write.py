"""Web 面板设置写路径。只读视图与 schema 见 ``tests/test_web_settings.py``。公共脚手架见 ``tests/web_support.py``。"""

import re
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _client_ip as _client_ip
from tests.web_support import _mount as _mount
from tests.web_support import _totp as _totp


class TestSettingsWrite:
    """受控写入（D2-1）：门禁 / 白名单 / 两段确认 / 运行态同步 / 审计 / 回滚。"""

    WRITE = f"{web.PREFIX}/api/settings/write"
    PREVIEW = f"{web.PREFIX}/api/settings/preview"

    def _mount_write(self, monkeypatch, tmp_path, write="1", cidrs="10.0.0.0/8"):
        import os

        # 写入端点会把被写键同步进进程 os.environ（config_write.py），monkeypatch 管不到；
        # 换成隔离副本，teardown 自动还原，避免污染同一 worker 里后续用例。
        monkeypatch.setattr(os, "environ", dict(os.environ))
        envf = tmp_path / ".env"
        envf.write_text("AGENT_VISION=false\n", encoding="utf-8")
        monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
        monkeypatch.setenv("AGENT_WEB_BACKUP_DIR", str(tmp_path / "bk"))
        monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
        if cidrs is None:
            monkeypatch.delenv("AGENT_WEB_ALLOW_CIDRS", raising=False)
        else:
            monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", cidrs)
        if write is None:
            monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        else:
            monkeypatch.setenv("AGENT_WEB_WRITE", write)
        app = FastAPI()
        assert web.mount_web(app) is True
        # 源地址落在 CIDR 白名单内（TestClient 默认 "testclient" 解析不了 IP），
        # 并走真实登录门（token+2FA）换会话——写用例不再逐个带 totp_code
        c = _client_ip(app)
        return c, envf

    def _post(self, c, body):
        return c.post(self.WRITE, json=body)

    def test_read_only_config_write_returns_actionable_error(
        self, monkeypatch, tmp_path
    ):
        import errno

        from plugins.qq_agent_adapter import config_write as cw

        c, _envf = self._mount_write(monkeypatch, tmp_path)
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True

        def read_only(*_a, **_k):
            raise OSError(errno.EROFS, "Read-only file system")

        monkeypatch.setattr(cw, "write_env_key", read_only)
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 500
        assert "ReadWritePaths" in r2.json()["detail"]
        assert ".env/config.yaml" in r2.json()["detail"]

    def test_gate_requires_both_write_and_cidrs(self, monkeypatch, tmp_path):
        # 无 AGENT_WEB_WRITE → 写路由不挂载
        c, _ = self._mount_write(monkeypatch, tmp_path, write=None)
        # 写路由是独立路径，未注册即 404
        assert (
            c.post(
                self.WRITE, json={"key": "AGENT_VISION", "value": "true"}
            ).status_code
            == 404
        )
        assert (
            c.post(
                self.PREVIEW, json={"key": "AGENT_VISION", "value": "true"}
            ).status_code
            == 404
        )
        # 有 AGENT_WEB_WRITE 但无 CIDR → 同样不挂载
        c, _ = self._mount_write(monkeypatch, tmp_path, cidrs=None)
        assert (
            c.post(
                self.WRITE, json={"key": "AGENT_VISION", "value": "true"}
            ).status_code
            == 404
        )

    def test_disable_write_at_runtime_blocks_existing_and_new_sessions(
        self, monkeypatch, tmp_path
    ):
        """H1：运行中关闭 AGENT_WEB_WRITE 后，已挂载的写路由必须实时拒绝。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        r1 = self._post(c, {"key": "AGENT_WEB_WRITE", "value": "false"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True, r1.text
        r2 = self._post(
            c,
            {
                "key": "AGENT_WEB_WRITE",
                "value": "false",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True, r2.text
        assert "AGENT_WEB_WRITE=false" in envf.read_text(encoding="utf-8")
        # 旧会话：任何写路由实时 403
        denied = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert denied.status_code == 403 and denied.json()["detail"] == "write_disabled"
        # 新登录跳过 TOTP（写面已关），但仍拿不到写权限
        raw = TestClient(
            c.app,
            headers={"Authorization": "Bearer t0ken"},
            client=("10.1.2.3", 5000),
        )
        login = raw.post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
        assert login.status_code == 200, login.text
        fresh = TestClient(
            c.app,
            headers={"Authorization": f"Bearer {login.json()['session']}"},
            client=("10.1.2.3", 5000),
        )
        denied2 = fresh.post(self.WRITE, json={"key": "AGENT_VISION", "value": "true"})
        assert (
            denied2.status_code == 403 and denied2.json()["detail"] == "write_disabled"
        )
        # 只读面仍可用
        assert fresh.get(f"{web.PREFIX}/api/overview").status_code == 200

    def test_happy_path_two_phase(self, monkeypatch, tmp_path):
        class FakeBudget:
            daily_tokens = 0
            enforce = False

        import agentcore.budget as budget_mod

        fake = FakeBudget()
        monkeypatch.setattr(budget_mod, "get_budget", lambda: fake)
        c, envf = self._mount_write(monkeypatch, tmp_path)

        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        assert r1.json()["old"] == "false" and r1.json()["new"] == "true"
        assert (
            envf.read_text(encoding="utf-8") == "AGENT_VISION=false\n"
        )  # 第一段不落盘

        token = r1.json()["confirm_token"]
        nonce = r1.json()["confirm_nonce"]
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": token,
                "confirm_nonce": nonce,
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert r2.json()["effective"] == "live"
        assert envf.read_text(encoding="utf-8") == "AGENT_VISION=true\n"
        import os

        assert os.environ["AGENT_VISION"] == "true"
        # 备份文件存在
        bks = list((tmp_path / "bk").glob("*.bak"))
        assert len(bks) == 1
        # 审计事件
        from agentcore.diagnostics import recent as _recent

        assert any(
            e["kind"] == "config_write" and e["key"] == "AGENT_VISION"
            for e in _recent(5)
        )

    def test_search_embedding_credentials_now_writable(self):
        """凭据键（SEARCH_API_KEY / EMBEDDING_BASE_URL / EMBEDDING_API_KEY）从
        「走 SSH 不可写」放开为 web 可写（只写不回显），与 LLM provider 同源：
        在 WRITABLE 且仍 secret（值永不回显）。"""
        from plugins.qq_agent_adapter.config_write import WRITABLE
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        for key in ("SEARCH_API_KEY", "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY"):
            assert key in WRITABLE, key
            spec = next(s for s in ENV_SPECS if s.key == key)
            assert spec.secret is True, key  # 仍不回显
            assert spec.writable is True, key

    def test_preview_never_echoes_secret_values(self, monkeypatch, tmp_path):
        """REVIEW-1b16fa7..9c2d3c1 H2 回归：preview 曾是零 2FA 的凭据外带通道
        ——secret 键只回 is_set 布尔，存量值（含非 sk- 前缀的 URL/key）永不进响应。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_text(
            "SEARCH_API_KEY=sk-live-secret-1\n"
            "SEARCH_BASE_URL=http://10.0.0.9:8080/v1\n"
            "EMBEDDING_BASE_URL=https://emb.internal.example.com/v1\n",
            encoding="utf-8",
        )
        for key, live, new in (
            ("SEARCH_API_KEY", "sk-live-secret-1", "sk-new-secret-2"),
            (
                "SEARCH_BASE_URL",
                "http://10.0.0.9:8080/v1",
                "https://new.example.com/v1",
            ),
            (
                "EMBEDDING_BASE_URL",
                "https://emb.internal.example.com/v1",
                "https://emb2.example.com/v1",
            ),
        ):
            # P3 起 URL 类键带格式护栏，preview 与写入同一套校验（新值必须是 http(s)）
            r = c.post(self.PREVIEW, json={"key": key, "value": new})
            assert r.status_code == 200, key
            assert live not in r.text, key
            assert new not in r.text, key
            j = r.json()
            assert j["current_file"] is True and j["current_runtime"] is True, key

    def test_write_first_stage_masks_non_sk_secret(self, monkeypatch, tmp_path):
        """写第一段的 old/new 对 secret 键一律掩码（旧口径只认 sk- 前缀，
        URL 类凭据原样漏进确认框 DOM）。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_text("SEARCH_BASE_URL=http://10.0.0.9:8080/v1\n", encoding="utf-8")
        r1 = self._post(
            c, {"key": "SEARCH_BASE_URL", "value": "https://new.example.com/v1"}
        )
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        assert r1.json()["old"] == "***"
        assert r1.json()["new"] == "***"
        assert "10.0.0.9" not in r1.text
        assert "new.example.com" not in r1.text

    def test_write_search_embedding_credentials(self, monkeypatch, tmp_path):
        """两段确认写入这 3 个凭据键：落盘 + os.environ 同步 + boot 生效 +
        sk- 前缀 key 经 masked 完全掩码（确认框不回显真值）。"""
        import os

        c, envf = self._mount_write(monkeypatch, tmp_path)
        for key, value in (
            ("SEARCH_API_KEY", "sk-search-abc"),
            ("EMBEDDING_API_KEY", "sk-emb-abc"),
        ):
            r1 = self._post(c, {"key": key, "value": value})
            assert r1.status_code == 200 and r1.json()["need_confirm"] is True, key
            assert r1.json()["new"] == "***", key  # sk- 前缀 masked
            r2 = self._post(
                c,
                {
                    "key": key,
                    "value": value,
                    "confirm_token": r1.json()["confirm_token"],
                    "confirm_nonce": r1.json()["confirm_nonce"],
                },
            )
            assert r2.status_code == 200 and r2.json()["ok"] is True, key
            assert r2.json()["effective"] == "boot", key  # 改后重启生效
            assert os.environ[key] == value
        # URL 类（EMBEDDING_BASE_URL）：落盘 + os.environ 同步
        url = "https://emb.example.com/v1"
        r1 = self._post(c, {"key": "EMBEDDING_BASE_URL", "value": url})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = self._post(
            c,
            {
                "key": "EMBEDDING_BASE_URL",
                "value": url,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert os.environ["EMBEDDING_BASE_URL"] == url
        text = envf.read_text(encoding="utf-8")
        assert "SEARCH_API_KEY=sk-search-abc" in text
        assert "EMBEDDING_BASE_URL=https://emb.example.com/v1" in text
        assert "EMBEDDING_API_KEY=sk-emb-abc" in text

    def test_write_search_base_url(self, monkeypatch, tmp_path):
        """SEARCH_BASE_URL 可写：两段确认落盘 + os.environ 同步 + boot 生效。"""
        import os

        c, envf = self._mount_write(monkeypatch, tmp_path)
        url = "https://search-proxy.example.com/v1/web-search"
        r1 = self._post(c, {"key": "SEARCH_BASE_URL", "value": url})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = self._post(
            c,
            {
                "key": "SEARCH_BASE_URL",
                "value": url,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert r2.json()["effective"] == "boot"
        assert os.environ["SEARCH_BASE_URL"] == url
        assert f"SEARCH_BASE_URL={url}" in envf.read_text(encoding="utf-8")

    def test_confirm_token_reuse_rejected(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"}).json()
        payload = {
            "key": "AGENT_VISION",
            "value": "true",
            "confirm_token": r1["confirm_token"],
            "confirm_nonce": r1["confirm_nonce"],
        }
        r2 = self._post(c, payload)
        assert r2.status_code == 200
        r3 = self._post(c, payload)
        assert r3.status_code == 400 and "reuse" in r3.json()["detail"]

    def test_token_bound_to_value(self, monkeypatch, tmp_path):
        """确认码绑定 key+值：拿 A 值的码去写 B 值必须被拒。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"}).json()
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "false",
                "confirm_token": r1["confirm_token"],
                "confirm_nonce": r1["confirm_nonce"],
            },
        )
        assert r2.status_code == 400
        assert envf.read_text(encoding="utf-8") == "AGENT_VISION=false\n"  # 未被改

    def test_credential_key_is_writable_but_masked(self, monkeypatch, tmp_path):
        """P3：凭据键可写（只写不回显）——两段确认里 old/new 一律掩码。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_text("LLM_API_KEY=sk-old-secret\n", encoding="utf-8")
        r1 = self._post(c, {"key": "LLM_API_KEY", "value": "sk-new-secret"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        j = r1.json()
        assert j["secret"] is True
        assert j["old"] == "***" and j["new"] == "***"
        assert "sk-old-secret" not in r1.text and "sk-new-secret" not in r1.text
        r2 = self._post(
            c,
            {
                "key": "LLM_API_KEY",
                "value": "sk-new-secret",
                "confirm_token": j["confirm_token"],
                "confirm_nonce": j["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert "LLM_API_KEY=sk-new-secret" in envf.read_text(encoding="utf-8")

    def test_tts_endpoint_change_requires_ssh_pair_edit(self, monkeypatch, tmp_path):
        """H1（REVIEW-858afcc..909e19e）：独立 endpoint/key 不能经 web 拆开换端点。

        即使已有 TTS key，它也可能属于旧端点；同端点重复写入不受影响。
        """
        monkeypatch.setenv("AGENT_TTS_ENABLED", "true")
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_text(
            "AGENT_VISION=false\nAGENT_TTS_BASE_URL=https://old.invalid/v1\n",
            encoding="utf-8",
        )
        r = self._post(
            c, {"key": "AGENT_TTS_BASE_URL", "value": "https://tts.invalid/v1"}
        )
        assert r.status_code == 400
        assert r.json()["detail"] == "guard_tts_endpoint_change_requires_ssh"
        assert "AGENT_TTS_BASE_URL=https://old.invalid/v1" in envf.read_text(
            encoding="utf-8"
        )

        first = self._post(
            c, {"key": "AGENT_TTS_BASE_URL", "value": "https://old.invalid/v1/"}
        )
        assert first.status_code == 200 and first.json()["need_confirm"] is True
        second = self._post(
            c,
            {
                "key": "AGENT_TTS_BASE_URL",
                "value": "https://old.invalid/v1/",
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 200

        same = self._post(
            c, {"key": "AGENT_TTS_BASE_URL", "value": "https://old.invalid/v1"}
        )
        assert same.status_code == 200 and same.json()["need_confirm"] is True

        monkeypatch.setenv("AGENT_TTS_API_KEY", "fake-independent-key")
        changed = self._post(
            c, {"key": "AGENT_TTS_BASE_URL", "value": "https://other.invalid/v1"}
        )
        assert changed.status_code == 400
        assert changed.json()["detail"] == "guard_tts_endpoint_change_requires_ssh"

    @pytest.mark.parametrize(
        "key,expect",
        [
            ("AGENT_PERMISSION_LEVEL", 200),  # 枚举护栏放行（附 run_shell 警告）
            ("SUPERUSERS", 422),  # guard_csv_not_numeric
            ("AGENT_WEB_TOKEN", 422),  # guard_token_too_short
            ("AGENT_WEB_WRITE", 422),  # bool_expect_true_false
            ("AGENT_WEB_ALLOW_CIDRS", 422),  # guard_cidr_invalid
            ("AGENT_ENV_FILE", 403),  # 不在 schema 里：仍不可写
            ("BLOCKED_USERS", 422),  # guard_csv_not_numeric
            ("DATABASE_URL", 400),  # guard_database_unreachable
            ("AGENT_SCHEDULER_TZ", 200),  # 普通字符串，放行
            ("AGENT_NUDGE_CONFIG", 422),  # guard_path_invalid
            ("AGENT_BUDGET_DIR", 422),  # guard_path_invalid
        ],
    )
    def test_permission_keys_now_writable_but_guarded(
        self, monkeypatch, tmp_path, key, expect
    ):
        """P3：权限/凭据/门禁类键不再一律 403——可写，但各自被护栏挡在落盘前。

        统一写 "high"（对任何键都不是合法值）：能过的只有真正接受它的两个键
        （权限级别枚举、时区字符串），其余必须被**具体护栏**拒掉；被拒的写入
        一律不得落盘。
        """
        c, envf = self._mount_write(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")
        r = self._post(c, {"key": key, "value": "high"})
        assert r.status_code == expect, f"{key}: {r.status_code} {r.text}"
        if expect == 200:
            assert r.json()["need_confirm"] is True
        elif key != "AGENT_ENV_FILE":
            assert "key_not_writable" not in r.json()["detail"], key
        assert envf.read_text(encoding="utf-8") == before, "第一段不得落盘"

    def test_retention_and_ssrf_keys_are_writable_but_flagged(self):
        """P3：数据保留期与图片/音频域名白名单可写，但必须带危险标记与说明。"""
        from plugins.qq_agent_adapter.config_write import WRITABLE
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        specs = {s.key: s for s in ENV_SPECS}
        for key in (
            "AGENT_GROUP_STATS_RETENTION_DAYS",
            "AGENT_IMAGE_HOSTS",
            "AGENT_MUSIC_AUDIO_HOSTS",
        ):
            assert key in WRITABLE, key
            assert specs[key].risk == "danger", key
            assert specs[key].warning, key

    def test_schema_covers_env_example_and_invariants(self):
        """schema 是单一事实源：.env.example 的每个键都必须在册。

        这条是防漂移的主闸：新增 env 却忘了登记，设置页就永远看不到它。
        """
        import re
        from pathlib import Path

        from plugins.qq_agent_adapter.config_write import WRITABLE
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        text = (Path(__file__).resolve().parents[1] / ".env.example").read_text(
            encoding="utf-8"
        )
        documented = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))
        assert documented == {s.key for s in ENV_SPECS}, documented ^ {
            s.key for s in ENV_SPECS
        }
        assert set(WRITABLE) == {s.key for s in ENV_SPECS if s.writable}
        # P3：schema 里的键全部可写——危险键靠护栏 + 写入前确认，不靠"不可写"
        assert set(WRITABLE) == {s.key for s in ENV_SPECS}
        specs = {s.key: s for s in ENV_SPECS}
        for key in (
            "LLM_API_KEY",
            "LLM_MODELS",  # 条目里可内联 key
            "AGENT_WEB_TOKEN",
            "AGENT_WEB_WRITE",
            "SUPERUSERS",
            "ALLOWED_GROUPS",
            "AGENT_PERMISSION_LEVEL",
            "DATABASE_URL",
        ):
            assert specs[key].risk == "danger", f"{key} 缺危险标记"
            assert specs[key].warning, f"{key} 缺影响说明"
        # 写面自身的落点不在 schema 里：改它等于改任意键，仍不可写
        assert "AGENT_ENV_FILE" not in WRITABLE
        # 原有 8 键必须仍在（回归：扩表不得挤掉已上线的写入面）
        for key in (
            "AGENT_VISION",
            "AGENT_GROUP_CONTEXT",
            "AGENT_GROUP_CONTEXT_LINES",
            "AGENT_GROUP_CONTEXT_TTL",
            "AGENT_WAKE_WORDS",
            "AGENT_BUDGET_DAILY_TOKENS",
            "AGENT_BUDGET_ENFORCE",
            "LLM_MODEL",
        ):
            assert key in WRITABLE, f"{key} 被误删"
        for spec in WRITABLE.values():
            assert spec.kind in {"bool", "int", "float", "csv", "str"}

    def test_self_message_ledger_schema_matches_runtime_and_validates(
        self, monkeypatch, tmp_path
    ):
        """自身消息台账：schema 类型/默认值与读取端一致，写入走正整数/秒数校验。"""
        from plugins.qq_agent_adapter import outbound
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        specs = {s.key: s for s in ENV_SPECS}
        capacity = specs["AGENT_SELF_MESSAGE_CAPACITY"]
        ttl = specs["AGENT_SELF_MESSAGE_TTL"]
        assert capacity.kind == "int"
        assert capacity.default == str(outbound.DEFAULT_SELF_MESSAGE_CAPACITY)
        assert capacity.min_value == 1
        assert ttl.kind == "float"
        assert float(ttl.default) == outbound.DEFAULT_SELF_MESSAGE_TTL
        assert ttl.min_value == 0.0
        assert capacity.live is True and ttl.live is True
        assert capacity.description and ttl.description

        monkeypatch.delenv("AGENT_SELF_MESSAGE_CAPACITY", raising=False)
        monkeypatch.delenv("AGENT_SELF_MESSAGE_TTL", raising=False)
        assert (
            outbound._self_message_capacity() == outbound.DEFAULT_SELF_MESSAGE_CAPACITY
        )
        assert outbound._self_message_ttl() == outbound.DEFAULT_SELF_MESSAGE_TTL
        monkeypatch.setenv("AGENT_SELF_MESSAGE_CAPACITY", "0")
        monkeypatch.setenv("AGENT_SELF_MESSAGE_TTL", "nan")
        assert (
            outbound._self_message_capacity() == outbound.DEFAULT_SELF_MESSAGE_CAPACITY
        )
        assert outbound._self_message_ttl() == outbound.DEFAULT_SELF_MESSAGE_TTL

        c, envf = self._mount_write(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")
        for key, value, detail in (
            ("AGENT_SELF_MESSAGE_CAPACITY", "0", "int_below_min"),
            ("AGENT_SELF_MESSAGE_CAPACITY", "-1", "int_below_min"),
            ("AGENT_SELF_MESSAGE_CAPACITY", "1.5", "int_expect_integer"),
            ("AGENT_SELF_MESSAGE_TTL", "-1", "float_below_min"),
        ):
            r = self._post(c, {"key": key, "value": value})
            assert r.status_code == 422, (key, value, r.text)
            assert r.json()["detail"] == detail
            assert envf.read_text(encoding="utf-8") == before

        for key, value in (
            ("AGENT_SELF_MESSAGE_CAPACITY", "1"),
            ("AGENT_SELF_MESSAGE_TTL", "0.5"),
        ):
            r = self._post(c, {"key": key, "value": value})
            assert r.status_code == 200 and r.json()["need_confirm"] is True, r.text
            assert r.json()["effective"] == "live"

    def test_write_panel_is_schema_driven(self):
        """页面不再手抄白名单：列表由 /api/settings 的 schema 渲染。"""
        assert "indexSettings" in web._PAGE
        # 簇导航 + 单簇 panel（一次只看一个簇，避免长列表）
        assert "initClusters" in web._PAGE
        assert "renderClusterPanel" in web._PAGE
        assert "selectCluster" in web._PAGE
        assert "filterSettings" in web._PAGE
        assert "const WRITABLE = [" not in web._PAGE, "旧的硬编码白名单应已移除"
        # 灰置分支必须真的存在（静态标记；JS 行为由临时实例截图复核）
        assert "簇已关闭" in web._PAGE and "is-locked" in web._PAGE
        assert "clusterBody" in web._PAGE and "cnav" in web._PAGE
        # LLM provider 面板挂在顶层「模型」标签（renderModelView → providerPanel），
        # 设置 llm 簇只留跳转指引（2026-10-20 从簇内搬出，防双入口漂移）
        assert 'c.id === "llm"' in web._PAGE and "前往模型" in web._PAGE
        assert 'c.id === "llm" ? providerPanel(lastSettings)' not in web._PAGE
        assert "function renderModelView" in web._PAGE
        assert "providerPanel(d)" in web._PAGE
        assert 'setView("model")' in web._PAGE.replace(
            "setView(\\'model\\')", 'setView("model")'
        )
        assert '"model", "Model", "modelView"' in web._PAGE
        # TTS 独立页与设置簇跳转：配置仍由同一 schema / 写接口驱动
        assert 'id="tabTts"' in web._PAGE and 'id="ttsView"' in web._PAGE
        assert '"tts", "Tts", "ttsView"' in web._PAGE
        assert "function renderTtsView" in web._PAGE
        assert 'bindSettingRowActions("ttsConfigPanel")' in web._PAGE
        assert 'c.id === "tts"' in web._PAGE and "前往语音" in web._PAGE
        assert 'view === "tts"' in web._PAGE
        # 未设置时预选默认值（否则温度默认 0.7 会显示成下拉第一项 0）
        assert 'raw !== "" ? raw : String(it.default' in web._PAGE

    def test_invalid_value_422(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        r = self._post(c, {"key": "AGENT_GROUP_CONTEXT_LINES", "value": "0"})
        assert r.status_code == 422
        r = self._post(
            c,
            {
                "key": "AGENT_WAKE_WORDS",
                "value": "a\nAGENT_WEB_TOKEN=pwned",
            },
        )
        assert r.status_code == 422 and "forbidden" in r.json()["detail"]

    def test_budget_keys_double_write(self, monkeypatch, tmp_path):
        class FakeBudget:
            daily_tokens = 0
            enforce = False

        import agentcore.budget as budget_mod

        fake = FakeBudget()
        monkeypatch.setattr(budget_mod, "get_budget", lambda: fake)
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_text("AGENT_BUDGET_ENFORCE=false\n", encoding="utf-8")
        r1 = self._post(
            c, {"key": "AGENT_BUDGET_DAILY_TOKENS", "value": "50000"}
        ).json()
        r2 = self._post(
            c,
            {
                "key": "AGENT_BUDGET_DAILY_TOKENS",
                "value": "50000",
                "confirm_token": r1["confirm_token"],
                "confirm_nonce": r1["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        assert fake.daily_tokens == 50000
        assert "AGENT_BUDGET_DAILY_TOKENS=50000" in envf.read_text(encoding="utf-8")

    def test_verify_failure_rolls_back(self, monkeypatch, tmp_path):
        """写后验证失败：文件必须被还原 + 留 rollback 审计。"""
        from agentcore.diagnostics import clear as _clear

        c, envf = self._mount_write(monkeypatch, tmp_path)
        original = envf.read_text(encoding="utf-8")
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"}).json()
        _clear()
        try:
            monkeypatch.setattr(web.cw, "verify_env", lambda *a, **kw: False)
            r2 = self._post(
                c,
                {
                    "key": "AGENT_VISION",
                    "value": "true",
                    "confirm_token": r1["confirm_token"],
                    "confirm_nonce": r1["confirm_nonce"],
                },
            )
            assert r2.status_code == 500 and "rolled_back" in r2.json()["detail"]
            assert envf.read_text(encoding="utf-8") == original
            from agentcore.diagnostics import recent as _recent

            assert any(e["kind"] == "config_write_rollback" for e in _recent(5))
        finally:
            _clear()

    def test_yaml_write_roundtrip_and_live_label(self, monkeypatch, tmp_path):
        """config.yaml 与 .env 共用两段确认；max_iterations 写入后热更新 engine。"""
        import types

        cfg = tmp_path / "config.yaml"
        cfg.write_text("agent:\n  max_iterations: 8  # 工具轮数\n", encoding="utf-8")
        monkeypatch.setenv("AGENT_CONFIG", str(cfg))
        engine = types.SimpleNamespace(max_iterations=8)
        monkeypatch.setattr(
            "nonebot.get_driver",
            lambda: types.SimpleNamespace(_agent_engine=engine),
        )
        c, _ = self._mount_write(monkeypatch, tmp_path)
        r1 = self._post(c, {"key": "yaml:agent.max_iterations", "value": "10"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        assert r1.json()["effective"] == "live"
        r2 = self._post(
            c,
            {
                "key": "yaml:agent.max_iterations",
                "value": "10",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert r2.json()["scope"] == "yaml" and r2.json()["effective"] == "live"
        assert engine.max_iterations == 10, "写入后必须同步运行中的 engine"
        text = cfg.read_text(encoding="utf-8")
        assert "max_iterations: 10" in text and "# 工具轮数" in text

    def test_yaml_path_keys_are_writable_but_flagged(self, monkeypatch, tmp_path):
        """P3：yaml 归档/备份段可写（不再是 403），危险键确认弹窗带影响说明。"""
        c, _ = self._mount_write(monkeypatch, tmp_path)
        r = self._post(c, {"key": "yaml:archive.keep_days", "value": "1"})
        assert r.status_code == 200 and r.json()["need_confirm"] is True
        assert r.json()["warning"], "危险键的确认弹窗必须带影响说明"

    def test_yaml_bad_value_422(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        r = self._post(c, {"key": "yaml:agent.max_iterations", "value": "abc"})
        assert r.status_code == 422 and "expect_number" in r.json()["detail"]

    def test_settings_payload_carries_write_enabled(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        d = c.get(f"{web.PREFIX}/api/settings").json()
        assert d["write_enabled"] is True
        c2, _ = self._mount_write(monkeypatch, tmp_path, write=None)
        d2 = c2.get(f"{web.PREFIX}/api/settings").json()
        assert d2["write_enabled"] is False

    # ---- LLM_MODEL：运行期切模型（探测闸门 + 运行态同步）----

    def _mount_model(self, monkeypatch, tmp_path, probe_detail=""):
        """挂载写面，桩掉探测与共享 LLMClient。

        返回 ``(client, envf, fake_llm, probes)``：probes 记录探测次数——
        第一段（发确认码）不许探测，第二段（落盘）必须探测一次。
        """
        import agentcore.skills.registry  # noqa: F401  # 单跑时确保已导入（patch 目标）
        from plugins.qq_agent_adapter import model_switch

        class FakeLLM:
            def __init__(self):
                self.active = None

            def set_active(self, entry):
                self.active = entry

            @staticmethod
            def resolve_entry(entry):
                # 裸名对回池条目：单测里池为空，原样返回即可
                return entry

        fake = FakeLLM()
        # 不能按字符串路径 patch：agentcore.skills 包把单例导出为同名属性
        # ``registry``，monkeypatch 的 derive_importpath 会解析到那个实例上
        import sys

        monkeypatch.setattr(
            sys.modules["agentcore.skills.registry"],
            "get_shared_llm_client",
            lambda: fake,
        )
        probes: list = []

        async def fake_probe(entry):
            probes.append(entry)
            return probe_detail

        monkeypatch.setattr(model_switch, "probe_failure_detail", fake_probe)
        c, envf = self._mount_write(monkeypatch, tmp_path)
        return c, envf, fake, probes

    def test_llm_model_write_hot_applies(self, monkeypatch, tmp_path):
        """写 LLM_MODEL：落盘 + 同步共享客户端的活跃位（重启后仍一致）。"""
        c, envf, fake, probes = self._mount_model(monkeypatch, tmp_path)
        r1 = self._post(c, {"key": "LLM_MODEL", "value": "step-3"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        assert probes == [], "第一段只发确认码，不该探测"
        r2 = self._post(
            c,
            {
                "key": "LLM_MODEL",
                "value": "step-3",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert "LLM_MODEL=step-3" in envf.read_text(encoding="utf-8")
        assert fake.active is not None and fake.active.model == "step-3"
        assert len(probes) == 1, "第二段落盘前必须探测一次"

    def test_llm_model_rejects_key_in_value(self, monkeypatch, tmp_path):
        """活跃位不接受 key：值会进审计与回执，key 只属于 LLM_MODELS 池条目。"""
        c, _envf, _fake, probes = self._mount_model(monkeypatch, tmp_path)
        r = self._post(
            c, {"key": "LLM_MODEL", "value": "step-3@https://api.x.com/v1|sk-leak"}
        )
        assert r.status_code == 422 and "bad_model_spec" in r.json()["detail"]
        assert probes == []

    def test_llm_model_probe_failure_blocks_write(self, monkeypatch, tmp_path):
        """探测不过就不落盘：写坏一个模型名会让之后每轮对话都失败。"""
        c, envf, _fake, probes = self._mount_model(
            monkeypatch, tmp_path, probe_detail="探测失败：HTTP 404 model not found"
        )
        original = envf.read_text(encoding="utf-8")
        r1 = self._post(c, {"key": "LLM_MODEL", "value": "typo-model"}).json()
        r2 = self._post(
            c,
            {
                "key": "LLM_MODEL",
                "value": "typo-model",
                "confirm_token": r1["confirm_token"],
                "confirm_nonce": r1["confirm_nonce"],
            },
        )
        assert r2.status_code == 409 and "404" in r2.json()["detail"]
        assert envf.read_text(encoding="utf-8") == original, "探测失败不得落盘"
        assert len(probes) == 1

    def test_llm_model_probe_not_run_without_session(self, monkeypatch, tmp_path):
        """REVIEW-1b16fa7..9c2d3c1 H3 回归（2026-10-31 语义更新）：探测只在
        有效登录会话内发生——无会话/仅持原始 token 时一次探测都不许发生
        （旧实现探测在 _consume_confirm 之前，持 web token 即可让 bot 携主
        key POST 任意 model@http://attacker 端点；2FA 前移到登录后，这道门
        变成「会话只能由 token+2FA 换得」）。"""
        c, _envf, _fake, probes = self._mount_model(monkeypatch, tmp_path)
        app = c.app
        url = f"{web.PREFIX}/api/settings/write"
        body = {"key": "LLM_MODEL", "value": "m@http://attacker.tld/v1"}
        # 无凭证 → 401，无探测
        r_anon = TestClient(app, client=("10.1.2.3", 5000)).post(url, json=body)
        assert r_anon.status_code == 401
        # 仅持原始 token（未过 2FA 登录）→ 同样 401，无探测
        r_raw = TestClient(
            app, headers={"Authorization": "Bearer t0ken"}, client=("10.1.2.3", 5000)
        ).post(url, json=body)
        assert r_raw.status_code == 401
        assert probes == [], "无登录会话不许探测"

    def test_llm_model_probe_failure_refunds_nonce(self, monkeypatch, tmp_path):
        """探测失败退还 nonce：管理员改名后可用同一 challenge 重试
        （原「探测在前，失败时码还有效」的诉求以退还确认凭证实现）。"""
        c, _envf, _fake, probes = self._mount_model(
            monkeypatch, tmp_path, probe_detail="探测失败：HTTP 404"
        )
        r1 = self._post(c, {"key": "LLM_MODEL", "value": "typo-model"}).json()
        body = {
            "key": "LLM_MODEL",
            "value": "typo-model",
            "confirm_token": r1["confirm_token"],
            "confirm_nonce": r1["confirm_nonce"],
        }
        r2 = self._post(c, body)
        assert r2.status_code == 409
        assert len(probes) == 1
        r3 = self._post(c, body)  # 同一 nonce 重试：探测仍失败，但不得 confirm_reused
        assert r3.status_code == 409
        assert "confirm_reused" not in r3.text
        assert len(probes) == 2

    def test_write_face_not_mounted_without_gate(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path, write=None)
        paths = {getattr(r, "path", "") for r in c.app.routes}
        assert f"{web.PREFIX}/api/settings/write" not in paths
        assert f"{web.PREFIX}/api/settings" in paths  # 读面不受影响

    def test_write_panel_wired_in_page(self):
        assert "editKey" in web._PAGE
        assert "api/settings/write" in web._PAGE
        assert "write_enabled" in web._PAGE
        assert "rebootBot" in web._PAGE

    def test_duplicate_key_lines_409(self, monkeypatch, tmp_path):
        """.env 同键重复：合法请求撞上脏文件 → 409 让管理员手工处理，而非 500。

        线上探针实锤（2026-09-29 审查）：裸异常直接穿透路由。
        """
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_text(
            "AGENT_VISION=false\nOTHER=1\nAGENT_VISION=false\n", encoding="utf-8"
        )
        original = envf.read_text(encoding="utf-8")
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 200  # 挑战段不读写盘，正常发码
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 409 and "duplicate" in r2.json()["detail"]
        assert envf.read_text(encoding="utf-8") == original  # 未被改动

    def test_missing_env_file_read_only_409(self, monkeypatch, tmp_path):
        """.env 不存在：env 写面只读，第一段发确认码前即 409 env_file_missing（不再 500）。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.unlink()
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 409
        assert r1.json()["detail"] == "env_file_missing"
        assert "need_confirm" not in r1.json()
        # 伪造第二段同样预检拦截，不进入写盘、不创建 .env
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": "unused",
                "confirm_nonce": "unused",
            },
        )
        assert r2.status_code == 409 and r2.json()["detail"] == "env_file_missing"
        assert not envf.exists()

    def test_crlf_env_file_bytes_preserved(self, monkeypatch, tmp_path):
        """CRLF .env：只改目标行，全文件其余字节（含 \\r\\n）原样保留。

        审查探针实锤（2026-09-29）：文本模式通用换行翻译会把整个文件静默转 LF。
        纯函数层测得到 patch，测不到 read/IO 翻译——必须在 HTTP 全路径上钉住。
        """
        c, envf = self._mount_write(monkeypatch, tmp_path)
        envf.write_bytes(b"AGENT_VISION=false\r\nOTHER=1\r\n")
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        assert envf.read_bytes() == b"AGENT_VISION=true\r\nOTHER=1\r\n"

    # ---- REVIEW-26fec4d..3ce6e0a M1–M10 修复回归 ----
    def test_m1_confirm_single_use(self, monkeypatch, tmp_path):
        """确认 challenge 单次有效：同一 nonce 第二次到达 = confirm_reused。

        challenge 带 5 分钟时效，nonce 仍须单次消费（时效内也不许重放）。
        2FA 已前移到登录（2026-10-31），这里只验防重放/防篡改本体。
        """
        nonce = "n1"
        token = web._confirm_token(nonce, "AGENT_VISION", "true")
        assert web._consume_confirm(nonce, token, "AGENT_VISION", "true") is None
        # 同一 nonce 第二次：拒绝（重放）
        assert (
            web._consume_confirm(nonce, token, "AGENT_VISION", "true")
            == "confirm_reused"
        )
        # 别的 nonce（新挑战）不受影响
        token2 = web._confirm_token("n2", "AGENT_VISION", "true")
        assert web._consume_confirm("n2", token2, "AGENT_VISION", "true") is None
        assert all(isinstance(k, str) for k in web._used_confirms)

    # ---- REVIEW-1b16fa7..9c2d3c1 H4：challenge 时效 + 失败限速 ----
    def test_h4_challenge_expires_after_window(self, monkeypatch, tmp_path):
        """challenge 超窗口时效：过期的 (nonce, token) 拒绝。

        旧实现 challenge 无任何时间成分——持 challenge 者固定一个 nonce 就能
        无限重放。TOTP 爆破面已随 2FA 前移到登录口（见 TestLoginSession），
        时效语义对 challenge 本体仍然成立。"""
        nonce = "exp1"
        stale = web._confirm_token(
            nonce,
            "AGENT_VISION",
            "true",
            ts=int(time.time()) - (web._WRITE_WINDOW + 30),
        )
        assert (
            web._consume_confirm(nonce, stale, "AGENT_VISION", "true")
            == "confirm_invalid_or_expired"
        )
        # 窗口内刚签发的正常消费
        fresh = web._confirm_token(nonce, "AGENT_VISION", "true")
        assert web._consume_confirm(nonce, fresh, "AGENT_VISION", "true") is None

    def test_h4_login_lock_scoped_and_reset(self, monkeypatch):
        """H4 爆破面平移到登录后的两个残余细节（主体锁定见
        TestLoginSession.test_login_bad_2fa_counted_and_locked）：

        ① 锁定按源 IP 隔离——一个 IP 锁了不连坐别的 IP；
        ② 成功登录清零该 IP 计数（管理员手滑输错不背锅）。"""
        monkeypatch.setenv("AGENT_WEB_WRITE", "1")
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", "0.0.0.0/0")
        app = _mount(monkeypatch)
        ip_a = ("10.77.77.77", 1)
        ip_b = ("10.9.9.9", 2)
        for _ in range(web._LOGIN_FAIL_LIMIT):
            r = TestClient(
                app, headers={"Authorization": "Bearer t0ken"}, client=ip_a
            ).post(f"{web.PREFIX}/api/login", json={"totp_code": "000000"})
            assert r.status_code == 401
        # ① ip_a 已锁，ip_b 用正确码照常登录
        assert (
            TestClient(app, headers={"Authorization": "Bearer t0ken"}, client=ip_a)
            .post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
            .status_code
            == 429
        )
        assert (
            TestClient(app, headers={"Authorization": "Bearer t0ken"}, client=ip_b)
            .post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
            .status_code
            == 200
        )
        web._sessions.clear()
        # ② ip_b 错 4 次 → 成功一次（清零）→ 再错 4 次，仍不到 5 次锁
        for _ in range(4):
            TestClient(
                app, headers={"Authorization": "Bearer t0ken"}, client=ip_b
            ).post(f"{web.PREFIX}/api/login", json={"totp_code": "000000"})
        assert (
            TestClient(app, headers={"Authorization": "Bearer t0ken"}, client=ip_b)
            .post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
            .status_code
            == 200
        )
        web._sessions.clear()
        for _ in range(4):
            r = TestClient(
                app, headers={"Authorization": "Bearer t0ken"}, client=ip_b
            ).post(f"{web.PREFIX}/api/login", json={"totp_code": "000000"})
            assert r.status_code == 401, "成功后计数应清零，这 4 次不该锁"

    def test_m5_non_ascii_bearer_401(self, monkeypatch, tmp_path):
        """M5：Authorization 头含非 ASCII（latin-1 可编码）必须 401，而不是 500。"""
        app = _mount(monkeypatch)
        # bytes 头：httpx 的 str header 按 ASCII 编码，发不出非 ASCII 字节；
        # 服务端按 latin-1 解码后 issued 到 compare_digest 的正是非 ASCII str
        r = TestClient(app, headers={"Authorization": b"Bearer caf\xe9"}).get(
            f"{web.PREFIX}/api/overview"
        )
        assert r.status_code == 401, r.text[:120]

    def test_m5_non_ascii_confirm_400(self, monkeypatch, tmp_path):
        """M5：confirm_token 非 ASCII 必须 400（旧实现 compare_digest TypeError→500）。"""
        c, _ = self._mount_write(monkeypatch, tmp_path)
        r = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": " caf\u00e9 "[:5],
                "confirm_nonce": "abcd1234",
            },
        )
        assert r.status_code == 400
        assert "confirm" in r.json()["detail"]

    def test_m4_symlink_env_409(self, monkeypatch, tmp_path, symlinks_supported):
        """M4：AGENT_ENV_FILE 为 symlink 时写面 409 拒写（旧实现静默替换链接）。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        real = tmp_path / "real.env"
        real.write_text("AGENT_VISION=false\n", encoding="utf-8")
        envf.unlink()
        envf.symlink_to(real)
        r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        r2 = self._post(
            c,
            {
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 409 and "symlink" in r2.json()["detail"]
        assert envf.is_symlink()  # 链接本体未被替换
        assert "false" in real.read_text(encoding="utf-8")  # 真实目标未被改

    def test_m10_audit_records_source_ip(self, monkeypatch, tmp_path):
        """M10：config_write 审计必须带 source_ip（定稿 who 的落实）。"""
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        c, _ = self._mount_write(monkeypatch, tmp_path)
        _clear()
        try:
            r1 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
            self._post(
                c,
                {
                    "key": "AGENT_VISION",
                    "value": "true",
                    "confirm_token": r1.json()["confirm_token"],
                    "confirm_nonce": r1.json()["confirm_nonce"],
                },
            )
            ev = [e for e in _recent(5) if e["kind"] == "config_write"][0]
            assert ev["source_ip"] == "10.1.2.3"
            assert ev["confirm_nonce"] == r1.json()["confirm_nonce"]
        finally:
            _clear()

    def test_no_native_dialogs(self):
        """二次确认全部走页内模态框，不再用浏览器原生 confirm/prompt。"""
        assert "!confirm(" not in web._PAGE
        assert "prompt(" not in web._PAGE
        assert "function confirmDialog" in web._PAGE
        assert "confirmDialog(" in web._PAGE

    def test_m6_m7_page_js_fixed(self):
        """M6/M7 页面护栏：编辑二段必须带 nonce；下载不得再用 location.href。"""
        import re

        edit = re.search(r"function editKey\(key.*?\n}", web._PAGE, re.DOTALL)
        assert edit, "editKey 不在页面里"
        # 二段确认现在在 writeSetting（editKey 只负责弹表单）
        write = re.search(
            r"async function writeSetting\(key, value.*?\n}", web._PAGE, re.DOTALL
        )
        assert write, "writeSetting 不在页面里"
        assert "confirm_nonce: res.data.confirm_nonce" in write.group(0)
        assert 'location.href = "api/logs/download' not in web._PAGE
        assert "URL.createObjectURL" in web._PAGE
        assert "confirm_nonce" in web._PAGE

    def test_secret_write_blank_keeps_and_clear_removes(self, monkeypatch, tmp_path):
        """P3：凭据留空提交 = 不修改；只有显式「清除此值」才写空串。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        # apply_runtime 会直接写 os.environ；用 monkeypatch 记账，teardown 还原
        monkeypatch.setenv("LLM_API_KEY", "sk-old-secret")
        envf.write_text("LLM_API_KEY=sk-old-secret\n", encoding="utf-8")

        # 普通写入留空：后端也拒（前端另有一层"未修改"提示，不发请求）
        r = self._post(c, {"key": "LLM_API_KEY", "value": ""})
        assert r.status_code == 422 and r.json()["detail"] == "empty_value"
        assert "sk-old-secret" in envf.read_text(encoding="utf-8")

        # 显式清除：两段确认后落成空值，旧值彻底消失
        r1 = self._post(c, {"key": "LLM_API_KEY", "value": "", "clear": True})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        assert r1.json()["clear"] is True and r1.json()["secret"] is True
        assert r1.json()["old"] == "***" and r1.json()["new"] == ""
        assert "sk-old-secret" not in r1.text
        r2 = self._post(
            c,
            {
                "key": "LLM_API_KEY",
                "value": "",
                "clear": True,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True
        assert r2.json()["old"] == "***" and r2.json()["new"] == ""
        text = envf.read_text(encoding="utf-8")
        assert re.search(r"^LLM_API_KEY=\s*$", text, re.M), text
        assert "sk-old-secret" not in text

        # 自锁类键没有清除入口：写空 = 整个 /agent-web 不挂载
        r3 = self._post(c, {"key": "AGENT_WEB_TOKEN", "value": "", "clear": True})
        assert (
            r3.status_code == 422 and r3.json()["detail"] == "guard_clear_not_allowed"
        )

    def test_cidr_guard_requires_current_ip(self, monkeypatch, tmp_path):
        """P3 自锁护栏：访问白名单写完就生效，新列表必须含当前请求 IP。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")

        r = self._post(c, {"key": "AGENT_WEB_ALLOW_CIDRS", "value": "192.168.0.0/16"})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "guard_current_ip_required"
        assert envf.read_text(encoding="utf-8") == before

        # 含当前源 IP（10.1.2.3）才放行，且确认框带影响说明
        r2 = self._post(
            c,
            {
                "key": "AGENT_WEB_ALLOW_CIDRS",
                "value": "10.0.0.0/8,192.168.0.0/16",
            },
        )
        assert r2.status_code == 200 and r2.json()["need_confirm"] is True
        assert r2.json()["warning"]

        # 第二段也跑护栏：拿到合法确认码后把护栏换掉，落盘必须仍被挡住
        r3 = self._post(c, {"key": "AGENT_WEB_ALLOW_CIDRS", "value": "10.0.0.0/8"})
        assert r3.status_code == 200

        async def _always_reject(key, file_text, request):
            return "guard_current_ip_required"

        monkeypatch.setattr(web, "_context_guard", _always_reject)
        r4 = self._post(
            c,
            {
                "key": "AGENT_WEB_ALLOW_CIDRS",
                "value": "10.0.0.0/8",
                "confirm_token": r3.json()["confirm_token"],
                "confirm_nonce": r3.json()["confirm_nonce"],
            },
        )
        assert r4.status_code == 400, r4.text
        assert r4.json()["detail"] == "guard_current_ip_required"
        assert envf.read_text(encoding="utf-8") == before

    def test_cidr_guard_supports_wildcards_but_keeps_other_cidr_keys_strict(
        self, monkeypatch, tmp_path
    ):
        c, envf = self._mount_write(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")

        # 通配符未覆盖当前源 IP（10.1.2.3）仍按自锁护栏拒绝
        r = self._post(c, {"key": "AGENT_WEB_ALLOW_CIDRS", "value": "192.168.*.*"})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "guard_current_ip_required"
        assert envf.read_text(encoding="utf-8") == before

        # 覆盖当前源 IP 的通配符放行第一段确认
        ok = self._post(
            c, {"key": "AGENT_WEB_ALLOW_CIDRS", "value": "10.*,192.168.*.*"}
        )
        assert ok.status_code == 200 and ok.json()["need_confirm"] is True, ok.text

        # 非法通配符仍拒绝
        bad = self._post(c, {"key": "AGENT_WEB_ALLOW_CIDRS", "value": "10.*.x"})
        assert bad.status_code == 422, bad.text
        assert bad.json()["detail"] == "guard_cidr_invalid"

        # 可信代理由只接受严格 IP/CIDR，不接受通配符
        strict = self._post(c, {"key": "AGENT_WEB_TRUSTED_PROXIES", "value": "10.*"})
        assert strict.status_code == 422, strict.text
        assert strict.json()["detail"] == "guard_cidr_invalid"

    def test_superusers_guard_rejects_wildcard_and_empty(self, monkeypatch, tmp_path):
        """P3 权限护栏：SUPERUSERS 不接受通配/空值/非 ASCII 数字。"""
        c, envf = self._mount_write(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")
        for value, code in (
            ("*", "guard_superusers_wildcard"),
            ("", "guard_superusers_empty"),
            ("１２３", "guard_csv_not_numeric"),  # 全角数字过不了 isascii
        ):
            r = self._post(c, {"key": "SUPERUSERS", "value": value})
            assert r.status_code == 422, (value, r.text)
            assert r.json()["detail"] == code, (value, r.text)
        assert envf.read_text(encoding="utf-8") == before

        r = self._post(c, {"key": "SUPERUSERS", "value": "123,456"})
        assert r.status_code == 200 and r.json()["need_confirm"] is True
        assert r.json()["warning"]

    def test_permission_level_guard(self, monkeypatch, tmp_path):
        """P3 权限护栏：级别只有 low/medium/high，high 必须先告知 run_shell。"""
        c, _envf = self._mount_write(monkeypatch, tmp_path)
        r = self._post(c, {"key": "AGENT_PERMISSION_LEVEL", "value": "ultra"})
        assert r.status_code == 422 and r.json()["detail"] == "guard_permission_level"

        r_high = self._post(c, {"key": "AGENT_PERMISSION_LEVEL", "value": "high"})
        assert r_high.status_code == 200 and r_high.json()["need_confirm"] is True
        # spec 自带说明里就有 run_shell；值相关的那句只在真要升到 high 时追加
        assert "新值 high 将开放 run_shell" in r_high.json()["warning"]

        r_low = self._post(c, {"key": "AGENT_PERMISSION_LEVEL", "value": "low"})
        assert r_low.status_code == 200
        assert "新值 high" not in r_low.json()["warning"]

    def test_database_url_guard_rejects_unreachable(self, monkeypatch, tmp_path):
        """P3 启动护栏：DSN 先连一次，连不上就不许写（写错=bot 起不来）。"""
        import sys
        import types

        c, envf = self._mount_write(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")
        dsn = "postgresql://u:p@127.0.0.1:5432/yunbot_guard"

        calls: list[tuple[str, object]] = []
        fake = types.ModuleType("asyncpg")

        async def _connect(dsn_, timeout=None):
            calls.append((dsn_, timeout))
            raise OSError("connection refused")

        fake.connect = _connect
        monkeypatch.setitem(sys.modules, "asyncpg", fake)

        r = self._post(c, {"key": "DATABASE_URL", "value": dsn})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "guard_database_unreachable"
        assert calls and calls[0][1] == 3, calls
        assert dsn not in r.text
        assert envf.read_text(encoding="utf-8") == before

        class _Conn:
            async def close(self):
                return None

        async def _ok(dsn_, timeout=None):
            calls.append((dsn_, timeout))
            return _Conn()

        fake.connect = _ok
        r2 = self._post(c, {"key": "DATABASE_URL", "value": dsn})
        assert r2.status_code == 200 and r2.json()["need_confirm"] is True
        assert r2.json()["secret"] is True
        assert dsn not in r2.text  # 只写不回显

    def test_dangerous_write_confirm_includes_warning(self, monkeypatch, tmp_path):
        """P3：危险键的第一段响应必须带影响说明（确认框据此追加展示）。"""
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        specs = {s.key: s for s in ENV_SPECS}
        c, _envf = self._mount_write(monkeypatch, tmp_path)

        r = self._post(c, {"key": "AGENT_WEB_TOKEN", "value": "x" * 20})
        assert r.status_code == 200 and r.json()["need_confirm"] is True
        assert specs["AGENT_WEB_TOKEN"].warning in r.json()["warning"]

        # 普通键不带警告（不是所有写入都要吓人）
        r2 = self._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert r2.status_code == 200
        assert r2.json()["warning"] == ""
