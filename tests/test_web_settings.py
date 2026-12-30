"""Web 面板设置：只读视图、env/schema 一致性、分簇。写路径见 ``tests/test_web_settings_write.py``。公共脚手架见 ``tests/web_support.py``。"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.test_web_settings_write import TestSettingsWrite as _TestSettingsWrite
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _client as _client
from tests.web_support import _mount as _mount


class TestSettingsView:
    """设置视图（/api/settings）：只读、同门禁、白名单键、无密钥、降级不 500。"""

    URL = f"{web.PREFIX}/api/settings"

    def _get(self, monkeypatch, **kw):
        app = _mount(monkeypatch, **kw)
        return _client(app)[0].get(self.URL)

    def test_endpoint_locked_same_as_overview(self, monkeypatch):
        """settings 与 overview 同一道门：无 token/错 token/query token 一律 401。"""
        app = _mount(monkeypatch)
        assert TestClient(app).get(self.URL).status_code == 401
        assert (
            TestClient(app, headers={"Authorization": "Bearer nope"})
            .get(self.URL)
            .status_code
            == 401
        )
        assert TestClient(app).get(f"{self.URL}?token=t0ken").status_code == 401

    def test_groups_present_and_effective_labeled(self, monkeypatch):
        d = self._get(monkeypatch).json()
        for key in (
            "llm",
            "runtime_flags",
            "budget",
            "memory_summary",
            "rag",
            "backup_archive",
            "tts",
        ):
            assert key in d, f"缺少 {key}"
            if d[key] is not None:
                assert d[key].get("effective") in ("live", "boot"), key
        assert isinstance(d["errors"], list)

    def test_runtime_flags_reflect_env(self, monkeypatch):
        monkeypatch.setenv("AGENT_WAKE_WORDS", "小助手,云崽")
        d = self._get(monkeypatch).json()
        f = d["runtime_flags"]
        assert f is not None, "运行开关只读 env，不依赖 driver"
        assert f["effective"] == "live"
        assert f["wake_words"] == ["小助手", "云崽"]
        assert set(f) == {"effective", "vision", "group_context", "wake_words"}

    def test_tts_status_block(self, monkeypatch):
        """独立语音页的状态块只回安全摘要，不回端点或凭据。"""
        monkeypatch.setenv("AGENT_TTS_ENABLED", "1")
        monkeypatch.setenv("AGENT_TTS_BASE_URL", "https://tts.example.com/v1")
        monkeypatch.setenv("AGENT_TTS_API_KEY", "sk-tts-secret")
        monkeypatch.setenv("AGENT_TTS_MODEL", "stepaudio-2.5-tts")
        monkeypatch.setenv("AGENT_TTS_VOICE", "wenrounvsheng")
        monkeypatch.setenv("AGENT_TTS_ALLOWED_GROUPS", "123,456")
        monkeypatch.setenv("AGENT_TTS_VOICE_PROBABILITY", "35")
        d = self._get(monkeypatch).json()
        t = d["tts"]
        assert t is not None and t["effective"] == "boot"
        assert t["enabled"] is True
        assert t["voice_probability"] == 35
        assert t["provider_ready"] is True
        assert t["model"] == "stepaudio-2.5-tts"
        assert t["voice"] == "wenrounvsheng"
        assert t["allowed_group_count"] == 2
        assert isinstance(t["silk_ready"], bool)
        blob = str(d)
        assert "https://tts.example.com" not in blob
        assert "sk-tts-secret" not in blob
        # P3 起凭据**键名**随设置项一起出（值恒为 None），tts 状态块本身仍只回
        # 安全摘要——字段名与值都不许出现在这一块里。
        tblob = str(t).lower()
        assert "base_url" not in tblob and "api_key" not in tblob

    def test_no_secrets_in_payload(self, monkeypatch):
        """密钥/端点**值**绝不进响应体。

        P3 起凭据键名随设置项一起出（管理员要能看见有哪些键、是否已设置），
        但值恒为 None：键名可以出现，任何真实值都不许出现。
        """
        import os

        d = self._get(monkeypatch).json()
        blob = str(d)
        items = [it for g in d["settings"]["groups"] for it in g["items"]]
        secrets = [it for it in items if it["secret"]]
        assert secrets, "payload 里应当能看到凭据键名"
        assert all(it["value"] is None for it in secrets), "凭据行不得带值"
        assert all(it["default"] == "" for it in secrets), "凭据行不得带默认值"
        assert "sk-" not in blob
        for env_key in ("LLM_API_KEY", "EMBEDDING_API_KEY", "AGENT_WEB_TOKEN"):
            v = os.getenv(env_key)
            if v:
                assert v not in blob, f"{env_key} 的真实值泄漏进了设置响应"

    def test_model_config_block(self, monkeypatch, tmp_path):
        """模型页 M3/M4 数据。embedding 单源（endpoint_set/key_set）；搜索多源
        （providers 列表，admin_view 含完整 endpoint 不含 key，仅鉴权 web 面）。
        字段名与 secret 值不得泄漏 base_url/api_key 子串（endpoint URL 允许回显）。"""
        # 隔离 search-providers.json：指向不存在的 tmp 路径，强制回落 env 单配置
        monkeypatch.setenv(
            "AGENT_SEARCH_PROVIDERS_FILE",
            str(tmp_path / "no-search-providers.json"),
        )
        monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")
        monkeypatch.setenv("EMBEDDING_DIM", "2048")
        monkeypatch.setenv("EMBEDDING_BASE_URL", "https://api.example.com/v1")
        monkeypatch.setenv("EMBEDDING_API_KEY", "sk-emb-secret")
        monkeypatch.setenv("SEARCH_PROVIDER", "bocha")
        monkeypatch.setenv("SEARCH_API_KEY", "sk-search-secret")
        monkeypatch.setenv("SEARCH_BASE_URL", "https://search-proxy.example.com/v1")
        d = self._get(monkeypatch).json()
        mc = d["model_config"]
        assert mc is not None and mc["effective"] == "boot"
        emb = mc["embedding"]
        assert emb["model"] == "text-embedding-3-small"
        assert emb["dim"] == "2048"
        assert emb["endpoint_set"] is True and emb["key_set"] is True
        srch = mc["search"]
        assert srch["lang"] == "zh-CN"
        ps = srch["providers"]
        assert len(ps) == 1
        assert ps[0]["format"] == "bocha"
        assert ps[0]["key_set"] is True
        # admin_view 回显完整 endpoint（鉴权 web 面允许）
        assert ps[0]["endpoint"] == "https://search-proxy.example.com/v1"
        # 格式下拉单一事实源：FORMATS 注册表全量下发（含 baidu/zhipu/serper/exa），
        # label 即展示名——前端动态渲染，后端加格式不再改 JS
        formats = srch["formats"]
        assert [f["value"] for f in formats] == [
            "bocha",
            "tavily",
            "stepfun",
            "baidu",
            "zhipu",
            "serper",
            "exa",
            "firecrawl",
        ]
        assert {
            "value": "baidu",
            "label": "百度 AI 搜索",
            "default_endpoint": "https://qianfan.baidubce.com/v2/ai_search/web_search",
        } in formats
        assert {
            "value": "stepfun",
            "label": "阶跃 StepFun",
            "default_endpoint": "https://api.stepfun.com/v1/search",
        } in formats
        assert all(
            set(f) == {"value", "label", "default_endpoint"}
            and f["default_endpoint"].startswith("https://")
            for f in formats
        )
        # 字段名与 secret 值不得泄漏 base_url/api_key 子串（endpoint URL 允许回显）；
        # P3 起凭据键名在 settings 段合法出现，这里只看 model_config 这一块
        blob = str(mc).lower()
        assert "base_url" not in blob and "api_key" not in blob
        assert "sk-emb-secret" not in str(d) and "sk-search-secret" not in str(d)
        assert "https://api.example.com" not in str(d)  # embedding 端点不回显

    def test_backup_archive_whitelist_only(self, monkeypatch, tmp_path):
        """config.yaml 备份/归档段只出白名单键——段里混进敏感值不得被整段倒出。"""
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "archive:\n  dir: data/archive\n  keep_days: 7\n"
            'backup:\n  dir: data/backups\n  keep: 7\n  cron: "30 3 * * *"\n'
            '  mirror_dir: ""\n  internal_token: topsecret\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("AGENT_CONFIG", str(cfg))
        d = self._get(monkeypatch).json()
        ba = d["backup_archive"]
        assert ba["effective"] == "boot"
        assert set(ba["archive"]) == {"dir", "keep_days"}
        assert set(ba["backup"]) == {"dir", "keep", "cron", "mirror_dir"}
        assert "topsecret" not in str(d)

    def test_memory_summary_whitelist_only(self, monkeypatch):
        """agent: 段同样只出白名单键（有 driver 用 engine.config，无则 null）。"""
        d = self._get(monkeypatch).json()
        ms = d["memory_summary"]
        if ms is None:
            assert any(s.startswith("memory_summary") for s in d["errors"])
        else:
            assert set(ms) == {"effective", *web._AGENT_CFG_KEYS}

    def test_memory_summary_helper_whitelist(self):
        """白名单逻辑是纯函数，不依赖 driver 可直接单测——段里混进的键不得带出。"""
        ms = web._memory_summary_from(
            {"extract_facts": False, "history_token_budget": 3000, "secret_thing": "x"}
        )
        assert ms["effective"] == "boot"
        assert ms["extract_facts"] is False
        assert ms["history_token_budget"] == 3000
        assert "secret_thing" not in ms
        assert set(ms) == {"effective", *web._AGENT_CFG_KEYS}

    def test_memory_summary_reflects_live_max_iterations(self, monkeypatch):
        """REVIEW M-3：思考步数热更新后，总览必须显示运行值而非启动期快照。"""
        import types

        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        engine = types.SimpleNamespace(
            config={"max_iterations": 8, "extract_facts": True},
            max_iterations=20,
        )
        monkeypatch.setattr(
            "nonebot.get_driver",
            lambda: types.SimpleNamespace(_agent_engine=engine),
        )
        c, _ = _client(app)
        ms = c.get(f"{web.PREFIX}/api/settings").json()["memory_summary"]
        assert ms is not None
        assert ms["max_iterations"] == 20, "必须显示运行值，而不是启动期快照"
        assert ms["max_iterations_effective"] == "live"
        assert ms["extract_facts"] is True
        assert ms["effective"] == "boot"  # 其余 config.yaml 键仍是启动期装配

    def test_rag_shape_or_degrade(self, monkeypatch):
        d = self._get(monkeypatch).json()
        if d["rag"] is None:
            assert any(s.startswith("rag") for s in d["errors"])
        else:
            assert set(d["rag"]) == {
                "effective",
                "enabled",
                "top_k",
                "threshold",
                "digest_cron",
                "embedding",
            }

    def test_settings_tab_wired_in_page(self):
        """页面有设置入口且两个视图容器存在（防 tab 改没了没人发现）。"""
        assert 'id="tabSettings"' in web._PAGE
        assert 'id="settingsView"' in web._PAGE
        assert 'id="overviewView"' in web._PAGE
        assert "renderSettings" in web._PAGE
        assert "api/settings" in web._PAGE


class TestSettingsSchema:
    """全部设置上 web：schema 完整性 + 凭据不出现在响应体。"""

    def _get(self, monkeypatch, tmp_path=None):
        if tmp_path is not None:
            cfg = tmp_path / "config.yaml"
            if not cfg.exists():
                cfg.write_text(
                    "agent:\n  max_iterations: 8  # 工具轮数\n", encoding="utf-8"
                )
            monkeypatch.setenv("AGENT_CONFIG", str(cfg))
        c, _ = _TestSettingsWrite()._mount_write(monkeypatch, tmp_path or None)
        return c

    def test_payload_has_env_and_yaml_groups(self, monkeypatch, tmp_path):
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        d = self._get(monkeypatch, tmp_path).get(f"{web.PREFIX}/api/settings").json()
        env = d["settings"]
        cfg = d["config"]
        # P3：全部键都出且都可写（护栏在写入前，不靠"不可写"）
        assert env and env["total"] == len(ENV_SPECS)
        assert env["writable"] == env["total"]
        assert env["secret_count"] == sum(1 for s in ENV_SPECS if s.secret)
        assert {g["name"] for g in env["groups"]} >= {"模型与推理", "权限与 ACL"}
        assert cfg and cfg["error"] is None and cfg["total"] >= 30
        paths = {i["key"] for g in cfg["groups"] for i in g["items"]}
        assert "yaml:agent.max_iterations" in paths
        maxit = next(
            i
            for g in cfg["groups"]
            for i in g["items"]
            if i["key"] == "yaml:agent.max_iterations"
        )
        assert maxit["live"] is True and maxit["cluster"] == "llm"
        assert "思考步数" in maxit["label"]

    def test_credentials_and_urls_never_returned(self, monkeypatch, tmp_path):
        """P3：凭据**键名**出、**值**不出——注入已知值，响应体一个字节都不许有。"""
        marker = "sk-p3-marker-value"
        endpoint = "https://p3-marker.example.com/v1"
        token = "p3-marker-token-value"
        monkeypatch.setenv("LLM_API_KEY", marker)
        monkeypatch.setenv("LLM_BASE_URL", endpoint)
        monkeypatch.setenv("AGENT_WEB_TOKEN", token)
        d = self._get(monkeypatch, tmp_path).get(f"{web.PREFIX}/api/settings").json()
        blob = str(d)
        for bad in (marker, endpoint, token):
            assert bad not in blob, f"{bad} 出现在设置响应里"
        items = {i["key"]: i for g in d["settings"]["groups"] for i in g["items"]}
        for key in ("LLM_API_KEY", "LLM_BASE_URL", "AGENT_WEB_TOKEN"):
            assert items[key]["secret"] is True
            assert items[key]["value"] is None
            assert items[key]["default"] == ""
            assert items[key]["is_set"] is True

    def test_live_and_boot_are_labelled(self, monkeypatch, tmp_path):
        d = self._get(monkeypatch, tmp_path).get(f"{web.PREFIX}/api/settings").json()
        items = {i["key"]: i for g in d["settings"]["groups"] for i in g["items"]}
        assert items["AGENT_VISION"]["live"] is True, "vision 是调用时读 env"
        assert items["LLM_TEMPERATURE"]["live"] is False, "LLM 配置启动期装配"
        assert items["LLM_TEMPERATURE"]["writable"] is True
        # P3：安全边界键可写，但必须带危险标记与影响说明（写入前确认弹窗展示）
        for key in ("SUPERUSERS", "AGENT_WEB_WRITE"):
            assert items[key]["writable"] is True, key
            assert items[key]["risk"] == "danger", key
            assert items[key]["warning"], key

    def test_acl_values_visible_but_credentials_not(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SUPERUSERS", '["9001"]')
        d = self._get(monkeypatch, tmp_path).get(f"{web.PREFIX}/api/settings").json()
        items = {i["key"]: i for g in d["settings"]["groups"] for i in g["items"]}
        assert items["SUPERUSERS"]["value"] == '["9001"]'
        assert items["SUPERUSERS"]["writable"] is True
        assert items["SUPERUSERS"]["risk"] == "danger"

    def test_all_env_and_yaml_writable(self, monkeypatch, tmp_path):
        """P3/P5：214 个 env + 36 个 yaml 全部可见且 writable=True。

        "全部可写"是 P3 的核心契约：危险键靠护栏 + 写入前确认挡住，而不是靠
        "不可写"。这条锁的是**响应体口径**（页面拿不到 writable=True 就渲染
        不出编辑入口），schema 层由 test_schema_covers_env_example_and_invariants 锁。
        """
        from plugins.qq_agent_adapter.config_yaml import YAML_SPECS
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        d = self._get(monkeypatch, tmp_path).get(f"{web.PREFIX}/api/settings").json()
        env_items = [i for g in d["settings"]["groups"] for i in g["items"]]
        yaml_items = [i for g in d["config"]["groups"] for i in g["items"]]
        assert {i["key"] for i in env_items} == {s.key for s in ENV_SPECS}
        assert {i["path"] for i in yaml_items} == {s.path for s in YAML_SPECS}
        assert all(i["writable"] is True for i in env_items)
        assert all(i["writable"] is True for i in yaml_items)
        # 簇导航的「可写 N / 危险 M」计数也要跟着出（P4）
        clusters = {c["id"]: c for c in d["clusters"]}
        for cl in clusters.values():
            assert cl["danger"] == sum(
                1 for it in cl["items"] if it.get("risk") == "danger"
            ), cl["id"]
        assert clusters["advanced"]["danger"] > 0

    def test_secret_rows_expose_name_and_status_not_value(self, monkeypatch, tmp_path):
        """P3/P5：凭据行出键名/说明/是否已设置，**值**一个字节都不许回。"""
        from plugins.qq_agent_adapter import config_write as cw
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        marker = "sk-p5-secret-row-marker"
        monkeypatch.setenv("LLM_API_KEY", marker)
        monkeypatch.setenv("POSTGRES_PASSWORD", "p5-pg-marker")
        d = self._get(monkeypatch, tmp_path).get(f"{web.PREFIX}/api/settings").json()
        assert marker not in str(d) and "p5-pg-marker" not in str(d)
        items = {i["key"]: i for g in d["settings"]["groups"] for i in g["items"]}
        secrets = [s for s in ENV_SPECS if s.secret]
        assert secrets, "schema 里应当有凭据键"
        for s in secrets:
            it = items[s.key]
            assert it["secret"] is True, s.key
            assert it["value"] is None, s.key
            assert it["default"] == "", s.key
            assert isinstance(it["is_set"], bool), s.key
            assert it["label"] and it["description"], s.key
            assert it["can_clear"] == cw.can_clear(s), s.key
        assert items["LLM_API_KEY"]["is_set"] is True
        assert items["AGENT_TTS_API_KEY"]["is_set"] is False


class TestClusters:
    """设置簇：gate 排第一；gate 为关时同簇其余项前后端都拒写。"""

    def _mount(
        self,
        monkeypatch,
        tmp_path,
        env_text="AGENT_VISION=false\nAGENT_TTS_ENABLED=0\n",
    ):
        envf = tmp_path / ".env"
        envf.write_text(env_text, encoding="utf-8")
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "agent:\n  extract_facts: false  # 事实抽取\n"
            "  memory_facts_top_k: 5\n"
            "  history_token_budget: 3000\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("AGENT_CONFIG", str(cfg))
        c, _ = _TestSettingsWrite()._mount_write(monkeypatch, tmp_path)
        return c, envf, cfg

    def test_clusters_cover_schema_and_gate_first(self, monkeypatch, tmp_path):
        c, _envf, _cfg = self._mount(monkeypatch, tmp_path)
        d = c.get(f"{web.PREFIX}/api/settings").json()
        clusters = {x["id"]: x for x in d["clusters"]}
        assert len(clusters) == 20
        for cid, cl in clusters.items():
            if cl["gate_key"]:
                assert cl["items"][0]["key"] == cl["gate_key"], (
                    f"{cid} 的 gate 没排第一"
                )
        assert clusters["vision"]["gate_key"] == "AGENT_VISION"
        assert clusters["vision"]["gate_value"] is False
        assert clusters["tts"]["title"] == "语音合成"
        assert clusters["tts"]["gate_key"] == "AGENT_TTS_ENABLED"
        assert clusters["tts"]["gate_value"] is False
        assert {i["key"] for i in clusters["tts"]["items"]} == {
            "AGENT_TTS_ENABLED",
            "AGENT_TTS_VOICE_PROBABILITY",
            "AGENT_TTS_MODEL",
            "AGENT_TTS_VOICE",
            "AGENT_TTS_ALLOWED_GROUPS",
            "AGENT_TTS_MAX_CHARS",
            "AGENT_TTS_ACCOUNT_COOLDOWN",
            "AGENT_TTS_USER_COOLDOWN",
            "AGENT_TTS_GROUP_DAILY_CHARS",
            "AGENT_TTS_GLOBAL_DAILY_CHARS",
            "AGENT_TTS_PROVIDER_TIMEOUT",
            "AGENT_TTS_DEADLINE",
            "AGENT_TTS_MAX_AUDIO_MB",
            "AGENT_TTS_USAGE_FILE",
            # P3：凭据键名也随簇出（值恒为 None）
            "AGENT_TTS_BASE_URL",
            "AGENT_TTS_API_KEY",
        }
        tts_items = {i["key"]: i for i in clusters["tts"]["items"]}
        assert tts_items["AGENT_TTS_VOICE_PROBABILITY"]["min"] == 0
        assert tts_items["AGENT_TTS_VOICE_PROBABILITY"]["max"] == 100
        assert tts_items["AGENT_TTS_ACCOUNT_COOLDOWN"]["max"] == 86400
        assert tts_items["AGENT_TTS_USER_COOLDOWN"]["max"] == 86400
        assert tts_items["AGENT_TTS_GROUP_DAILY_CHARS"]["max"] == 10_000_000
        assert tts_items["AGENT_TTS_GLOBAL_DAILY_CHARS"]["max"] == 100_000_000
        assert tts_items["AGENT_TTS_PROVIDER_TIMEOUT"]["max"] == 300
        assert tts_items["AGENT_TTS_DEADLINE"]["max"] == 600
        assert clusters["memory"]["gate_key"] == "yaml:agent.extract_facts"
        assert clusters["memory"]["gate_value"] is False
        # 主动联系（nudge）：三个 env 都归到 nudge 簇，gate 是总开关
        assert clusters["nudge"]["gate_key"] == "AGENT_NUDGE_ENABLED"
        assert {i["key"] for i in clusters["nudge"]["items"]} == {
            "AGENT_NUDGE_ENABLED",
            "AGENT_NUDGE_CONFIG",
            "AGENT_NUDGE_TICK",
            "AGENT_NUDGE_HOTSPOT_FILE",
        }
        # 所有项都被某个簇覆盖
        total = sum(cl["total"] for cl in clusters.values())
        assert total == ((d["settings"]["total"] or 0) + (d["config"]["total"] or 0)), (
            "有设置项没归簇（或多算）"
        )

    def test_gate_off_rejects_sibling_env_key(self, monkeypatch, tmp_path):
        c, _envf, _cfg = self._mount(monkeypatch, tmp_path)
        r = _TestSettingsWrite()._post(
            c, {"key": "AGENT_VISION_MAX_IMAGE_KB", "value": "1024"}
        )
        assert r.status_code == 409
        assert "cluster_disabled:AGENT_VISION" in r.json()["detail"]

    def test_gate_itself_still_writable(self, monkeypatch, tmp_path):
        c, _envf, _cfg = self._mount(monkeypatch, tmp_path)
        r = _TestSettingsWrite()._post(c, {"key": "AGENT_VISION", "value": "true"})
        assert r.status_code == 200 and r.json()["need_confirm"] is True

    def test_gate_on_allows_sibling(self, monkeypatch, tmp_path):
        c, envf, _cfg = self._mount(monkeypatch, tmp_path)
        envf.write_text("AGENT_VISION=true\n", encoding="utf-8")
        r = _TestSettingsWrite()._post(
            c, {"key": "AGENT_VISION_MAX_IMAGE_KB", "value": "1024"}
        )
        assert r.status_code == 200 and r.json()["need_confirm"] is True

    def test_yaml_gate_off_rejects_sibling(self, monkeypatch, tmp_path):
        c, _envf, _cfg = self._mount(monkeypatch, tmp_path)
        r = _TestSettingsWrite()._post(
            c, {"key": "yaml:agent.memory_facts_top_k", "value": "8"}
        )
        assert r.status_code == 409
        assert "cluster_disabled:yaml:agent.extract_facts" in r.json()["detail"]

    def test_gate_parses_inline_comment(self, monkeypatch, tmp_path):
        """M7：`0  # 注释` 的实际生效值是 0，gate 不能当成开启。"""
        c, _envf, _cfg = self._mount(
            monkeypatch, tmp_path, env_text="AGENT_VISION=false  # 暂停\n"
        )
        r = _TestSettingsWrite()._post(
            c, {"key": "AGENT_VISION_MAX_IMAGE_KB", "value": "1024"}
        )
        assert r.status_code == 409
        assert "cluster_disabled:AGENT_VISION" in r.json()["detail"]

    def test_gate_dirty_value_warns_and_falls_back_to_default(
        self, monkeypatch, tmp_path, caplog
    ):
        """G（REVIEW 2026-11-02）：脏值不得静默按「关」。

        旧手解 `raw not in {0,false,no,off}` 把 ``disabled`` 判成 True 且无痕，
        运维以为关了实际开着。
        """
        c, envf, _cfg = self._mount(monkeypatch, tmp_path)
        # 必须写在 _mount 之后：_mount_write 会先把 env 文件盖成 false
        envf.write_text("AGENT_VISION=disabled\n", encoding="utf-8")
        import logging as _lg

        from agentcore import boolenv

        # boolenv 按 (key, raw) 全局去重；并行调度下别的用例可能先告警过。
        boolenv._warned.discard(("AGENT_VISION", "disabled"))
        with caplog.at_level(_lg.WARNING, logger="agentcore.boolenv"):
            assert web._gate_value("AGENT_VISION") is True
        assert "不是布尔值" in caplog.text and "disabled" in caplog.text

    def test_gate_reads_file_not_stale_environ(self, monkeypatch, tmp_path):
        """gate 只看文件：进程里残留的旧值不能把已存盘的关闭状态放过去。"""
        c, _envf, _cfg = self._mount(monkeypatch, tmp_path)
        monkeypatch.setenv("AGENT_VISION", "true")  # 模拟旧进程 environ
        r = _TestSettingsWrite()._post(
            c, {"key": "AGENT_VISION_MAX_IMAGE_KB", "value": "1024"}
        )
        assert r.status_code == 409

    def test_cluster_gate_still_blocks_siblings(self, monkeypatch, tmp_path):
        """P3 回归：键全部可写之后，簇闸门仍然是同簇兄弟键的硬门。

        危险键（SSRF 白名单）在 vision 簇关着时必须 409 且不落盘——「全量可写」
        放开的只是键级 writable，没有拆掉簇开关这道闸。
        """
        c, envf, _cfg = self._mount(monkeypatch, tmp_path)
        before = envf.read_text(encoding="utf-8")
        r = _TestSettingsWrite()._post(
            c, {"key": "AGENT_IMAGE_HOSTS", "value": "qpic.cn,evil.example.com"}
        )
        assert r.status_code == 409
        assert "cluster_disabled:AGENT_VISION" in r.json()["detail"]
        assert envf.read_text(encoding="utf-8") == before, "被簇闸门拒的写入不得落盘"
