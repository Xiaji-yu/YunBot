"""旧版 /agent-web/：新版 /agent-beta/ 可见入口与页面进入子元素上浮动画契约。"""

from __future__ import annotations

import re
import shutil
import subprocess

from plugins.qq_agent_adapter import web


def _css() -> str:
    return re.search(r"<style>(.*?)</style>", web._PAGE, re.DOTALL).group(1)


def _js() -> str:
    return re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1]


def test_legacy_gate_and_header_expose_visible_beta_entry():
    page = web._PAGE
    # 登录前：gate 底部行内链接直接指向 /agent-beta/，必须可见（不带 hidden）
    gate_start = page.index('<div id="login" class="gate">')
    gate_end = page.index("<!-- 修改密码 / 首次登录强制改密", gate_start)
    gate_html = page[gate_start:gate_end]
    gate_link = re.search(
        r'<a\b[^>]*href="/agent-beta/"[^>]*>([\s\S]*?)</a>', gate_html
    )
    assert gate_link, "登录门必须提供指向 /agent-beta/ 的链接"
    assert "hidden" not in gate_link.group(0), "登录门的新版入口不能藏在 hidden 里"
    assert "新版" in gate_link.group(1)

    # 登录后：页头紧凑入口，初始随登录态隐藏，成功登录后由 JS 显示
    header_start = page.index('<header class="hdr">')
    header_end = page.index("</header>", header_start)
    header = page[header_start:header_end]
    tag = re.search(r'<a\b[^>]*id="betaLink"[^>]*>', header)
    assert tag, "页头缺少新版入口 #betaLink"
    assert 'href="/agent-beta/"' in tag.group(0)
    assert 'class="hdr__beta"' in tag.group(0)
    assert "hidden" in tag.group(0)
    assert ">新版</a>" in header
    assert 'document.getElementById("betaLink").hidden = false;' in page
    assert page.count('document.getElementById("betaLink").hidden = true;') >= 4


def test_legacy_beta_entries_are_touch_sized_and_narrow_header_fits():
    css = _css()
    assert re.search(
        r"\.hdr__beta\{[^}]*height:44px[^}]*min-width:44px", css, re.DOTALL
    )
    assert re.search(r"\.gate__row \.gate__beta\{[^}]*min-height:44px", css, re.DOTALL)
    # 窄屏收紧页头占位，≤360 隐藏装饰菱形，给“新版/修改密码/退出”留出空间
    assert ".hdr__beta{padding:0 8px;font-size:10.5px}" in css
    assert ".hdr__mark{display:none}" in css


def test_legacy_view_enter_staggered_rise_and_reduced_motion():
    css = _css()
    js = _js()
    kf = re.search(r"@keyframes view-rise\{(.*?)\}\s*\n", css, re.DOTALL)
    assert kf, "缺少子元素上浮归位关键帧 view-rise"
    assert "from{opacity:0;transform:translateY(16px)}" in kf.group(1)
    assert "to{opacity:1;transform:translateY(0)}" in kf.group(1)
    rule = re.search(r"\.view--enter \[data-enter-item\]\{([^}]*)\}", css)
    assert rule, "子元素动画只应在 .view--enter 容器内生效"
    assert "animation:view-rise .34s var(--ease) both" in rule.group(1)
    assert "animation-delay:calc(var(--enter-i,0) * 45ms)" in rule.group(1)
    assert "const ENTER_STAGGER_MS = 45;" in js
    assert "const ENTER_MAX_INDEX = 8;" in js
    assert "const ENTER_DURATION_MS = 340;" in js
    # 总时长封顶：0.34s + 8 * 0.045s <= 0.8s；清理定时器 <= 0.8s
    assert "ENTER_DURATION_MS + maxIdx * ENTER_STAGGER_MS + 30" in js
    # 减弱动态：清掉延迟与动画，并保证不透明度/位移回到可见静态态
    reduced = css[css.rindex("@media (prefers-reduced-motion:reduce){") :]
    assert "animation-delay:0s!important" in reduced
    assert (
        ".view--enter [data-enter-item]{animation:none!important;opacity:1!important;transform:none!important}"
        in reduced
    )
    assert 'matchMedia("(prefers-reduced-motion: reduce)")' in js


def test_legacy_setview_staggers_items_and_cleans_old_state():
    node = shutil.which("node")
    if not node:
        return
    js = _js()
    start = js.index('let view = "overview";')
    end = js.index("// 在途互斥", start)
    segment = js[start:end]
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const segment = require("fs").readFileSync(0, "utf8");

function makeStyle() {
  const props = new Map();
  return {
    setProperty(k, v) { props.set(k, String(v)); },
    removeProperty(k) { props.delete(k); },
    getPropertyValue(k) { return props.has(k) ? props.get(k) : ""; },
  };
}
function makeEl(id) {
  const attrs = new Map();
  const classes = new Set();
  const el = {
    id, hidden: false, offsetWidth: 0, children: [], style: makeStyle(),
    _classes: classes, _attrs: attrs,
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, on) {
        if (on === undefined) on = !classes.has(c);
        if (on) classes.add(c); else classes.delete(c);
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children) {
          if (sel === "[data-enter-item]" && c.hasAttribute("data-enter-item")) out.push(c);
          walk(c);
        }
      };
      walk(el);
      return out;
    },
    scrollIntoView() {},
  };
  return el;
}

const tabs = ["Overview", "Settings", "Model", "Tts", "Mcp", "Persona",
  "Memory", "Backup", "Stats", "Nudge", "Cron", "Logs"];
const panes = ["overviewView", "settingsView", "modelView", "ttsView", "mcpView",
  "personaView", "memoryView", "backupView", "statsView", "nudgeView", "cronView", "logsView"];
const els = {};
for (const t of tabs) els["tab" + t] = makeEl("tab" + t);
for (const p of panes) { els[p] = makeEl(p); els[p].hidden = p !== "overviewView"; }

const timers = [];
const cleared = [];
let reduced = false;
const document = {
  querySelector() { return null; },
  getElementById(id) { return els[id] || null; },
};
const ctx = {
  document,
  window: { matchMedia: () => ({ matches: reduced }) },
  setTimeout(fn, ms) { timers.push({ fn, ms, id: timers.length + 101 }); return timers.length + 100; },
  clearTimeout(id) { cleared.push(id); },
  closeRowActs() {},
  load() {},
  logState: { dirty: false },
  nebState: { dirty: false, force: false },
};
vm.createContext(ctx);
vm.runInContext(segment, ctx);

// 预置旧状态：overview 与 settings 都有上一轮 class / 延迟 / 定时器残留
const oldOverview = makeEl("old-overview");
oldOverview.setAttribute("data-enter-item", "");
oldOverview.style.setProperty("--enter-i", "5");
els.overviewView.children = [oldOverview];
els.overviewView.classList.add("view--enter");
els.overviewView._enterTimer = 88;

const settingsChildren = [];
for (let i = 0; i < 4; i++) {
  const c = makeEl("setting-" + i);
  settingsChildren.push(c);
}
settingsChildren[1].setAttribute("data-enter-item", "");
settingsChildren[1].style.setProperty("--enter-i", "99");
els.settingsView.children = settingsChildren;
els.settingsView.classList.add("view--enter");
els.settingsView._enterTimer = 77;

ctx.setView("settings");

assert.equal(els.overviewView.hidden, true);
assert.equal(els.settingsView.hidden, false);
// 隐藏视图的旧动画状态已清理
assert.equal(els.overviewView.classList.contains("view--enter"), false);
assert.equal(oldOverview.hasAttribute("data-enter-item"), false);
assert.equal(oldOverview.style.getPropertyValue("--enter-i"), "");
assert.ok(cleared.includes(88), "隐藏视图旧定时器应被清除");
assert.ok(cleared.includes(77), "目标视图旧定时器应被清除");
// 目标视图子元素按递增索引依次上浮，旧延迟被重置
assert.equal(els.settingsView.classList.contains("view--enter"), true);
for (let i = 0; i < 4; i++) {
  assert.equal(settingsChildren[i].hasAttribute("data-enter-item"), true);
  assert.equal(settingsChildren[i].style.getPropertyValue("--enter-i"), String(i));
}
const viewTimer = timers.at(-1);
assert.ok(viewTimer && viewTimer.ms > 0 && viewTimer.ms <= 800, "总时长应 <= 0.8s");
// 动画结束后清理 class 与子元素标记
viewTimer.fn();
assert.equal(els.settingsView.classList.contains("view--enter"), false);
for (const c of settingsChildren) {
  assert.equal(c.hasAttribute("data-enter-item"), false);
  assert.equal(c.style.getPropertyValue("--enter-i"), "");
}

// prefers-reduced-motion: reduce：不播放、不加动画 class、不隐藏/延迟内容
reduced = true;
const logsChildren = [makeEl("log-a"), makeEl("log-b")];
els.logsView.children = logsChildren;
const timersBefore = timers.length;
ctx.setView("logs");
assert.equal(els.logsView.hidden, false);
assert.equal(els.logsView.classList.contains("view--enter"), false);
assert.equal(timers.length, timersBefore, "reduced-motion 不应启动动画定时器");
for (const c of logsChildren) {
  assert.equal(c.hasAttribute("data-enter-item"), false);
  assert.equal(c.style.getPropertyValue("--enter-i"), "");
}
"""
    result = subprocess.run(
        [node, "-e", script], input=segment, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr or result.stdout
