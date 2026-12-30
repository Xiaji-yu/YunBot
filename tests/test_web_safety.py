"""Web 面板全文复核的安全边界。公共脚手架见 ``tests/web_support.py``。"""

import re

import pytest

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env


class TestFullReviewWebSafety:
    """REVIEW-full-4aa677a：H8/L24/L25/L28 的配置与 JS 回归。"""

    def test_setting_descriptions_match_implementation(self):
        from plugins.qq_agent_adapter.settings_spec import ENV_SPECS

        specs = {s.key: s for s in ENV_SPECS}
        assert specs["AGENT_WEB_WRITE"].kind == "bool"
        assert "AGENT_WEB_ALLOW_CIDRS" in specs["AGENT_WEB_WRITE"].description
        assert "superuser 豁免" in specs["BLOCKED_USERS"].description
        assert "不拉黑" in specs["BLOCKED_USERS"].description
        assert specs["AGENT_NUDGE_CONFIG"].writable is True
        assert specs["AGENT_BUDGET_DIR"].writable is True
        assert "结构路径" in specs["AGENT_BUDGET_DIR"].description
        assert specs["AGENT_WEB_TRUSTED_PROXIES"].writable is True
        assert "回环始终可信" in specs["AGENT_WEB_TRUSTED_PROXIES"].description

    @pytest.mark.parametrize("raw", ["0", "false", "no", "off"])
    def test_backup_enabled_uses_boolenv(self, monkeypatch, raw):
        monkeypatch.setenv("AGENT_BACKUP_ENABLED", raw)
        assert web._backup_settings()["enabled"] is False

    def test_backup_enabled_invalid_string_warns(self, monkeypatch, caplog):
        from agentcore import boolenv

        monkeypatch.setattr(boolenv, "_warned", set())
        monkeypatch.setenv("AGENT_BACKUP_ENABLED", "disabled")
        assert web._backup_settings()["enabled"] is True
        assert "AGENT_BACKUP_ENABLED" in caplog.text and "不是布尔值" in caplog.text

    def test_backup_js_uses_data_attributes_not_inline_handlers(self, tmp_path):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用")
        js = re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1]
        esc = js[js.index("function esc(") : js.index("function num(")]
        acts = js[
            js.index("function rowActsMenu(") : js.index("function closeRowActs(")
        ]
        render = js[
            js.index("function renderBackup(") : js.index(
                '(function () {\n  const view = document.getElementById("backupView")'
            )
        ]
        script = r"""
const vm = require("vm");
const code = require("fs").readFileSync(0, "utf8");
const el = { innerHTML: "" };
const ctx = {
  document: { getElementById: () => el },
  chip: t => t, secHead: () => "", panel: (_l, _n, i) => i,
  row: (_k, v) => v, fmtTime: () => "", fmtBytes: () => "", num: () => "",
};
vm.createContext(ctx);
vm.runInContext(code, ctx);
const payload = "yunbot-a');globalThis.__xss=1;//.gz";
ctx.renderBackup({ items: [{ name: payload, mtime: 0, kind: "pg_dump", bytes: 1, has_sha256: true }], write_enabled: true });
if (/onclick="backup(?:Verify|Download|Delete)/.test(el.innerHTML)) throw new Error("backup filename still enters inline handler");
if (el.innerHTML.includes(payload)) throw new Error("backup filename was not escaped");
if (!el.innerHTML.includes("data-backup-action=")) throw new Error("missing delegated action");
"""
        r = subprocess.run(
            [node, "-e", script],
            input=esc + acts + render,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stderr

    def test_setting_and_provider_actions_use_escaped_data_attributes(self):
        """G5：动态 ID 只进转义后的 data 属性，点击由容器委托分发。"""
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用")
        js = re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1]

        def fn(name):
            start = js.index(f"function {name}(")
            following = re.search(r"\n(?:async )?function ", js[start + 1 :])
            end = start + 1 + following.start() if following else len(js)
            return js[start:end]

        code = "\n".join(
            fn(name)
            for name in (
                "esc",
                "chip",
                "row",
                "fmtSetting",
                "settingRow",
                "clusterBody",
                "bindSettingRowActions",
                "rowActsMenu",
                "providerList",
                "providerPanel",
                "bindProviderPanelActions",
                "searchProviderPanel",
            )
        )
        script = r"""
const vm = require("vm");
const code = require("fs").readFileSync(0, "utf8");
const views = {};
for (const id of ["clusterPanel", "ttsConfigPanel", "modelView"]) {
  views[id] = {
    listeners: {},
    addEventListener(type, cb) { this.listeners[type] = cb; },
    contains() { return true; },
  };
}
const ctx = { document: { getElementById: id => views[id] || null } };
vm.createContext(ctx);
vm.runInContext(code, ctx);
ctx.bindSettingRowActions("clusterPanel");
ctx.bindSettingRowActions("ttsConfigPanel");
ctx.bindProviderPanelActions();
const payload = "p'" + String.fromCharCode(34) + "><img src=x onerror=globalThis.__xss=1>&";
const settingHtml = ctx.settingRow({ key: payload, label: "L", description: "", value: "v", default: "", writable: true, live: true }, null);
const providerHtml = ctx.providerPanel({ llm: { active_id: "", providers: [{ id: payload, name: "N", protocol: "openai", endpoint: "", model: "m", key_set: false, enabled: true }] } });
const searchHtml = ctx.searchProviderPanel({ model_config: { search: { providers: [{ id: payload, name: "S", format: "bocha", endpoint: "", key_set: false, enabled: true }] } } });
for (const [name, html] of [["setting", settingHtml], ["provider", providerHtml], ["search", searchHtml]]) {
  if (html.includes(payload)) throw new Error(name + " raw id entered HTML");
  if (html.includes("onclick=")) throw new Error(name + " still uses inline handler");
  if (html.includes("<img")) throw new Error(name + " escaped id became an attribute");
}
if (!settingHtml.includes("data-setting-key=")) throw new Error("missing setting data attribute");
const ttsCluster = { id: "tts", gate_key: "AGENT_TTS_ENABLED", enabled: true, items: [
  { key: "AGENT_TTS_ENABLED", label: "启用", description: "", value: "0", default: "0", writable: true, live: false },
  { key: "AGENT_TTS_MAX_CHARS", label: "字数上限", description: "", value: "300", default: "300", writable: true, live: true },
] };
const settingsTts = ctx.clusterBody(ttsCluster, true);
const dedicatedTts = ctx.clusterBody(ttsCluster, false);
if (!settingsTts.includes("前往语音") || settingsTts.includes("data-setting-key=")) throw new Error("settings TTS cluster must only link to dedicated view");
if (!dedicatedTts.includes("data-setting-key=")) throw new Error("dedicated TTS view must render editable schema rows");
if (!providerHtml.includes("data-provider-action=") || !providerHtml.includes("data-pid=")) throw new Error("missing provider data attributes");
if (!searchHtml.includes("data-search-action=") || !searchHtml.includes("data-pid=")) throw new Error("missing search data attributes");
const calls = [];
ctx.editKey = id => calls.push(["setting", id]);
ctx.providerTest = (_ev, id) => calls.push(["provider-test", id]);
ctx.providerEdit = id => calls.push(["provider-edit", id]);
ctx.providerAct = (_ev, action, id) => calls.push(["provider-act", action, id]);
ctx.providerMove = (id, dir) => calls.push(["provider-move", id, dir]);
ctx.searchProviderTest = (_ev, id) => calls.push(["search-test", id]);
ctx.searchProviderEdit = id => calls.push(["search-edit", id]);
ctx.searchProviderAct = (_ev, action, id) => calls.push(["search-act", action, id]);
ctx.searchProviderMove = (id, dir) => calls.push(["search-move", id, dir]);
function click(view, attrs) {
  const btn = { getAttribute: name => Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null };
  views[view].listeners.click({ target: { closest: () => btn } });
}
click("clusterPanel", { "data-setting-key": payload });
click("ttsConfigPanel", { "data-setting-key": payload });
click("modelView", { "data-provider-action": "test", "data-pid": payload });
click("modelView", { "data-provider-action": "edit", "data-pid": payload });
click("modelView", { "data-provider-action": "move", "data-pid": payload, "data-dir": "-1" });
click("modelView", { "data-provider-action": "set_active", "data-pid": payload });
click("modelView", { "data-provider-action": "delete", "data-pid": payload });
click("modelView", { "data-provider-action": "edit" });
click("modelView", { "data-search-action": "test", "data-pid": payload });
click("modelView", { "data-search-action": "edit", "data-pid": payload });
click("modelView", { "data-search-action": "move", "data-pid": payload, "data-dir": "1" });
click("modelView", { "data-search-action": "delete", "data-pid": payload });
click("modelView", { "data-search-action": "edit" });
const expected = [
  ["setting", payload], ["setting", payload],
  ["provider-test", payload], ["provider-edit", payload],
  ["provider-move", payload, -1], ["provider-act", "set_active", payload],
  ["provider-act", "delete", payload], ["provider-edit", ""],
  ["search-test", payload], ["search-edit", payload],
  ["search-move", payload, 1], ["search-act", "delete", payload],
  ["search-edit", ""],
];
if (JSON.stringify(calls) !== JSON.stringify(expected)) throw new Error("delegated actions mismatch: " + JSON.stringify(calls));
"""
        r = subprocess.run(
            [node, "-e", script], input=code, capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr

    def test_logout_waits_for_server_and_keeps_session_on_failure(self, tmp_path):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用")
        js = re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1]
        logout = js[js.index("async function logout(") : js.index("// 支持 #token")]
        script = r"""
const vm = require("vm");
const code = require("fs").readFileSync(0, "utf8");
let cleared = false;
const el = () => ({ value: "", type: "", hidden: false, disabled: false,
  focus() {}, select() {}, classList: { remove() {} } });
const ctx = {
  document: { getElementById: () => el() },
  sessionStorage: { removeItem: () => { cleared = true; } },
  tok: () => "sid", KEY: "k", setView() {}, gateErr() {}, toast() {},
};
vm.createContext(ctx);
vm.runInContext(code, ctx);
(async () => {
  let resolveFetch;
  ctx.fetch = () => new Promise(resolve => { resolveFetch = resolve; });
  const pending = ctx.logout();
  if (cleared) throw new Error("logout cleared session before server revocation");
  resolveFetch({ ok: true });
  await pending;
  if (!cleared) throw new Error("successful logout did not clear session");
  cleared = false;
  ctx.fetch = async () => ({ ok: false, status: 500 });
  await ctx.logout();
  if (cleared) throw new Error("failed server revocation silently logged out locally");
})().catch(e => { console.error(e); process.exit(1); });
"""
        r = subprocess.run(
            [node, "-e", script], input=logout, capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr
