"""旧版 /agent-web/：主题切换共享键与修改密码入口/弹层契约。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from plugins.qq_agent_adapter import web


def test_legacy_page_exposes_theme_switch_and_password_entry():
    page = web._PAGE
    assert page.count('data-theme-set="blueprint"') == 3
    assert page.count('data-theme-set="classic"') == 3
    assert 'id="pwdModal"' in page
    assert 'id="pwdBtn"' in page
    assert 'id="pwdCur"' in page and 'id="pwdNew"' in page
    assert 'id="pwdConfirm"' in page
    assert 'onclick="openPasswordModal()"' in page
    assert 'onsubmit="return savePassword(event)"' in page
    assert "本机 data/state" in page and "不随更新覆盖" in page
    assert "访问密码" in page and "访问 token" not in page
    assert 'localStorage.getItem("yunbot_ui_theme")' in page


def test_legacy_theme_toggle_persists_and_syncs_storage_events():
    node = shutil.which("node")
    if not node:
        return
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const page = require("fs").readFileSync(0, "utf8");
const scripts = Array.from(page.matchAll(/<script>([\s\S]*?)<\/script>/g));
const js = scripts.at(-1)[1];
const start = js.indexOf("const THEME_KEY");
const end = js.indexOf("/* 修改密码 / 首次登录强制改密 */");
const segment = js.slice(start, end);
const buttons = [
  { attrs: { "data-theme-set": "blueprint" }, setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; } },
  { attrs: { "data-theme-set": "classic" }, setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; } },
];
const store = {};
const listeners = {};
const document = {
  documentElement: { dataset: {} },
  querySelectorAll: () => buttons,
};
const localStorage = {
  getItem: (key) => (key in store ? store[key] : null),
  setItem: (key, value) => { store[key] = String(value); },
};
const window = {
  addEventListener: (name, fn) => { listeners[name] = fn; },
};
const ctx = vm.createContext({ document, localStorage, window, console });
vm.runInContext(segment, ctx);
assert.equal(document.documentElement.dataset.theme, "blueprint");
assert.equal(buttons[0].attrs["aria-pressed"], "true");
assert.equal(buttons[1].attrs["aria-pressed"], "false");

ctx.setTheme("classic");
assert.equal(document.documentElement.dataset.theme, "classic");
assert.equal(store["yunbot_ui_theme"], "classic");
assert.equal(buttons[0].attrs["aria-pressed"], "false");
assert.equal(buttons[1].attrs["aria-pressed"], "true");

listeners.storage({ key: "yunbot_ui_theme", newValue: "blueprint" });
assert.equal(document.documentElement.dataset.theme, "blueprint");
assert.equal(store["yunbot_ui_theme"], "classic", "storage 事件只应用不反向写回");
assert.equal(buttons[0].attrs["aria-pressed"], "true");
"""
    result = subprocess.run(
        [node, "-e", script], input=web._PAGE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr


def test_legacy_password_modal_survives_polling_and_stale_responses():
    """强制改密弹窗打开期间，5s 轮询/延迟响应不得清空输入或夺走焦点。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用")
    script = Path(__file__).with_name("web_password_poll_dom_test.js")
    result = subprocess.run(
        [node, str(script)], input=web._PAGE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout, result.stdout
