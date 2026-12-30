"""无 .env（Compose environment 注入）部署下的 Web 与 /model 写面只读边界。

对应 issue #121 / NAS WebUI 计划。验收标准（AC）：

1. .env 缺失（非 symlink）时，env scope 的 Web 写入（含 ``LLM_MODEL``、``live=True``
   与 ``live=False`` 键）在第一段发确认码前、``_stale_revision``、上下文护栏与
   LLM 探测之前返回 HTTP 409 + 明确 reason（``detail``/``reason`` 为
   ``env_file_missing``），不返回 ``need_confirm``/``confirm_token``；preview
   接口同样 409。``settings_spec.live`` 不参与可写判断。
2. 第一段已发确认码后 .env 被删：第二段同样 409 ``env_file_missing`` 且不消耗
   nonce（补回 .env 后原确认凭证仍可用）；底层抛 ``EnvWriteError("env_file_missing")``
   时兜底也是 409 而非 500。
3. 只读边界不影响其他写面：``config.yaml``（``yaml:`` 前缀）两段写仍 200；
   provider CRUD 两段写仍 200；provider 模式下 ``switch_active_model`` /
   ``reset_active_model`` 仍成功。
4. legacy（无 provider）``/model`` 在 .env 缺失时 fail-closed：
   ``SwitchResult.ok`` 为 False 且原因含 ``env_file_missing``，不创建 .env，
   不修改运行态模型。
5. symlink（含 broken symlink）继续 fail-closed：第二段 409 且 detail 含
   ``symlink``，链接与目标均不被改动。
6. ``GET /api/settings`` 区分 env / config.yaml 写面与生效时机：
   ``env_write.writable`` 为 False、item ``writable`` 反映当前可写性、``live``
   不变、``write_enabled`` 仍为 True，且 ``_settings_rev`` 对缺失 .env 不刷 warning。
7. 前端 JS（node 实测）：``settingRow`` 不把 ``live`` 当可写；``writeSetting``
   与 ``editKey`` 对 env 只读给出明确中文提示且不弹确认/编辑框；``renderSettings``
   展示 env 只读横幅；``renderModelView`` 保持 provider CRUD 面板可用。
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from plugins.qq_agent_adapter import config_write as cw
from plugins.qq_agent_adapter import model_switch, web
from tests.test_web_settings_write import TestSettingsWrite as _TestSettingsWrite
from tests.web_support import _clean_env as _clean_env

WRITE = f"{web.PREFIX}/api/settings/write"
PREVIEW = f"{web.PREFIX}/api/settings/preview"
PROVIDERS = f"{web.PREFIX}/api/settings/llm/providers"
SETTINGS = f"{web.PREFIX}/api/settings"


@pytest.fixture(autouse=True)
def _clean_diagnostics():
    from agentcore.diagnostics import clear

    clear()
    yield
    clear()


def _mount(monkeypatch, tmp_path):
    return _TestSettingsWrite()._mount_write(monkeypatch, tmp_path)


def _mount_yaml(monkeypatch, tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("agent:\n  max_iterations: 8  # 工具轮数\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_CONFIG", str(cfg))
    return cfg


class TestEnvFileReadonlyBoundary:
    @pytest.mark.parametrize("key", ["AGENT_VISION", "LLM_TEMPERATURE"])
    def test_missing_env_file_write_409_before_confirm_and_stale(
        self, monkeypatch, tmp_path, key
    ):
        """live=True 与 live=False 的 env 键都在发确认码前 409，不撞 stale_revision。"""
        c, envf = _mount(monkeypatch, tmp_path)
        envf.unlink()

        r = c.post(
            WRITE,
            json={
                "key": key,
                "value": "0.5" if key == "LLM_TEMPERATURE" else "true",
                "base_rev": "stale-rev-from-before",
            },
        )
        assert r.status_code == 409, (r.status_code, r.text)
        body = r.json()
        assert body["detail"] == "env_file_missing"
        assert body.get("reason") == "env_file_missing"
        assert body.get("read_only") is True
        message = body.get("message") or ""
        assert "挂载 .env" in message and "AGENT_ENV_FILE" in message
        assert "config.yaml" in message and "Provider" in message
        assert "env_file_missing" not in message
        assert "need_confirm" not in body and "confirm_token" not in body
        assert not envf.exists(), "拒写后绝不能顺手创建空 .env"

    def test_missing_env_file_precheck_before_context_guard_and_confirm_consume(
        self, monkeypatch, tmp_path
    ):
        """预检在 DATABASE_URL 连库护栏与确认码消费之前（伪造 token 也回 409）。"""
        c, envf = _mount(monkeypatch, tmp_path)
        envf.unlink()

        async def _forbidden_guard(*args, **kwargs):
            raise AssertionError("env 只读时不应执行上下文/连库护栏")

        monkeypatch.setattr(web, "_context_guard", _forbidden_guard)

        r_db = c.post(
            WRITE,
            json={
                "key": "DATABASE_URL",
                "value": "postgresql://user:pass@127.0.0.1:5499/testdb",
            },
        )
        assert r_db.status_code == 409
        assert r_db.json()["detail"] == "env_file_missing"

        # 带假的 confirm_token/nonce（若先走 _consume_confirm 会返回 400）：
        # 预检必须先命中，返回 409 且不烧 nonce、不探测 LLM。
        r_fake = c.post(
            WRITE,
            json={
                "key": "LLM_MODEL",
                "value": "some-model",
                "confirm_token": "bogus-token",
                "confirm_nonce": "bogus-nonce",
            },
        )
        assert r_fake.status_code == 409, r_fake.text
        assert r_fake.json()["detail"] == "env_file_missing"
        assert not envf.exists()

    def test_missing_env_file_preview_409(self, monkeypatch, tmp_path):
        c, envf = _mount(monkeypatch, tmp_path)
        envf.unlink()
        r = c.post(PREVIEW, json={"key": "AGENT_VISION", "value": "true"})
        assert r.status_code == 409 and r.json()["detail"] == "env_file_missing"

    def test_env_file_deleted_between_stages_keeps_nonce_and_409(
        self, monkeypatch, tmp_path
    ):
        """两段之间 .env 被删：第二段 409 env_file_missing 且不烧确认凭证。"""
        c, envf = _mount(monkeypatch, tmp_path)
        original = envf.read_text(encoding="utf-8")
        r1 = c.post(WRITE, json={"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        d1 = r1.json()

        async def _forbidden_probe(entry):
            raise AssertionError("env 文件已删除时不应再探测模型")

        monkeypatch.setattr(model_switch, "probe_failure_detail", _forbidden_probe)
        envf.unlink()

        body2 = {
            "key": "AGENT_VISION",
            "value": "true",
            "confirm_token": d1["confirm_token"],
            "confirm_nonce": d1["confirm_nonce"],
        }
        r2 = c.post(WRITE, json=body2)
        assert r2.status_code == 409, r2.text
        assert r2.json()["detail"] == "env_file_missing"
        assert not envf.exists()

        # 补回 .env 后原确认码仍可用：证明刚才的 409 预检没有烧掉 nonce
        envf.write_text(original, encoding="utf-8")
        monkeypatch.setattr(
            cw, "apply_runtime", lambda spec, normalized, file_text: "live"
        )
        r3 = c.post(WRITE, json=body2)
        assert r3.status_code == 200 and r3.json()["ok"] is True, r3.text

    def test_env_write_error_missing_fallback_is_409_not_500(
        self, monkeypatch, tmp_path
    ):
        """即使写盘函数自身抛 EnvWriteError('env_file_missing')，HTTP 也回 409。"""
        c, envf = _mount(monkeypatch, tmp_path)
        r1 = c.post(WRITE, json={"key": "AGENT_VISION", "value": "true"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        d1 = r1.json()

        def _raise_missing(spec, file_text):
            raise cw.EnvWriteError("env_file_missing")

        monkeypatch.setattr(web.cw, "write_env_key", _raise_missing)
        r2 = c.post(
            WRITE,
            json={
                "key": "AGENT_VISION",
                "value": "true",
                "confirm_token": d1["confirm_token"],
                "confirm_nonce": d1["confirm_nonce"],
            },
        )
        assert r2.status_code == 409, r2.text
        assert r2.json()["detail"] == "env_file_missing"

    def test_config_yaml_write_still_works_without_env_file(
        self, monkeypatch, tmp_path
    ):
        """无 .env 时 config.yaml 两段写正常落盘、热更新并保留注释，不创建 .env。"""
        cfg = _mount_yaml(monkeypatch, tmp_path)
        c, envf = _mount(monkeypatch, tmp_path)
        envf.unlink()
        engine = SimpleNamespace(max_iterations=8)
        monkeypatch.setattr(
            "nonebot.get_driver",
            lambda: SimpleNamespace(_agent_engine=engine),
        )

        r1 = c.post(WRITE, json={"key": "yaml:agent.max_iterations", "value": "10"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        d1 = r1.json()
        r2 = c.post(
            WRITE,
            json={
                "key": "yaml:agent.max_iterations",
                "value": "10",
                "confirm_token": d1["confirm_token"],
                "confirm_nonce": d1["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True, r2.text
        assert r2.json()["scope"] == "yaml"
        assert engine.max_iterations == 10
        text = cfg.read_text(encoding="utf-8")
        assert "max_iterations: 10" in text and "# 工具轮数" in text
        assert not envf.exists(), "写 config.yaml 不应顺带生成 .env"


class TestModelAndProviderSurfacesWithoutEnvFile:
    @pytest.mark.asyncio
    async def test_provider_crud_and_model_switch_work_without_env_file(
        self, monkeypatch, tmp_path
    ):
        """有 provider JSON、无 .env：Web provider CRUD 与 /model 切主/重置均可用。"""
        import importlib

        import agentcore.llm.client as lc
        from agentcore.llm import providers as store

        store.save(
            store.ProviderConfig(
                active="base",
                providers=[
                    store.Provider(
                        "base", "Base", "openai", "http://base", "m-base", "k-base"
                    ),
                    store.Provider(
                        "alt", "Alt", "openai", "http://alt", "m-alt", "k-alt"
                    ),
                ],
            )
        )
        client = lc.LLMClient(clock=lambda: 1000.0)
        assert client.has_providers() is True
        reg_mod = importlib.import_module("agentcore.skills.registry")
        monkeypatch.setattr(reg_mod, "get_shared_llm_client", lambda: client)
        monkeypatch.setattr(model_switch, "_client", lambda: client)

        async def _probe_ok(provider):
            return ""

        monkeypatch.setattr(model_switch, "provider_probe_detail", _probe_ok)

        c, envf = _mount(monkeypatch, tmp_path)
        envf.unlink()

        # 1) Web provider CRUD：save 两段确认
        new_p = {
            "name": "Extra",
            "protocol": "openai",
            "endpoint": "https://extra.example.com/v1",
            "model": "m-extra",
            "api_key": "k-extra",
        }
        s1 = c.post(PROVIDERS, json={"action": "save", "provider": new_p})
        assert s1.status_code == 200 and s1.json()["need_confirm"] is True, s1.text
        s2 = c.post(
            PROVIDERS,
            json={
                "action": "save",
                "provider": new_p,
                "confirm_token": s1.json()["confirm_token"],
                "confirm_nonce": s1.json()["confirm_nonce"],
            },
        )
        assert s2.status_code == 200 and s2.json()["ok"] is True, s2.text
        assert store.load().by_id("extra") is not None

        # 2) QQ /model（provider 分支）：切到 alt、再 reset 回 base
        r_sw = await model_switch.switch_active_model("alt", by_uid="u1")
        assert r_sw.ok is True, r_sw.message
        assert store.load().active == "alt"

        r_reset = await model_switch.reset_active_model(by_uid="u1")
        assert r_reset.ok is True, r_reset.message
        assert store.load().active == "base"

        # 3) provider JSON 0600 保持，.env 始终不存在
        assert store.restore_mode(store.providers_path()) == 0o600
        assert not envf.exists()

    @pytest.mark.asyncio
    async def test_legacy_model_switch_missing_env_fails_closed_without_side_effects(
        self, monkeypatch, tmp_path
    ):
        """legacy /model（无 provider）：.env 缺失时 ok=False、含明确原因、运行态不变。"""
        import agentcore.llm.client as lc

        monkeypatch.delenv("LLM_MODELS", raising=False)
        monkeypatch.setenv("LLM_MODEL", "m-old")
        for k in (
            "LLM_FALLBACK_BASE_URL",
            "LLM_FALLBACK_API_KEY",
            "LLM_FALLBACK_MODEL",
        ):
            monkeypatch.delenv(k, raising=False)
        cfg = lc._LLMCfg()
        monkeypatch.setattr(lc, "_CFG", cfg)
        client = lc.LLMClient(clock=lambda: 1000.0)
        assert client.has_providers() is False
        monkeypatch.setattr(model_switch, "_client", lambda: client)

        async def _probe_ok(entry):
            return ""

        monkeypatch.setattr(model_switch, "probe_failure_detail", _probe_ok)
        envf = tmp_path / ".env"
        monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
        monkeypatch.setenv("AGENT_WEB_BACKUP_DIR", str(tmp_path / "bk"))

        before = client.active_entry().model
        res = await model_switch.switch_active_model(
            "m-new@http://127.0.0.1:5999/v1", by_uid="u1"
        )
        assert res.ok is False
        assert "env_file_missing" in res.message
        assert not envf.exists(), "legacy /model 失败时不能创建 .env"
        assert client.active_entry().model == before, "落盘失败不能改运行态"


class TestSymlinkAndNormalEnvInvariants:
    def test_symlink_and_broken_symlink_still_fail_closed_409(
        self, monkeypatch, tmp_path, symlinks_supported
    ):
        """symlink（含指向不存在目标的 broken symlink）继续按 symlink 409 拒写。"""
        c, envf = _mount(monkeypatch, tmp_path)
        real = tmp_path / "real.env"
        real.write_text("AGENT_VISION=false\n", encoding="utf-8")

        for target in (real, tmp_path / "does-not-exist.env"):
            if envf.exists() or envf.is_symlink():
                envf.unlink()
            envf.symlink_to(target)
            r1 = c.post(WRITE, json={"key": "AGENT_VISION", "value": "true"})
            assert r1.status_code == 200
            r2 = c.post(
                WRITE,
                json={
                    "key": "AGENT_VISION",
                    "value": "true",
                    "confirm_token": r1.json()["confirm_token"],
                    "confirm_nonce": r1.json()["confirm_nonce"],
                },
            )
            assert r2.status_code == 409, r2.text
            assert "symlink" in r2.json()["detail"]
            assert envf.is_symlink(), "链接本体不得被替换"

        assert real.read_text(encoding="utf-8") == "AGENT_VISION=false\n"

    def test_existing_env_write_keeps_0600_and_backup(self, monkeypatch, tmp_path):
        """有 .env 时正常 env 写入（含 live=False 键）保持可写、0600 与备份。"""
        c, envf = _mount(monkeypatch, tmp_path)
        envf.chmod(0o600)
        r1 = c.post(WRITE, json={"key": "LLM_TEMPERATURE", "value": "0.3"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        d1 = r1.json()
        assert d1["effective"] == "boot", "live=False 只影响生效时机，不妨碍写入"
        r2 = c.post(
            WRITE,
            json={
                "key": "LLM_TEMPERATURE",
                "value": "0.3",
                "confirm_token": d1["confirm_token"],
                "confirm_nonce": d1["confirm_nonce"],
            },
        )
        assert r2.status_code == 200 and r2.json()["ok"] is True, r2.text
        assert (envf.stat().st_mode & 0o777) == 0o600
        assert "LLM_TEMPERATURE=0.3" in envf.read_text(encoding="utf-8")


class TestSettingsPayloadReadonlyState:
    def test_settings_payload_distinguishes_surfaces_and_is_quiet(
        self, monkeypatch, tmp_path, caplog
    ):
        _mount_yaml(monkeypatch, tmp_path)
        c, envf = _mount(monkeypatch, tmp_path)
        envf.unlink()

        with caplog.at_level(logging.WARNING, logger=web.logger.name):
            r = c.get(SETTINGS)
        assert r.status_code == 200
        d = r.json()
        assert d["write_enabled"] is True, (
            "无 .env 不得关掉 config.yaml / provider 写面"
        )
        env_block = d.get("env_write")
        assert env_block is not None and env_block["writable"] is False
        assert env_block["reason"] == "env_file_missing"
        assert d["settings"]["env_writable"] is False

        env_items = {i["key"]: i for g in d["settings"]["groups"] for i in g["items"]}
        assert env_items["AGENT_VISION"]["live"] is True
        assert env_items["AGENT_VISION"]["writable"] is False
        assert env_items["LLM_TEMPERATURE"]["live"] is False
        assert env_items["LLM_TEMPERATURE"]["writable"] is False

        yaml_items = {i["key"]: i for g in d["config"]["groups"] for i in g["items"]}
        assert d["config"]["error"] is None
        assert yaml_items["yaml:agent.max_iterations"]["writable"] is True

        assert not [
            rec
            for rec in caplog.records
            if "settings rev 计算失败" in rec.getMessage()
            and "（yaml:" not in rec.getMessage()
        ], "缺失 .env 是已知只读模式，不应每个 env 键刷一条 warning"

    def test_settings_payload_writable_flags_with_env_present(
        self, monkeypatch, tmp_path
    ):
        c, _envf = _mount(monkeypatch, tmp_path)
        d = c.get(SETTINGS).json()
        assert d["env_write"]["writable"] is True and d["env_write"]["reason"] is None
        env_items = {i["key"]: i for g in d["settings"]["groups"] for i in g["items"]}
        assert env_items["LLM_TEMPERATURE"]["writable"] is True
        assert env_items["LLM_TEMPERATURE"]["live"] is False

    def test_unreadable_missing_env_rev_is_unknown(self, monkeypatch, tmp_path):
        monkeypatch.setenv("AGENT_ENV_FILE", str(tmp_path / "missing" / ".env"))
        assert web._settings_rev("AGENT_VISION") == "unknown"


# ---------------------------------------------------------------------------
# 前端 JS：node 执行真实页面脚本片段，验证 live / writable / env 只读分离
# ---------------------------------------------------------------------------

_NODE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const pageJs = fs.readFileSync(process.argv[2], "utf8");

function sliceFn(name, isAsync) {
  const sig = (isAsync ? "async function " : "function ") + name + "(";
  const start = pageJs.indexOf(sig);
  if (start < 0) throw new Error("function not found: " + name);
  const open = pageJs.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < pageJs.length; i++) {
    if (pageJs[i] === "{") depth++;
    else if (pageJs[i] === "}") {
      depth--;
      if (depth === 0) return pageJs.slice(start, i + 1);
    }
  }
  throw new Error("unclosed function: " + name);
}

globalThis.esc = s => String(s).replace(/[&<>"']/g, c => (
  {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]
));
globalThis.chip = (t, kind) => '<span class="chip ' + (kind || "") + '">' + t + "</span>";
globalThis.mono = s => "<span>" + globalThis.esc(s) + "</span>";
globalThis.num = n => String(n);
globalThis.row = (k, v) => "<div>" + k + ":" + v + "</div>";
globalThis.boolRow = (k, v) => "<div>" + k + ":" + v + "</div>";
globalThis.panel = (a, b, inner) => "<div class='panel'>" + inner + "</div>";
globalThis.secHead = () => "";
globalThis.PENDING_BOOT = new Set();
globalThis.SETTINGS_INDEX = new Map();
globalThis.indexSettings = () => {};
globalThis.initClusters = () => {};
globalThis.bindSettingRowActions = () => {};
globalThis.load = () => {};
globalThis.closeModal = () => {};
globalThis.field = () => "";
globalThis.settingEditor = () => "";
globalThis.readSettingValue = () => "";
globalThis.providerPanel = () => "<div id='provider-crud-ok'></div>";
globalThis.searchProviderPanel = () => "";

const toasts = [];
const modals = [];
const confirms = [];
globalThis.toast = (m, kind) => toasts.push(String(m));
globalThis.openModal = (...a) => modals.push(a);
globalThis.confirmDialog = async (...a) => { confirms.push(a); return true; };

const els = { modelView: { innerHTML: "" }, settingsView: { innerHTML: "" } };
globalThis.document = {
  getElementById: id => els[id] || null,
  querySelector: () => null,
};

let doPostImpl = async () => ({ status: 500, data: {} });
globalThis.doPost = async (url, body) => doPostImpl(url, body);

const fns = [
  sliceFn("fmtSetting", false),
  sliceFn("settingRow", false),
  sliceFn("writeFailureText", false),
  sliceFn("writeSetting", true),
  sliceFn("editKey", false),
  sliceFn("renderModelView", false),
  sliceFn("renderSettings", false),
].join("\n");
vm.runInThisContext(fns);

function assert(cond, msg) {
  if (!cond) { console.error("ASSERT FAILED: " + msg); process.exit(1); }
}

(async () => {
  // 1) live=False 但可写的 env 键：仍显示编辑按钮，徽标表达生效时机而非“可写”
  const bootWritable = settingRow(
    { key: "LLM_TEMPERATURE", label: "温度", live: false, writable: true, scope: "env", value: "0.7" },
    { enabled: true }
  );
  assert(bootWritable.includes('data-setting-key="LLM_TEMPERATURE"'), "live=False 可写项必须有编辑入口");
  assert(bootWritable.includes("重启生效"), "live=False 必须标注重启生效");
  assert(!bootWritable.includes(">可写<"), "徽标不得再把 live 混写成可写");

  // 2) live=True 但无 .env 只读的 env 键：无编辑按钮，明确只读提示
  const liveReadonly = settingRow(
    { key: "AGENT_VISION", label: "视觉", live: true, writable: false, scope: "env", value: true },
    { enabled: true }
  );
  assert(!liveReadonly.includes("data-setting-key="), "只读 env 项不能给可点编辑按钮");
  assert(liveReadonly.includes("只读"), "只读 env 项必须标只读原因");
  assert(liveReadonly.includes("挂载 .env") && liveReadonly.includes("AGENT_ENV_FILE"),
    "只读 env 行内提示需给出挂载 .env 或 AGENT_ENV_FILE 的修复指引");

  // 3) 同一无 .env 场景下 config.yaml 项仍可写
  const yamlWritable = settingRow(
    { key: "yaml:agent.max_iterations", label: "步数", live: true, writable: true, scope: "yaml", value: 8 },
    { enabled: true }
  );
  assert(yamlWritable.includes('data-setting-key="yaml:agent.max_iterations"'), "yaml 写面不得被 env 只读连带禁用");

  // 4) 簇关闭保持原状
  const lockedRow = settingRow(
    { key: "AGENT_VISION", live: true, writable: true, scope: "env" },
    { enabled: false, gate_key: "AGENT_GATE" }
  );
  assert(lockedRow.includes("簇已关闭") && lockedRow.includes("is-locked"), "簇关闭态保持");

  // 5) writeSetting 收到 409 env_file_missing：不弹确认框，toast 中文说明而非裸码
  doPostImpl = async () => ({ status: 409, data: { detail: "env_file_missing", reason: "env_file_missing" } });
  const wRes = await writeSetting("AGENT_VISION", "true", "r1");
  assert(wRes === false, "409 写入必须返回 false");
  assert(confirms.length === 0, "env 只读不得弹确认框");
  assert(toasts.length === 1 && toasts[0].includes(".env") && toasts[0].includes("只读"),
    "toast 需说明无 .env 只读，实际: " + JSON.stringify(toasts));
  assert(toasts[0].includes("挂载 .env") && toasts[0].includes("AGENT_ENV_FILE"),
    "toast 需给出挂载 .env 或 AGENT_ENV_FILE 的修复指引: " + toasts[0]);
  assert(toasts[0].includes("config.yaml") && toasts[0].includes("Provider"),
    "toast 需说明 config.yaml 与 Provider 写面不受影响: " + toasts[0]);
  assert(!toasts[0].includes("env_file_missing"), "toast 不得暴露裸错误码: " + toasts[0]);

  // 6) writeSetting 正常两段确认链路不回归
  toasts.length = 0;
  let call = 0;
  doPostImpl = async () => {
    call += 1;
    if (call === 1) {
      return { status: 200, data: { need_confirm: true, confirm_token: "tok", confirm_nonce: "non", effective: "live", old: "false", new: "true" } };
    }
    return { status: 200, data: { ok: true, effective: "live" } };
  };
  const okWrite = await writeSetting("AGENT_VISION", "true", "");
  assert(okWrite === true && confirms.length === 1, "正常两段写必须照常确认并返回 true");

  // 7) editKey 对只读 env 项不打开编辑框
  SETTINGS_INDEX.set("AGENT_VISION", { key: "AGENT_VISION", live: true, writable: false, scope: "env" });
  editKey("AGENT_VISION");
  assert(modals.length === 0, "只读 env 项不得打开编辑弹窗");
  assert(toasts.some(t => t.includes(".env") && t.includes("只读") && t.includes("AGENT_ENV_FILE")),
    "editKey 需给出只读原因与操作指引");

  // 8) renderModelView：无 .env 时 provider CRUD 保持可用，Embedding（env 写面）标只读
  renderModelView({
    write_enabled: true,
    env_write: { writable: false, reason: "env_file_missing" },
    llm: { providers: [] },
    model_config: {},
  });
  assert(els.modelView.innerHTML.includes("provider-crud-ok"), "Provider CRUD 面板必须保留");
  assert(!els.modelView.innerHTML.includes('onclick="embeddingEdit()"'), "无 .env 时 Embedding 编辑入口不应直接可点");
  assert(els.modelView.innerHTML.includes("AGENT_ENV_FILE"), "Embedding 只读提示需给出 AGENT_ENV_FILE 恢复指引");
  renderModelView({
    write_enabled: true,
    env_write: { writable: true, reason: null },
    llm: { providers: [] },
    model_config: {},
  });
  assert(els.modelView.innerHTML.includes('onclick="embeddingEdit()"'), "有 .env 时 Embedding 编辑入口保持");

  // 9) renderSettings：S3 顶部给出 env 只读横幅
  renderSettings({
    write_enabled: true,
    env_write: { writable: false, reason: "env_file_missing" },
    settings: { total: 1, secret_count: 0 },
  });
  assert(els.settingsView.innerHTML.includes("环境变量") && els.settingsView.innerHTML.includes("只读"),
    "设置页 S3 需展示无 .env 环境变量只读横幅");
  assert(els.settingsView.innerHTML.includes("挂载 .env") && els.settingsView.innerHTML.includes("AGENT_ENV_FILE"),
    "横幅需给出挂载 .env 或 AGENT_ENV_FILE 的修复指引");
  assert(els.settingsView.innerHTML.includes("config.yaml") && els.settingsView.innerHTML.includes("Provider"),
    "横幅需说明 config.yaml 与 Provider 写面仍可用");
  assert(!els.settingsView.innerHTML.includes("env_file_missing"),
    "横幅不得暴露内部错误码");

  console.log("JS env readonly assertions OK");
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_frontend_js_env_readonly_behavior(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用")
    scripts = re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)
    assert scripts
    js_file = tmp_path / "page.js"
    js_file.write_text(scripts[-1], encoding="utf-8")

    chk = subprocess.run(
        [node, "--check", str(js_file)], capture_output=True, text=True
    )
    assert chk.returncode == 0, chk.stderr

    harness_file = tmp_path / "harness.js"
    harness_file.write_text(_NODE_HARNESS, encoding="utf-8")
    r = subprocess.run(
        [node, str(harness_file), str(js_file)], capture_output=True, text=True
    )
    assert r.returncode == 0, f"stdout={r.stdout}\nstderr={r.stderr}"


def test_write_env_key_direct_missing_still_raises_env_write_error(
    monkeypatch, tmp_path
):
    """底层契约不变：直接调 write_env_key 写缺失文件抛 EnvWriteError('env_file_missing')。"""
    monkeypatch.setenv("AGENT_ENV_FILE", str(tmp_path / ".env"))
    spec = cw.WRITABLE["AGENT_VISION"]
    with pytest.raises(cw.EnvWriteError, match="env_file_missing"):
        cw.write_env_key(spec, "true")
    assert not (tmp_path / ".env").exists()


def test_settings_rev_unchanged_contract_with_present_env(monkeypatch, tmp_path):
    envf = tmp_path / ".env"
    envf.write_text("AGENT_VISION=false\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_ENV_FILE", str(envf))
    rev = web._settings_rev("AGENT_VISION")
    assert rev and rev != "unknown"
