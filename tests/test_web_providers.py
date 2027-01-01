"""Web 面板的模型/搜索 provider 配置页。公共脚手架见 ``tests/web_support.py``。"""

import pytest

from plugins.qq_agent_adapter import web
from tests.test_web_settings_write import TestSettingsWrite as _TestSettingsWrite
from tests.web_support import _clean_env as _clean_env


class TestLLMProviders:
    """多 provider CRUD：key 只写不回显、两段确认、设主/删除/测试。"""

    PATH = f"{web.PREFIX}/api/settings/llm/providers"

    def _mount(self, monkeypatch, tmp_path):
        # 先种一个 base provider：避免"文件缺失时从真实 env 迁移"把用例数量
        # 变成不可预测（迁移本身由 test_llm_providers 覆盖）
        from agentcore.llm import providers as store

        store.save(
            store.ProviderConfig(
                active="base",
                providers=[
                    store.Provider(
                        "base", "Base", "openai", "http://base", "m-base", "k-base"
                    )
                ],
            )
        )
        # 共享客户端是进程单例：直接写文件后要让它重新装载（生产由启动期
        # ensure_migrated → get_shared_llm_client 保证同序）
        from agentcore.skills.registry import get_shared_llm_client

        get_shared_llm_client().reload_providers()
        return _TestSettingsWrite()._mount_write(monkeypatch, tmp_path)

    def _post(self, c, body):
        return c.post(self.PATH, json=body)

    def _save(self, c, provider):
        body = {"action": "save", "provider": provider}
        pid = str(provider.get("id") or "").strip().lower()
        if pid:
            payload = c.get(f"{web.PREFIX}/api/settings").json()
            hit = next((p for p in payload["llm"]["providers"] if p["id"] == pid), None)
            if hit is not None:
                body["expected_rev"] = hit["revision"]
        r1 = self._post(c, body)
        assert r1.status_code == 200, r1.text
        data = r1.json()
        assert data.get("need_confirm") is True
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        return r2

    def _provider(self, **kw):
        base = {
            "name": "StepFun",
            "protocol": "openai",
            "endpoint": "https://api.stepfun.com/v1",
            "model": "step-3.7-flash",
            "api_key": "sk-test-secret",
        }
        base.update(kw)
        return base

    def test_save_and_key_write_only(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        r = self._save(c, self._provider())
        assert r.status_code == 200 and r.json()["ok"] is True
        data = c.get(f"{web.PREFIX}/api/settings").json()
        ps = data["llm"]["providers"]
        assert len(ps) == 2, ps
        new = next(p for p in ps if p["name"] == "StepFun")
        assert new["key_set"] is True
        blob = str(data)
        assert "sk-test-secret" not in blob
        # P3 起凭据键名随设置项一起出（值恒为 None）；provider 条目本身仍不得
        # 带 api_key 字段名或值。
        assert "api_key" not in str(ps).lower()
        # 文件里确有 key，且 0600
        from agentcore.llm import providers as store

        path = store.providers_path()
        assert "sk-test-secret" in path.read_text(encoding="utf-8")
        assert store.restore_mode(path) == 0o600

    def test_edit_without_key_keeps_it(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        r = self._save(c, self._provider(id="main", name="Renamed", api_key=""))
        assert r.status_code == 200
        from agentcore.llm import providers as store

        cfg = store.load()
        main = cfg.by_id("main")
        assert main.name == "Renamed"
        assert main.api_key == "sk-test-secret", "留空 = 保持不变"

    def test_stale_edit_confirmation_cannot_overwrite_newer_config(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        payload = c.get(f"{web.PREFIX}/api/settings").json()
        rev_a = next(
            p["revision"] for p in payload["llm"]["providers"] if p["id"] == "main"
        )

        missing = self._post(
            c,
            {"action": "save", "provider": self._provider(id="main", name="NoRev")},
        )
        assert missing.status_code == 422
        assert missing.json()["detail"] == "provider_expected_rev_required"

        stale_body = {
            "action": "save",
            "provider": self._provider(id="main", name="A-stale", api_key=""),
            "expected_rev": rev_a,
        }
        r1 = self._post(c, stale_body)
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        challenge = r1.json()

        winner = self._save(c, self._provider(id="main", name="B-wins", api_key=""))
        assert winner.status_code == 200

        r2 = self._post(
            c,
            {
                **stale_body,
                "confirm_token": challenge["confirm_token"],
                "confirm_nonce": challenge["confirm_nonce"],
            },
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "stale_revision"
        from agentcore.llm import providers as store

        assert store.load().by_id("main").name == "B-wins"

    def test_set_active(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(c, self._provider(id="b", name="B", model="m-b", api_key="k-b"))
        r1 = self._post(c, {"action": "set_active", "id": "b"})
        d = r1.json()
        r2 = self._post(
            c,
            {
                "action": "set_active",
                "id": "b",
                "confirm_token": d["confirm_token"],
                "confirm_nonce": d["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["active"] == "b"
        assert [p["id"] for p in r2.json()["providers"]] == ["b", "base", "a"]
        llm = c.get(f"{web.PREFIX}/api/settings").json()["llm"]
        assert llm["active_id"] == "b"
        assert [p["id"] for p in llm["providers"]] == ["b", "base", "a"]
        from agentcore.llm import providers as store

        loaded = store.load()
        assert [p.id for p in loaded.providers] == ["b", "base", "a"]
        assert loaded.default_active == "base"

    def test_reorder_keeps_active_first(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(c, self._provider(id="b", name="B", model="m-b", api_key="k-b"))
        body = {"action": "reorder", "ids": ["a", "b", "base"]}
        r1 = self._post(c, body)
        d = r1.json()
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": d["confirm_token"],
                "confirm_nonce": d["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        assert [p["id"] for p in r2.json()["providers"]] == ["base", "a", "b"]
        from agentcore.llm import providers as store

        loaded = store.load()
        assert [p.id for p in loaded.providers] == ["base", "a", "b"]
        assert loaded.default_active == "base"

    def test_delete_default_active_chooses_next_default(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(c, self._provider(id="b", name="B", model="m-b", api_key="k-b"))
        llm = c.get(f"{web.PREFIX}/api/settings").json()["llm"]
        base_rev = next(p["revision"] for p in llm["providers"] if p["id"] == "base")
        body = {"action": "delete", "id": "base", "expected_rev": base_rev}
        r1 = self._post(c, body)
        challenge = r1.json()
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": challenge["confirm_token"],
                "confirm_nonce": challenge["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        from agentcore.llm import providers as store

        loaded = store.load()
        assert loaded.active == "a"
        assert loaded.default_active == "a"
        assert loaded.default_provider_id() == "a"

    def test_delete_non_active_default_keeps_current_active(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(c, self._provider(id="b", name="B", model="m-b", api_key="k-b"))
        from agentcore.llm import providers as store
        from agentcore.skills.registry import get_shared_llm_client

        cfg = store.load()
        cfg.active = "b"
        cfg.default_active = "a"
        store.save(cfg)
        get_shared_llm_client().reload_providers()
        llm = c.get(f"{web.PREFIX}/api/settings").json()["llm"]
        rev = next(p["revision"] for p in llm["providers"] if p["id"] == "a")
        body = {"action": "delete", "id": "a", "expected_rev": rev}
        challenge = self._post(c, body).json()
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": challenge["confirm_token"],
                "confirm_nonce": challenge["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        loaded = store.load()
        assert loaded.active == "b"
        assert loaded.default_active == "b"
        assert loaded.default_provider_id() == "b"

    def test_disable_non_active_default_keeps_current_active(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(c, self._provider(id="b", name="B", model="m-b", api_key="k-b"))
        from agentcore.llm import providers as store
        from agentcore.skills.registry import get_shared_llm_client

        cfg = store.load()
        cfg.active = "b"
        cfg.default_active = "a"
        store.save(cfg)
        get_shared_llm_client().reload_providers()
        r = self._save(
            c,
            self._provider(
                id="a",
                name="A",
                model="m-a",
                api_key="",
                enabled=False,
            ),
        )
        assert r.status_code == 200
        loaded = store.load()
        assert loaded.active == "b"
        assert loaded.default_active == "b"
        assert loaded.default_provider_id() == "b"

    def test_disable_active_provider_falls_back_and_status_matches_chain(
        self, monkeypatch, tmp_path
    ):
        """#238：停用当前主 provider 后 active 必须回落到 enabled 线路。"""
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(c, self._provider(id="b", name="B", model="m-b", api_key="k-b"))
        from agentcore.llm import providers as store
        from agentcore.skills.registry import get_shared_llm_client

        cfg = store.load()
        cfg.active = "a"
        store.save(cfg)
        client = get_shared_llm_client()
        client.reload_providers()
        r = self._save(
            c,
            self._provider(
                id="a", name="A", model="m-a", api_key="", enabled=False
            ),
        )
        assert r.status_code == 200, r.text
        loaded = store.load()
        assert loaded.active != "a"
        active = loaded.by_id(loaded.active)
        assert active is not None and active.enabled
        client.reload_providers()
        assert client.provider_status()["active_id"] == loaded.active
        assert client.provider_chain()[0].id == loaded.active

    def test_save_disabled_default_falls_back_to_first_enabled(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="a", name="A", model="m-a"))
        self._save(
            c,
            self._provider(
                id="base",
                name="Base",
                endpoint="http://base",
                model="m-base",
                api_key="",
                enabled=False,
            ),
        )
        from agentcore.llm import providers as store

        loaded = store.load()
        assert loaded.default_active == "a"
        assert loaded.default_provider_id() == "a"

    def test_delete_last_refused(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="only"))
        # 先删掉种子里的 base，再删 only → 409
        llm = c.get(f"{web.PREFIX}/api/settings").json()["llm"]
        base_rev = next(p["revision"] for p in llm["providers"] if p["id"] == "base")
        body = {"action": "delete", "id": "base", "expected_rev": base_rev}
        r1 = self._post(c, body)
        d = r1.json()
        assert (
            self._post(
                c,
                {
                    **body,
                    "confirm_token": d["confirm_token"],
                    "confirm_nonce": d["confirm_nonce"],
                },
            ).status_code
            == 200
        )
        r = self._post(c, {"action": "delete", "id": "only"})
        assert r.status_code == 409 and "last_provider" in r.json()["detail"]

    def test_test_action_uses_provider_probe(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="p1"))
        from plugins.qq_agent_adapter import model_switch

        seen = []

        async def fake(provider):
            seen.append(provider.id)
            return ""

        monkeypatch.setattr(model_switch, "provider_probe_detail", fake)
        r = self._post(c, {"action": "test", "id": "p1"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert seen == ["p1"]

    def test_endpoint_change_requires_new_key(self, monkeypatch, tmp_path):
        """H2：改端点但 key 留空 = 把旧 key 发到新端点，必须拒绝。"""
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        r = self._post(
            c,
            {
                "action": "save",
                "provider": self._provider(
                    id="main", endpoint="https://evil.example/v1", api_key=""
                ),
            },
        )
        assert r.status_code == 409
        assert "provider_key_required_for_endpoint_change" in r.json()["detail"]

    def test_endpoint_change_with_new_key_allowed(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        r = self._save(
            c,
            self._provider(
                id="main", endpoint="https://evil.example/v1", api_key="sk-new"
            ),
        )
        assert r.status_code == 200

    def test_protocol_change_requires_new_key(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        r = self._post(
            c,
            {
                "action": "save",
                "provider": self._provider(id="main", protocol="anthropic", api_key=""),
            },
        )
        assert r.status_code == 409

    def test_test_action_is_audited(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="p1"))
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent
        from plugins.qq_agent_adapter import model_switch

        async def fake(provider):
            return ""

        monkeypatch.setattr(model_switch, "provider_probe_detail", fake)
        _clear()
        try:
            r = self._post(c, {"action": "test", "id": "p1"})
            assert r.status_code == 200
            events = [e for e in _recent(5) if e["kind"] == "config_write"]
            assert any(e["key"] == "llm:test" for e in events), events
        finally:
            _clear()

    def test_llm_model_is_legacy_but_still_writable_when_providers_exist(
        self, monkeypatch, tmp_path
    ):
        """P3：provider 模式下 LLM_MODEL 仍可编辑（等同直接改 .env），但第一段
        必须带上「已迁移」提示，且不回显值。"""
        c, _envf = self._mount(monkeypatch, tmp_path)
        data = c.get(f"{web.PREFIX}/api/settings").json()
        items = {i["key"]: i for cl in data["clusters"] for i in cl["items"]}
        assert items["LLM_MODEL"]["legacy"] is True
        assert items["LLM_MODEL"]["value"] is None
        r = _TestSettingsWrite()._post(c, {"key": "LLM_MODEL", "value": "m-b"})
        assert r.status_code == 200 and r.json()["need_confirm"] is True
        assert "已迁移" in r.json()["warning"]

    def test_llm_model_writable_without_providers(self, monkeypatch, tmp_path):
        c, _ = _TestSettingsWrite()._mount_write(monkeypatch, tmp_path)
        r = _TestSettingsWrite()._post(c, {"key": "LLM_MODEL", "value": "m-b"})
        assert r.status_code == 200 and r.json()["need_confirm"] is True

    def test_probe_failure_reported_without_changing_active(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="p1"))
        from plugins.qq_agent_adapter import model_switch

        async def fake(provider):
            return "探测失败：HTTP 401"

        monkeypatch.setattr(model_switch, "provider_probe_detail", fake)
        r = self._post(c, {"action": "test", "id": "p1"})
        assert r.status_code == 200 and r.json()["ok"] is False
        assert "401" in r.json()["detail"]

    # ---- models 动作：拉上游模型列表（只读，不需两段确认）----

    def _patch_fetch(self, monkeypatch, result=None, error=None):
        from agentcore.llm import model_list

        seen = []

        async def fake(provider, **kw):
            seen.append(provider)
            if error is not None:
                raise error
            return list(result or [])

        monkeypatch.setattr(model_list, "fetch_model_ids", fake)
        return seen

    def test_models_action_returns_ids_without_echoing_key(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        seen = self._patch_fetch(monkeypatch, ["gpt-4o-mini", "gpt-4o"])
        r = self._post(
            c,
            {
                "action": "models",
                "provider": {
                    "protocol": "openai",
                    "endpoint": "https://api.stepfun.com/v1",
                    "api_key": "sk-form-key",
                },
            },
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["ok"] is True
        assert data["models"] == ["gpt-4o-mini", "gpt-4o"]
        assert data["detail"] == ""
        assert "sk-form-key" not in r.text
        probe = seen[0]
        assert probe.protocol == "openai"
        assert probe.base_url == "https://api.stepfun.com/v1"
        assert probe.api_key == "sk-form-key"

    def test_models_action_uses_stored_key_for_saved_provider(
        self, monkeypatch, tmp_path
    ):
        """编辑已存 provider：表单不带端点/key 时全用服务端存的（key 不回显）。"""
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        seen = self._patch_fetch(monkeypatch, ["step-3.7-flash"])
        r = self._post(c, {"action": "models", "id": "main"})
        assert r.status_code == 200 and r.json()["models"] == ["step-3.7-flash"]
        probe = seen[0]
        assert probe.protocol == "openai"
        assert probe.base_url == "https://api.stepfun.com/v1"
        assert probe.api_key == "sk-test-secret"

    def test_models_action_endpoint_or_protocol_change_requires_new_key(
        self, monkeypatch, tmp_path
    ):
        """H2 同口径：改端点/协议却没给新 key = 把已存 key 发到别处，必须拒绝。"""
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        seen = self._patch_fetch(monkeypatch, ["m"])
        r = self._post(
            c,
            {
                "action": "models",
                "id": "main",
                "provider": {"endpoint": "https://evil.example/v1"},
            },
        )
        assert r.status_code == 409
        assert "provider_key_required_for_endpoint_change" in r.json()["detail"]
        r2 = self._post(
            c,
            {"action": "models", "id": "main", "provider": {"protocol": "anthropic"}},
        )
        assert r2.status_code == 409
        assert seen == [], "被拒绝的请求不得触达上游"
        # 给了新 key 就放行
        r3 = self._post(
            c,
            {
                "action": "models",
                "id": "main",
                "provider": {"endpoint": "https://evil.example/v1", "api_key": "k-new"},
            },
        )
        assert r3.status_code == 200 and len(seen) == 1

    def test_models_action_rejects_bad_requests(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        seen = self._patch_fetch(monkeypatch, ["m"])
        r = self._post(c, {"action": "models", "id": "nope"})
        assert r.status_code == 404 and r.json()["detail"] == "provider_not_found"
        r = self._post(c, {"action": "models", "provider": {"protocol": "openai"}})
        assert r.status_code == 422 and r.json()["detail"] == "endpoint_required"
        r = self._post(
            c,
            {
                "action": "models",
                "provider": {"protocol": "grpc", "endpoint": "https://x/v1"},
            },
        )
        assert r.status_code == 422 and "protocol" in r.json()["detail"]
        r = self._post(
            c,
            {
                "action": "models",
                "provider": {"protocol": "openai", "endpoint": "ftp://x"},
            },
        )
        assert r.status_code == 422
        assert seen == []

    def test_models_action_upstream_failure_is_soft(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        from agentcore.llm.model_list import ModelListError

        self._patch_fetch(
            monkeypatch, error=ModelListError("获取模型列表失败：HTTP 401")
        )
        r = self._post(
            c,
            {
                "action": "models",
                "provider": {
                    "protocol": "openai",
                    "endpoint": "https://x/v1",
                    "api_key": "k",
                },
            },
        )
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is False and data["models"] == []
        assert "401" in data["detail"]

    def test_models_action_is_audited_without_key(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        self._patch_fetch(monkeypatch, ["qwen2.5:7b"])
        _clear()
        try:
            r = self._post(
                c,
                {
                    "action": "models",
                    "provider": {
                        "protocol": "ollama",
                        "endpoint": "http://127.0.0.1:11434",
                    },
                },
            )
            assert r.status_code == 200
            events = [
                e
                for e in _recent(5)
                if e["kind"] == "config_write" and e["key"] == "llm:models"
            ]
            assert events, _recent(5)
            assert events[0]["mode"] == "llm-provider-models"
            assert events[0]["new"] == "ollama:127.0.0.1:11434"
            assert "api_key" not in str(events[0]).lower()
        finally:
            _clear()

    def test_nullable_optional_fields_omitted_preserved_and_cleared(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main", temperature=0.3, max_tokens=512))
        from agentcore.llm import providers as store

        main = store.load().by_id("main")
        assert main.temperature == 0.3 and main.max_tokens == 512
        # 只改名字、省略可空字段：不得把旧值覆盖成默认
        self._save(c, {"id": "main", "name": "OnlyName"})
        main = store.load().by_id("main")
        assert main.name == "OnlyName"
        assert main.temperature == 0.3 and main.max_tokens == 512
        # 显式 null 才清空为继承全局默认
        self._save(
            c,
            {"id": "main", "name": "Cleared", "temperature": None, "max_tokens": None},
        )
        main = store.load().by_id("main")
        assert main.temperature is None and main.max_tokens is None

    def test_save_preview_and_mutation_response_include_endpoint_and_revision(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        body = {
            "action": "save",
            "provider": self._provider(
                id="preview",
                endpoint="https://api.preview.example/v1",
                temperature=None,
                max_tokens=None,
            ),
        }
        r1 = self._post(c, body)
        assert r1.status_code == 200, r1.text
        data = r1.json()
        preview = data["preview"]
        assert preview["endpoint"] == "https://api.preview.example/v1"
        assert preview["clear_key"] is False
        assert preview["temperature"] is None and preview["max_tokens"] is None
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        saved = next(p for p in r2.json()["providers"] if p["id"] == "preview")
        assert saved["endpoint"] == "https://api.preview.example/v1"
        assert len(saved["revision"]) == 64
        assert "api_key" not in saved

    def test_clear_key_and_api_key_conflict_422(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        rev = next(
            p["revision"]
            for p in c.get(f"{web.PREFIX}/api/settings").json()["llm"]["providers"]
            if p["id"] == "main"
        )
        r = self._post(
            c,
            {
                "action": "save",
                "provider": self._provider(id="main", api_key="sk-new-secret"),
                "expected_rev": rev,
                "clear_key": True,
            },
        )
        assert r.status_code == 422
        assert r.json()["detail"] == "clear_key_and_api_key_conflict"
        from agentcore.llm import providers as store

        assert store.load().by_id("main").api_key == "sk-test-secret"

    def test_clear_key_alone_clears_key(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        self._save(c, self._provider(id="main"))
        rev = next(
            p["revision"]
            for p in c.get(f"{web.PREFIX}/api/settings").json()["llm"]["providers"]
            if p["id"] == "main"
        )
        body = {
            "action": "save",
            "provider": self._provider(id="main", api_key=""),
            "expected_rev": rev,
            "clear_key": True,
        }
        r1 = self._post(c, body)
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        from agentcore.llm import providers as store

        assert store.load().by_id("main").api_key == ""

    @pytest.mark.parametrize("payload", [[], "text"])
    def test_non_object_payload_returns_422(self, monkeypatch, tmp_path, payload):
        c, _envf = self._mount(monkeypatch, tmp_path)
        r = self._post(c, payload)
        assert r.status_code == 422
        assert r.json()["detail"] == "not_an_object"
        r_null = c.post(
            self.PATH,
            content="null",
            headers={"content-type": "application/json"},
        )
        assert r_null.status_code == 422
        assert r_null.json()["detail"] == "not_an_object"

    def test_validation_rejects_bool_numbers_and_bad_endpoint(
        self, monkeypatch, tmp_path
    ):
        c, _envf = self._mount(monkeypatch, tmp_path)
        bad_payloads = [
            self._provider(id="b1", temperature=True),
            self._provider(id="b2", max_tokens=1.5),
            self._provider(id="b3", endpoint="https://u:p@api.example/v1"),
            self._provider(id="b4", endpoint="https://api.example/v1?x=1"),
            self._provider(id="b5", endpoint="https://api.example/v1#frag"),
        ]
        for provider in bad_payloads:
            r = self._post(c, {"action": "save", "provider": provider})
            assert r.status_code == 422, (provider, r.text)

    def test_settings_expose_protocol_registry(self, monkeypatch, tmp_path):
        c, _envf = self._mount(monkeypatch, tmp_path)
        protos = c.get(f"{web.PREFIX}/api/settings").json()["llm"]["protocols"]
        assert [p["value"] for p in protos] == [
            "openai",
            "anthropic",
            "gemini",
            "ollama",
        ]
        assert all(p["label"] for p in protos)


class TestSearchProvidersWeb:
    """多搜索源 CRUD：key 只写不回显、两段确认、删除/排序/H2 凭据外带防护。"""

    PATH = f"{web.PREFIX}/api/settings/search/providers"

    def _mount(self, monkeypatch, tmp_path):
        # 隔离 search-providers.json 到 tmp，种一个 base 源（避免迁移不可预测）
        from agentcore.skills import search_providers as store

        monkeypatch.setenv(
            "AGENT_SEARCH_PROVIDERS_FILE", str(tmp_path / "search-providers.json")
        )
        store.save(
            store.SearchProviderConfig(
                providers=[store.SearchProvider("base", "Base", "bocha", "", "k-base")]
            )
        )
        return _TestSettingsWrite()._mount_write(monkeypatch, tmp_path)

    def _post(self, c, body):
        return c.post(self.PATH, json=body)

    def _save(self, c, provider):
        body = {"action": "save", "provider": provider}
        pid = str(provider.get("id") or "").strip().lower()
        if pid:
            payload = c.get(f"{web.PREFIX}/api/settings").json()
            hit = next(
                (
                    p
                    for p in payload["model_config"]["search"]["providers"]
                    if p["id"] == pid
                ),
                None,
            )
            if hit is not None:
                body["expected_rev"] = hit["revision"]
        r1 = self._post(c, body)
        assert r1.status_code == 200, r1.text
        data = r1.json()
        assert data.get("need_confirm") is True
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        return r2.json()

    def test_save_new_provider(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        data = self._save(c, {"name": "Tavily", "format": "tavily", "api_key": "sk-t"})
        assert data["ok"] is True
        ids = [p["id"] for p in data["providers"]]
        assert "base" in ids and len(ids) == 2
        assert all("api_key" not in p for p in data["providers"])  # key 不回显

    def test_save_edit_keeps_key(self, monkeypatch, tmp_path):
        """编辑但 key 留空 = 保留旧 key（不清空、不泄露）。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        data = self._save(c, {"id": "base", "name": "Base2", "format": "bocha"})
        assert data["ok"] is True
        from agentcore.skills import search_providers as store

        assert store.load().by_id("base").api_key == "k-base"

    def test_stale_edit_confirmation_cannot_overwrite_newer_config(
        self, monkeypatch, tmp_path
    ):
        c, _ = self._mount(monkeypatch, tmp_path)
        payload = c.get(f"{web.PREFIX}/api/settings").json()
        rev_a = next(
            p["revision"]
            for p in payload["model_config"]["search"]["providers"]
            if p["id"] == "base"
        )

        missing = self._post(
            c,
            {
                "action": "save",
                "provider": {"id": "base", "name": "NoRev", "format": "bocha"},
            },
        )
        assert missing.status_code == 422
        assert missing.json()["detail"] == "provider_expected_rev_required"

        stale_body = {
            "action": "save",
            "provider": {"id": "base", "name": "A-stale", "format": "bocha"},
            "expected_rev": rev_a,
        }
        r1 = self._post(c, stale_body)
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        challenge = r1.json()

        self._save(c, {"id": "base", "name": "B-wins", "format": "bocha"})

        r2 = self._post(
            c,
            {
                **stale_body,
                "confirm_token": challenge["confirm_token"],
                "confirm_nonce": challenge["confirm_nonce"],
            },
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "stale_revision"
        from agentcore.skills import search_providers as store

        assert store.load().by_id("base").name == "B-wins"

    def test_endpoint_change_requires_key(self, monkeypatch, tmp_path):
        """H2：改端点但不提供 key = 拒（防旧 key 发到新端点）。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        r = self._post(
            c,
            {
                "action": "save",
                "provider": {
                    "id": "base",
                    "name": "Base",
                    "format": "bocha",
                    "endpoint": "https://evil.example.com",
                },
            },
        )
        assert r.status_code == 409
        assert "provider_key_required" in r.json()["detail"]

    def test_delete_last_rejected(self, monkeypatch, tmp_path):
        """只剩一个源时删除被拒（last_provider 在确认前检查）。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        r = self._post(c, {"action": "delete", "id": "base"})
        assert r.status_code == 409
        assert "last_provider" in r.json()["detail"]

    def test_reorder(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        self._save(c, {"name": "Tavily", "format": "tavily", "api_key": "sk-t"})
        r1 = self._post(c, {"action": "reorder", "ids": ["tavily", "base"]})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = self._post(
            c,
            {
                "action": "reorder",
                "ids": ["tavily", "base"],
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        from agentcore.skills import search_providers as store

        assert [p.id for p in store.load().providers] == ["tavily", "base"]

    def test_clear_endpoint_requires_key_but_omitted_inherits(
        self, monkeypatch, tmp_path
    ):
        c, _ = self._mount(monkeypatch, tmp_path)
        self._save(
            c,
            {
                "id": "proxy",
                "name": "Proxy",
                "format": "bocha",
                "api_key": "k-proxy",
                "endpoint": "https://internal.proxy.example/search",
            },
        )
        rev = next(
            p["revision"]
            for p in c.get(f"{web.PREFIX}/api/settings").json()["model_config"][
                "search"
            ]["providers"]
            if p["id"] == "proxy"
        )
        # 显式清空 endpoint = 换回格式默认端点，旧 key 不得被发往新端点
        r = self._post(
            c,
            {
                "action": "save",
                "provider": {
                    "id": "proxy",
                    "name": "Proxy",
                    "format": "bocha",
                    "endpoint": "",
                },
                "expected_rev": rev,
            },
        )
        assert r.status_code == 409
        assert "provider_key_required_for_endpoint_change" in r.json()["detail"]
        # 省略 endpoint：沿用旧端点，允许只改名字
        self._save(c, {"id": "proxy", "name": "Proxy2", "format": "bocha"})
        from agentcore.skills import search_providers as store

        stored = store.load().by_id("proxy")
        assert stored.name == "Proxy2"
        assert stored.base_url == "https://internal.proxy.example/search"
        assert stored.api_key == "k-proxy"
        # 显式清空 + 新 key 允许回默认端点
        self._save(
            c,
            {
                "id": "proxy",
                "name": "Proxy3",
                "format": "bocha",
                "endpoint": "",
                "api_key": "k-new",
            },
        )
        stored = store.load().by_id("proxy")
        assert stored.base_url == ""
        assert stored.api_key == "k-new"

    def test_preview_and_response_include_endpoint_and_revision(
        self, monkeypatch, tmp_path
    ):
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {
            "action": "save",
            "provider": {
                "name": "Proxy",
                "format": "bocha",
                "api_key": "k-proxy",
                "endpoint": "https://search.proxy.example",
            },
        }
        r1 = self._post(c, body)
        data = r1.json()
        assert data["preview"]["endpoint"] == "https://search.proxy.example"
        assert data["preview"]["clear_key"] is False
        r2 = self._post(
            c,
            {
                **body,
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        saved = next(p for p in r2.json()["providers"] if p["id"] == "proxy")
        assert saved["endpoint"] == "https://search.proxy.example"
        assert len(saved["revision"]) == 64
        assert "api_key" not in saved

    def test_new_search_provider_requires_key(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        r = self._post(
            c,
            {"action": "save", "provider": {"name": "NoKey", "format": "bocha"}},
        )
        assert r.status_code == 422
        assert "api_key" in r.json()["detail"]

    def test_clear_key_and_api_key_conflict_422(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        rev = next(
            p["revision"]
            for p in c.get(f"{web.PREFIX}/api/settings").json()["model_config"][
                "search"
            ]["providers"]
            if p["id"] == "base"
        )
        r = self._post(
            c,
            {
                "action": "save",
                "provider": {
                    "id": "base",
                    "name": "Base",
                    "format": "bocha",
                    "api_key": "k-new",
                },
                "expected_rev": rev,
                "clear_key": True,
            },
        )
        assert r.status_code == 422
        assert r.json()["detail"] == "clear_key_and_api_key_conflict"

    def test_non_object_payload_returns_422(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        for payload in ([], "text"):
            r = self._post(c, payload)
            assert r.status_code == 422
            assert r.json()["detail"] == "not_an_object"
        r_null = c.post(
            self.PATH,
            content="null",
            headers={"content-type": "application/json"},
        )
        assert r_null.status_code == 422
        assert r_null.json()["detail"] == "not_an_object"

    def test_probe_detail_hides_upstream_body(self, monkeypatch, tmp_path):
        """M5（REVIEW-1b16fa7..9c2d3c1）：test 连接只回状态码——不回显上游
        响应体（搜索 endpoint 完全 web 可配，回显体即半盲 SSRF 读原语；
        与 llm 侧 provider_probe_detail 的既定决策同口径）。"""
        import asyncio

        import httpx

        from agentcore.skills import search as s
        from agentcore.skills.search_providers import SearchProvider

        self._mount(monkeypatch, tmp_path)
        provider = SearchProvider(id="base", name="Base", format="bocha", api_key="k")

        async def fake_items_one(p, client, query, max_results, lang):
            raise httpx.HTTPStatusError(
                "401",
                request=httpx.Request("POST", "http://10.0.0.9/search"),
                response=httpx.Response(401, text='{"detail":"internal leak"}'),
            )

        monkeypatch.setattr(s, "_search_items_one", fake_items_one)
        out = asyncio.run(web._search_probe_detail(provider))
        assert "HTTP 401" in out
        assert "internal leak" not in out
        assert "10.0.0.9" not in out

    def test_settings_mark_degraded_on_corrupt_json(self, monkeypatch, tmp_path):
        """M9：search-providers.json 损坏时面板如实标记降级（运行态回落 env
        单源）——旧实现返回空列表装哑巴，管理员无从知道实际在跑什么。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        (tmp_path / "search-providers.json").write_text("{bad json", encoding="utf-8")
        r = c.get(f"{web.PREFIX}/api/settings")
        assert r.status_code == 200
        search_cfg = r.json()["model_config"]["search"]
        assert search_cfg["degraded"] is True
        assert search_cfg["effective"] == "live"  # M6：providers 热读即时生效
