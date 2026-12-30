"""Web 面板布局与前端 JS：移动端布局、弹窗委托脚本、星云图脚本。公共脚手架见 ``tests/web_support.py``。"""

import re
from pathlib import Path

import pytest

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env


class TestMobileLayout:
    """P1 移动端契约：窄屏不出现页面级横向滚动、输入不触发 iOS 放大、触控目标 ≥44px。

    没有浏览器可跑，验收只能落在「CSS/JS 里必须存在这些判据」上——手工验收
    （390×844 / 360×640 逐 tab）另记在 review/FIX-web-mobile-full-settings.md。
    """

    @staticmethod
    def _css() -> str:
        return re.search(r"<style>(.*?)</style>", web._PAGE, re.DOTALL).group(1)

    @staticmethod
    def _narrow() -> str:
        css = TestMobileLayout._css()
        i = css.index("@media (max-width:640px){")
        j = css.index("@media (max-width:360px){")
        return css[i:j]

    def test_viewport_and_safe_area(self):
        assert "viewport-fit=cover" in web._PAGE
        css = self._css()
        assert "env(safe-area-inset-top" in css
        assert "env(safe-area-inset-bottom" in css

    def test_narrow_tabs_scroll_instead_of_wrapping(self):
        block = self._narrow()
        # 导航单行横滚（不换行、不撑出页面级横向滚动）
        assert ".tabs{" in block and "flex-wrap:nowrap" in block
        assert "overflow-x:auto" in block
        assert "scroll-snap-type" in block
        # 触控目标与防 iOS 聚焦缩放
        assert "min-height:44px" in block
        assert "font-size:16px" in block
        # 弹窗按动态视口高度铺满、簇导航同样横滚
        assert "100dvh" in block
        assert ".cnav{" in block and "flex-wrap:nowrap" in block

    def test_tables_cardify_on_narrow_screens(self):
        css = self._css()
        # 桌面兜底：表格自己横滚，不撑破页面
        assert ".tbl__wrap{overflow-x:auto" in css
        block = self._narrow()
        # ≤640px 卡片化（>6 列的 .tbl--wide 保留横滚兜底）
        assert ".tbl:not(.tbl--wide)" in block
        assert "attr(data-label)" in block
        # JS 侧必须真的装饰（包滚动盒 + 写 data-label）
        assert "function decorateTables(" in web._PAGE
        assert 'className = "tbl__wrap"' in web._PAGE
        assert 'setAttribute("data-label"' in web._PAGE

    def test_setting_rows_reflow_and_tab_follows(self):
        css = self._css()
        # P1 删除的旧规则：窄屏把值挤到右下角，读起来像另一行
        assert ".wrow>span:last-child" not in css
        assert ".wrow--set" in css
        # 切 tab 后当前项滚进可视区（否则窄屏切到第 8 个 tab 看不到高亮）
        assert 'scrollIntoView({ inline: "center", block: "nearest" })' in web._PAGE

    def test_row_actions_collapse_into_menu(self):
        """列表行多按钮收进右侧「⋯」菜单，窄屏不再把按钮挤出右边界。"""
        css = self._css()
        assert ".rowacts__toggle{" in css
        assert (
            ".rowacts__menu{" in css
            and ".rowacts--open .rowacts__menu{display:flex}" in css
        )
        # 菜单项全宽，长标签（设为主/测试/编辑/排序/删除）不再横向撑破
        assert ".rowacts__menu .btn{width:100%" in css
        block = self._narrow()
        assert ".rowacts{width:100%}" in block
        assert ".rowacts__menu{min-width:min(220px,calc(100vw - 40px))}" in block
        # 定义 + 五处列表行（LLM Providers / 搜索源 / MCP / 人格 / 备份）
        assert web._PAGE.count("rowActsMenu(") >= 6
        assert "function bindRowActsMenus(" in web._PAGE
        assert "bindRowActsMenus();" in web._PAGE
        # 旧的裸按钮行容器不应再出现（否则窄屏仍可能横向溢出）
        assert '<span style="display:flex;gap:6px;align-items:center">' not in web._PAGE
        assert (
            '<span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">'
            not in web._PAGE
        )

    def test_row_actions_menu_survives_poll(self):
        """菜单展开期间 5s 轮询不得取数/重渲染（否则菜单会被 innerHTML 重写掉）。

        回归的是 2026-12-15 的反馈：点开「⋯」后什么都不做，3–5 秒子菜单自己关掉
        ——``setInterval(load, 5000)`` 重进 ``renderModelView`` 整体重写 innerHTML，
        展开态（class）随旧节点一起消失；顺带 mousedown/mouseup 落在新旧两个节点
        上还会吞掉点击。菜单收起后下一次轮询必须照常渲染。
        """
        import re as _re
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用")
        js = _re.findall(r"<script>(.*?)</script>", web._PAGE, _re.DOTALL)[-1]

        def fn(name):
            start = js.index(f"function {name}(")
            # doLoad 是 async function：只截 "function …" 会丢掉 async，node 直接报语法错
            if js[max(0, start - 6) : start] == "async ":
                start -= 6
            following = _re.search(r"\n(?:async )?function ", js[start + 1 :])
            end = start + 1 + following.start() if following else len(js)
            return js[start:end]

        code = "let loadSeq = 0;\n" + "\n".join(
            fn(name) for name in ("passwordFormActive", "rowActsOpen", "doLoad")
        )
        script = r"""
const vm = require("vm");
const code = require("fs").readFileSync(0, "utf8");
let open = true;
let fetched = 0;
let rendered = 0;
const el = { hidden: false, textContent: "", innerHTML: "", checked: true };
const pwdModal = { hidden: true };
const document = {
  getElementById(id) { return id === "pwdModal" ? pwdModal : el; },
  querySelector(sel) { return sel === ".rowacts--open" && open ? {} : null; },
};
const ctx = {
  document,
  view: "model",
  logState: { dirty: false },
  nebState: { dirty: false, force: false },
  statsState: { at: 0 },
  tok: () => "t",
  gateErr: () => { throw new Error("gateErr must not be called"); },
  fetch: async () => { fetched++; return { status: 200, json: async () => ({ generated_at: 1 }) }; },
  renderModelView: () => { rendered++; },
};
vm.createContext(ctx);
vm.runInContext(code, ctx);
(async () => {
  await ctx.doLoad();
  if (fetched !== 0 || rendered !== 0) {
    throw new Error("poll ran while a row menu was open: fetched=" + fetched + " rendered=" + rendered);
  }
  open = false;
  await ctx.doLoad();
  if (fetched !== 1 || rendered !== 1) {
    throw new Error("poll did not resume after menu closed: fetched=" + fetched + " rendered=" + rendered);
  }
  console.log("ok");
})().catch((e) => { console.error(e.message); process.exit(1); });
"""
        r = subprocess.run(
            [node, "-e", script], input=code, capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr or r.stdout

    def test_row_actions_menu_behavior(self):
        """node + DOM shim：点「⋯」展开、点外部/Esc/菜单项收起。"""
        import re as _re
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用")
        js = _re.findall(r"<script>(.*?)</script>", web._PAGE, _re.DOTALL)[-1]

        def fn(name):
            start = js.index(f"function {name}(")
            following = _re.search(r"\n(?:async )?function ", js[start + 1 :])
            end = start + 1 + following.start() if following else len(js)
            return js[start:end]

        code = "\n".join(
            fn(name) for name in ("rowActsMenu", "closeRowActs", "bindRowActsMenus")
        )
        script = r"""
const vm = require("vm");
const code = require("fs").readFileSync(0, "utf8");
const listeners = {};
const classes = new Set();
const menu = { closest(sel) { return sel === ".rowacts__menu" ? this : null; } };
const toggle = {
  attrs: { "aria-expanded": "false" },
  closest(sel) {
    if (sel === "[data-rowacts-toggle]") return toggle;
    if (sel === ".rowacts") return acts;
    return null;
  },
  setAttribute(k, v) { this.attrs[k] = v; },
};
const acts = {
  toggle,
  classList: {
    add: c => classes.add(c),
    remove: c => classes.delete(c),
    contains: c => classes.has(c),
  },
  querySelector(sel) { return sel === "[data-rowacts-toggle]" ? toggle : null; },
};
const menuBtn = {
  closest(sel) {
    if (sel === ".rowacts__menu") return menu;
    if (sel === ".rowacts__menu button") return menuBtn;
    return null;
  },
};
const outside = { closest() { return null; } };
const document = {
  addEventListener(type, cb) { listeners[type] = cb; },
  querySelectorAll(sel) {
    return sel === ".rowacts--open" && classes.has("rowacts--open") ? [acts] : [];
  },
};
const ctx = { document };
vm.createContext(ctx);
vm.runInContext(code, ctx);
ctx.bindRowActsMenus();
const html = ctx.rowActsMenu('<button class="btn"><span>A</span></button>');
if (!html.includes("data-rowacts-toggle")) throw new Error("menu toggle missing");
if (!html.includes('class="rowacts__menu"')) throw new Error("menu list missing");
if (html.includes("onclick=")) throw new Error("toggle must not use inline handler");
const click = target => listeners.click({ target });
click(toggle);
if (!classes.has("rowacts--open")) throw new Error("toggle did not open");
if (toggle.attrs["aria-expanded"] !== "true") throw new Error("aria-expanded not set");
click(outside);
if (classes.has("rowacts--open")) throw new Error("outside click did not close");
click(toggle);
click(menuBtn);
if (classes.has("rowacts--open")) throw new Error("menu action did not close");
click(toggle);
listeners.keydown({ key: "Escape" });
if (classes.has("rowacts--open")) throw new Error("Escape did not close");
"""
        r = subprocess.run(
            [node, "-e", script], input=code, capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr


class TestModalJs:
    """modal 弹窗交互（2026-10-31 改造）的 JS 行为验证。

    页面 JS 的语法/行为错误 pytest 完全看不到（`tests/test_web_layout.py` 的源码
    护栏只查 marker 子串；实测有过引号错配进 main、只有 node --check 抓
    得到）。有 node 的环境跑「整页语法 + DOM shim 行为断言」，没有则跳过
    （CI 无 node，本地与沙箱是主防线）。
    """

    @staticmethod
    def _page_js_path(tmp_path) -> Path:
        import re as _re

        js = _re.findall(r"<script>(.*?)</script>", web._PAGE, _re.DOTALL)[-1]
        p = tmp_path / "page.js"
        p.write_text(js, encoding="utf-8")
        return p

    def test_page_js_syntax(self, tmp_path):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用：页面 JS 语法检查跳过")
        p = self._page_js_path(tmp_path)
        r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, f"页面 JS 语法错误（浏览器会白屏）：\n{r.stderr}"

    def test_modal_guard_behaviors(self, tmp_path):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用：modal DOM 行为断言跳过")
        p = self._page_js_path(tmp_path)
        script = Path(__file__).parent / "modal_dom_test.js"
        r = subprocess.run([node, str(script), str(p)], capture_output=True, text=True)
        assert r.returncode == 0, "modal 行为断言失败：\n" + r.stdout + r.stderr
        assert "0 failed" in r.stdout, r.stdout


class TestProviderFormJs:
    """provider 表单（协议下拉 + 自动获取模型 ID）的 JS 行为验证。

    同 ``TestModalJs`` 的理由：页面 JS 的语法/交互错误 pytest 看不到，只有
    node + DOM shim 能锁住「协议来自后端注册表 / 请求体形状 / 409 与失败提示 /
    空模型框自动回填 / 编辑已存 provider 用服务端 key 自动拉取」。
    """

    @staticmethod
    def _page_js_path(tmp_path) -> Path:
        import re as _re

        js = _re.findall(r"<script>(.*?)</script>", web._PAGE, _re.DOTALL)[-1]
        p = tmp_path / "page.js"
        p.write_text(js, encoding="utf-8")
        return p

    def test_provider_form_behaviors(self, tmp_path):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用：provider 表单 DOM 行为断言跳过")
        p = self._page_js_path(tmp_path)
        script = Path(__file__).parent / "provider_form_dom_test.js"
        r = subprocess.run([node, str(script), str(p)], capture_output=True, text=True)
        assert r.returncode == 0, "provider 表单行为断言失败：\n" + r.stdout + r.stderr
        assert "0 failed" in r.stdout, r.stdout


class TestNebulaJs:
    """记忆星云的多指手势（移动端双指缩放）行为验证。

    pytest 看不到页面 JS 的行为。这里把 ``_PAGE`` 的 JS 落盘，用 node + 最小 shim
    跑一串 pointer 事件，锁住「单指旋转 / 双指按距离比缩放 / 捏合不算点击 /
    松开一指重新锚定 / pointercancel 清理」——2026-11-03 的 bug 正是第二根手指
    直接覆盖 drag、双指只会乱转。
    """

    def test_nebula_colliding_labels_still_draw_all_centers(self, tmp_path):
        """L1 DOM：事实/用户短标签碰撞时按共位坐标配对，不隐藏任何用户恒星。"""
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用：星云共位 DOM 检查跳过")
        page = tmp_path / "page.js"
        page.write_text(
            re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1],
            encoding="utf-8",
        )
        script = r"""
const fs = require("fs");
const page = fs.readFileSync(process.argv[1], "utf8");
function fn(name) {
  const i = page.indexOf("function " + name + "(");
  const b = page.indexOf("{", i); let depth = 0;
  for (let j = b; j < page.length; j++) {
    const c = page[j]; if (c === "{") depth++; else if (c === "}" && --depth === 0) return page.slice(i, j + 1);
  }
  throw new Error("unbalanced " + name);
}
const drawn = [];
const ctx = { drawImage: (img, ...a) => drawn.push({tier: img[0], x:a[0], y:a[1], w:a[2], h:a[3]}), arc() {}, beginPath() {},
  moveTo() {}, lineTo() {}, stroke() {}, clearRect() {}, setTransform() {} };
const cv = { width: 0, height: 0, getContext: () => ctx };
const clusters = [
  {tier: 0, label: "用户 #c7d5", size: 2, shown: 0, x: 0.1, y: 0.2, z: 0.3},
  {tier: 0, label: "用户 #c7d5", size: 2, shown: 0, x: 0.4, y: 0.5, z: 0.6},
  {tier: 0, label: "用户 #c7d5", size: 2, shown: 0, x: -0.7, y: -0.6, z: -0.5},
  {tier: 3, label: "用户 #c7d5", size: 2, shown: 1, x: 0.1, y: 0.2, z: 0.3},
  {tier: 3, label: "用户 #c7d5", size: 2, shown: 1, x: 0.4, y: 0.5, z: 0.6},
];
const points = clusters.filter(c => c.tier === 3).map((c, i) => [c.x, c.y, c.z, c.tier, i + 3, "token"]);
const deps = {
  NEB_KIND: [{r:1,a:1},{r:1,a:1},{r:1,a:1},{r:1,a:1},{r:1,a:1}],
  NEB_WORLD: 26, NEB_TIER_USER: 3,
  nebW: () => 0.5,
  nebSprites: [["f"],["k"],["s"],["u"],["o"]], nebState: {reduced: false, data: {clusters, points}},
  nebVisible: () => ({points, clusters: [0,1,2,3,4]}),
  nebGeom: () => ({w: 600, h: 400}), nebProject: p => ({x:p[0], y:p[1], z:1, sc:1}),
  nebBackdrop() {}, nebReduced: () => false, nebHud() {}, nebBind() {},
  nebPositionDetail() {}, num: String,
  document: {getElementById: id => id === "nebCv" ? cv : null},
  window: {devicePixelRatio: 1},
};
const nebDraw = new Function("deps", "with (deps) { return (" + fn("nebDraw") + "); }")(deps);
nebDraw();
// 两个用户核心各画一颗；无核心的第三用户事实恒星不得被同名用户吞掉。
for (const p of [[0.1,0.2,0.3],[0.4,0.5,0.6]]) {
  if (!drawn.some(a => a.tier === "u" && Math.abs(a.x+a.w/2-p[0]) < 1e-9 && a.w > 0 &&
      Math.abs(a.y+a.h/2-p[1]) < 1e-9)) throw new Error("missing user center " + JSON.stringify(p));
}
if (!drawn.some(a => a.tier === "f" && Math.abs(a.x+a.w/2+0.7) < 1e-9 &&
    Math.abs(a.y+a.h/2+0.6) < 1e-9)) throw new Error("third user's fact star hidden: " + JSON.stringify(drawn));
if (drawn.length !== 3) throw new Error("expected 3 centers, got " + drawn.length);
console.log("collision centers drawn: " + drawn.length);
"""
        r = subprocess.run(
            [node, "-e", script, str(page)], capture_output=True, text=True
        )
        assert r.returncode == 0, r.stdout + r.stderr

    def test_nebula_pointer_gestures(self, tmp_path):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用：星云手势 JS 检查跳过")
        js = re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1]
        page = tmp_path / "page.js"
        page.write_text(js, encoding="utf-8")
        script = Path(__file__).parent / "nebula_dom_test.js"
        r = subprocess.run(
            [node, str(script), str(page)], capture_output=True, text=True
        )
        assert r.returncode == 0, "星云手势断言失败：\n" + r.stdout + r.stderr
        assert "0 failed" in r.stdout, r.stdout

    def test_nebula_detail_click_and_close_race(self, tmp_path):
        """L4：旧响应不得覆盖新选择，关闭后不得再写隐藏 DOM。"""
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用：星云详情竞态检查跳过")
        js = re.findall(r"<script>(.*?)</script>", web._PAGE, re.DOTALL)[-1]
        page = tmp_path / "page.js"
        page.write_text(js, encoding="utf-8")
        script = Path(__file__).parent / "nebula_detail_dom_test.js"
        r = subprocess.run(
            [node, str(script), str(page)], capture_output=True, text=True
        )
        assert r.returncode == 0, "星云详情竞态断言失败：\n" + r.stdout + r.stderr
        assert "0 failed" in r.stdout, r.stdout
