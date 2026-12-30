"""Web 面板核心：鉴权 fail-closed + IP 白名单 + 会话 + 只读总览/用量图（无密钥、无正文）。

安全模型见 ``plugins/qq_agent_adapter/web.py`` 模块 docstring——这里的重点是
**证明那道门是真的**：没 token 不挂载、错 token 401、IP 不在白名单 403、
返回体里没有 api_key/base_url。

按路由域拆分的其余文件：test_web_settings*.py、test_web_providers.py、
test_web_logs.py、test_web_personas.py、test_web_backup.py 等。公共脚手架见 ``tests/web_support.py``。"""

import re
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _client as _client
from tests.web_support import _client_ip as _client_ip
from tests.web_support import _login as _login
from tests.web_support import _mount as _mount
from tests.web_support import _totp as _totp


@pytest.mark.parametrize("area", ["mcp", "cron", "providers"])
def test_legacy_editor_contract(area):
    """REVIEW-web-overhaul M2/M3：执行旧页实际表单及请求函数。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用")
    script = r"""
const assert = require('node:assert/strict');
const page = require('fs').readFileSync(0, 'utf8');
const field = (_, value) => value, esc = String, tok = () => 'session';
const lastSettings = {mcp:{servers:[{id:'demo', transport:'http', revision:'a'.repeat(64)}]}};
const lastCron = {jobs:[{id:'j'}], reminders:[{id:'r'}]};
const view='cron', CRON_FREQS=[], CRON_WEEK=[], requests=[];
const setBusy=()=>()=>{}, toast=()=>{}, load=()=>{}, closeModal=()=>{};
const confirmDialog=async()=>true;
const doPost=async (_,body)=>{
  requests.push(body);
  if(body.action==='test' && !body.confirm_token){
    return {status:200,data:{need_confirm:true,action:'test',confirm_token:'ct-demo',confirm_nonce:'cn-demo',expires_in:300,preview:{id:body.id}}};
  }
  return {status:200,data:{ok:true,detail:'连接正常',status:{connected:true}}};
};
let submit, html, values={mvName:'demo',mvId:'demo'};
const document={getElementById:id=>({value:values[id]||'',checked:false,addEventListener(){}}),querySelectorAll:()=>[]};
const openModal=(_,body,fn)=>{submit=fn;html=body};
const fetch=async url=>({ok:true,status:200,json:async()=>{
  const [kind,id]=url.split('/').slice(-2);
  return {id,kind,message:'body-'+id,owner:'10001',target:'private:10001',tz:'UTC',
    revision:'rev-'+id,schedule_kind:'once',once_at_ms:2000000000000,next_run:2000000000};
}});
(async()=>{
if(process.argv[1]==='providers'){
 const providerProtocols=()=>[], rev='a'.repeat(64);
 const p={id:'base',name:'demo',revision:rev,protocol:'openai',format:'bocha'};
 lastSettings.llm={providers:[p]};lastSettings.model_config={search:{providers:[p]}};
 values={pvName:'demo',pvEndpoint:'https://example.org',pvModel:'demo',spName:'demo'};
 for(const name of ['providerEdit','searchProviderEdit','providerAct','searchProviderAct']){
   const start=page.indexOf((name.endsWith('Act')?'async ':'')+'function '+name+'(');
   const fn=eval('('+page.slice(start,page.indexOf('\n}',start)+2)+')');
   const providerPost=async b=>requests.push(b),searchProviderPost=providerPost;
   if(name.endsWith('Act'))await fn(null,'delete','base');
   else {fn('base');await submit()}
 }
 assert.deepEqual(requests.map(b=>b.expected_rev),Array(4).fill(rev));
}else if(process.argv[1]==='mcp'){
  eval(page.slice(page.indexOf('async function mcpPost'), page.indexOf('\nbindMcpPanelActions();')));
  await mcpTest(null,'demo');await mcpAct(null,'delete','demo');mcpEdit('demo');
  lastSettings.mcp.servers=[];await submit();mcpEdit(null);await submit();
  assert.equal(requests.length,5);
  assert.equal(requests[0].action,'test');
  assert.equal(requests[0].allow_stdio_test,undefined);
  assert.equal(requests[1].action,'test');
  assert.equal(requests[1].confirm_token,'ct-demo');
  assert.equal(requests[1].confirm_nonce,'cn-demo');
  assert.equal(requests[1].expected_exists,true);
  assert.equal(requests[1].expected_rev,'a'.repeat(64));
  for(const [i,b] of requests.entries()){
    const editIdx=i===3?true:i<3;
    assert.equal(b.expected_exists,editIdx);assert.equal(b.expected_rev,editIdx?'a'.repeat(64):null);
  }
  // 旧版编辑保存应发送 url（而非仅 endpoint）
  const saved = requests[3].server;
  assert.equal(saved.url, ''); // mock 未提供 mvEndpoint 值；字段名必须是 url
  assert.ok(Object.prototype.hasOwnProperty.call(saved,'url'));
  assert.ok(!Object.prototype.hasOwnProperty.call(saved,'endpoint'));
}else{
  const cronKindChanged=()=>{},cronFreqChanged=()=>{},cronSubmit=()=>{};
  eval(page.slice(page.indexOf('let cronCurrentId'),page.indexOf('const CRON_FREQS',page.indexOf('let cronCurrentId'))).split('function ')[0]+page.slice(page.indexOf('function cronFormBody'),page.indexOf('async function cronSubmit')));
  for(const [id,kind] of [['j','agent_turn'],['r','reminder']]){
    await openCronForm(id,kind);assert.ok(html.includes('body-'+id));
    values={crName:'test',crKind:kind,crMessage:'edited',crTargets:'private:10001',crFreq:'once',crDate:'2033-05-18',crTime:'03:33'};
    const p=cronCollect();assert.equal(p.revision,'rev-'+id);assert.equal(p.tz,'UTC');
    if(id==='r')assert.equal(p.once_at_ms,2000000000000);
  }
}
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run(
        [node, "-e", script, area], input=web._PAGE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr


def test_legacy_search_editor_shows_selected_format_default_endpoint():
    """旧页搜索源表单：展示所选格式默认端点完整地址，切换格式即时更新。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用")
    script = r"""
const assert = require('node:assert/strict');
const page = require('fs').readFileSync(0, 'utf8');
const field = (_, value) => value, esc = String;
let html = '';
const openModal = (_, body) => { html = body; };
const lastSettings = {model_config:{search:{formats:[
  {value:'bocha', label:'博查 Bocha', default_endpoint:'https://api.bocha.ai/v1/web-search'},
  {value:'stepfun', label:'阶跃 StepFun', default_endpoint:'https://api.stepfun.com/v1/search'}
], providers:[]}}};
const values = {spName:'x', spFormat:'bocha', spEndpoint:'', spKey:'', spEnabled:'1'};
const elements = {}, listeners = {};
const document = {getElementById:id => {
  if (!elements[id]) elements[id] = {
    value: values[id] || '',
    innerHTML: '',
    addEventListener:(ev, fn) => { listeners[id + ':' + ev] = fn; }
  };
  return elements[id];
}};
const start = page.indexOf('function searchProviderEdit(');
const fn = eval('(' + page.slice(start, page.indexOf('\n}', start) + 2) + ')');
fn(null);
assert.ok(html.includes('https://api.bocha.ai/v1/web-search'), '初始应显示 bocha 默认端点完整地址');
assert.ok(html.includes('id="spFormatHint"'), '应带可更新的端点提示节点');
const fmtEl = document.getElementById('spFormat');
fmtEl.value = 'stepfun';
const onchange = listeners['spFormat:change'];
assert.ok(onchange, '应绑定格式变化监听');
onchange();
assert.ok(
  elements.spFormatHint.innerHTML.includes('https://api.stepfun.com/v1/search'),
  '切换格式后应显示 stepfun 默认端点完整地址'
);
"""
    result = subprocess.run(
        [node, "-e", script], input=web._PAGE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr


def test_legacy_mcp_stdio_test_requires_consent_and_replays_opt_in():
    """旧版 stdio 测试必须先显式同意，并在两段确认的第二段保留 allow_stdio_test。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用")
    script = r"""
const assert = require('node:assert/strict');
const page = require('fs').readFileSync(0, 'utf8');
const esc = String, dialogs = [], requests = [], toasts = [];
const lastSettings = {mcp:{servers:[{id:'local', transport:'stdio', command:'python', revision:'b'.repeat(64)}]}};
const setBusy=()=>()=>{}, toast=(m,l)=>toasts.push([m,l]);
const confirmDialog=async(title)=>{dialogs.push(title);return true;};
const doPost=async (_,body)=>{
  requests.push(body);
  if(!body.confirm_token) return {status:200,data:{need_confirm:true,action:'test',confirm_token:'ct',confirm_nonce:'cn',expires_in:300,preview:{id:'local'}}};
  return {status:200,data:{ok:true,detail:'连接正常',status:{connected:true}}};
};
(async()=>{
  eval(page.slice(page.indexOf('async function mcpPost'), page.indexOf('\nbindMcpPanelActions();')));
  await mcpTest(null,'local');
  assert.equal(dialogs.length,2);
  assert.ok(dialogs[0].includes('stdio'));
  assert.equal(requests.length,2);
  assert.equal(requests[0].allow_stdio_test,true);
  assert.equal(requests[0].confirm_token,undefined);
  assert.equal(requests[1].allow_stdio_test,true);
  assert.equal(requests[1].confirm_token,'ct');
  assert.equal(requests[1].confirm_nonce,'cn');
  assert.equal(requests[1].expected_exists,true);
  assert.equal(requests[1].expected_rev,'b'.repeat(64));
  assert.equal(toasts.at(-1)[0],'连接正常');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run(
        [node, "-e", script], input=web._PAGE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr


def test_legacy_persona_file_import_limits_bytes_and_rejects_invalid_utf8():
    """旧版人格导入按字节限制读取，并严格 UTF-8 解码（非法字节不静默替换）。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用")
    script = r"""
const assert = require('node:assert/strict');
const page = require('fs').readFileSync(0, 'utf8');
const toasts = [];
const toast = (message, tone) => toasts.push([message, tone]);
const fields = { psName: { value: '' }, psDesc: { value: '' }, psBody: { value: '' } };
const document = { getElementById: (id) => fields[id] };
(async () => {
  eval(page.slice(page.indexOf('const PERSONA_FILE_MAX_BYTES'), page.indexOf('async function personaSave')));
  const valid = new TextEncoder().encode('---\nname: demo\ndescription: 说明\n---\n\n正文🙂');
  let input = {
    value: 'demo.md',
    files: [{
      name: 'demo.md',
      size: valid.length,
      arrayBuffer: async () => valid.buffer.slice(valid.byteOffset, valid.byteOffset + valid.byteLength),
    }],
  };
  await personaFillFromFile(input);
  assert.equal(fields.psName.value, 'demo');
  assert.equal(fields.psDesc.value, '说明');
  assert.ok(fields.psBody.value.includes('正文🙂'));

  // 非法 UTF-8：必须拒绝，不写入替换字符
  fields.psName.value = 'unchanged';
  input = {
    value: 'bad.md',
    files: [{ name: 'bad.md', size: 2, arrayBuffer: async () => new Uint8Array([0xff, 0xfe]).buffer }],
  };
  await personaFillFromFile(input);
  assert.equal(fields.psName.value, 'unchanged');
  assert.ok(toasts.at(-1)[0].includes('UTF-8'));
  assert.equal(input.value, '');

  // 超限：读取前按字节拒绝，不调用 arrayBuffer
  let read = false;
  input = {
    value: 'big.md',
    files: [{ name: 'big.md', size: 1024 * 1024, arrayBuffer: async () => { read = true; return new ArrayBuffer(0); } }],
  };
  await personaFillFromFile(input);
  assert.equal(read, false);
  assert.ok(toasts.at(-1)[0].includes('过大'));
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", script], input=web._PAGE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr


class TestFailClosed:
    def test_not_mounted_without_token(self, monkeypatch):
        """没配 token → 一个路由都不挂（默认部署零暴露）。"""
        app = FastAPI()
        assert web.mount_web(app) is False
        paths = {r.path for r in app.routes}
        assert not any(
            p == "/" or p.startswith((web.PREFIX, "/agent-beta")) for p in paths
        ), paths

    def test_blank_token_counts_as_unset(self, monkeypatch):
        monkeypatch.setenv("AGENT_WEB_TOKEN", "   ")
        assert web.mount_web(FastAPI()) is False

    def test_mount_failure_does_not_raise(self, monkeypatch):
        """挂载异常只能记日志返回 False，绝不能把 bot 启动带崩。"""
        monkeypatch.setenv("AGENT_WEB_TOKEN", "t")

        class _BoomApp(FastAPI):
            def get(self, *a, **kw):
                raise RuntimeError("boom")

        assert web.mount_web(_BoomApp()) is False


class TestRouteInventory:
    """路由清单金丝雀：web 面就是攻击面，增删路由必须是显式决定。

    ``mount_web`` 拆成多个 ``_mount_*_routes`` 后，路由集合由这些函数的组合
    决定——本用例锁住读面/写面的完整契约，漏挂或误挂都会红。
    """

    READ_ONLY = {
        ("GET", "/"),
        ("GET", "/agent-web"),
        ("GET", "/agent-web/"),
        ("GET", "/agent-beta"),
        ("GET", "/agent-beta/{path:path}"),
        ("POST", "/agent-web/api/login"),
        ("POST", "/agent-web/api/logout"),
        ("POST", "/agent-web/api/account/password"),
        ("GET", "/agent-web/api/overview"),
        ("GET", "/agent-web/api/memory/nebula"),
        ("GET", "/agent-web/api/memory/nebula/item"),
        ("GET", "/agent-web/api/backup"),
        ("POST", "/agent-web/api/backup/verify"),
        ("POST", "/agent-web/api/backup/download"),
        ("GET", "/agent-web/api/backup/download/file"),
        ("GET", "/agent-web/api/settings"),
        ("GET", "/agent-web/api/group-stats"),
        ("GET", "/agent-web/api/logs/files"),
        ("GET", "/agent-web/api/logs"),
        ("GET", "/agent-web/api/logs/download"),
        ("GET", "/agent-web/api/personas"),
        ("GET", "/agent-web/api/personas/detail/{name}"),
        ("GET", "/agent-web/api/nudge"),
    }

    WRITE_ONLY = {
        ("POST", "/agent-web/api/backup/run"),
        ("POST", "/agent-web/api/backup/delete"),
        ("POST", "/agent-web/api/settings/preview"),
        ("POST", "/agent-web/api/settings/write"),
        ("POST", "/agent-web/api/settings/llm/providers"),
        ("POST", "/agent-web/api/settings/search/providers"),
        ("POST", "/agent-web/api/settings/mcp/servers"),
        ("POST", "/agent-web/api/nudge/save"),
        ("POST", "/agent-web/api/nudge/run"),
        ("POST", "/agent-web/api/personas/save"),
        ("POST", "/agent-web/api/personas/delete"),
        ("POST", "/agent-web/api/personas/group"),
        ("POST", "/agent-web/api/reboot"),
        # 「定时」页（写面专属；GET 列表也只在写面开启时挂载）
        ("GET", "/agent-web/api/cron"),
        ("GET", "/agent-web/api/cron/detail/{kind}/{job_id}"),
        ("POST", "/agent-web/api/cron/preview"),
        ("POST", "/agent-web/api/cron/save"),
        ("POST", "/agent-web/api/cron/toggle"),
        ("POST", "/agent-web/api/cron/delete"),
        ("POST", "/agent-web/api/cron/run"),
    }

    @staticmethod
    def _routes(app) -> set[tuple[str, str]]:
        return {
            (method, r.path)
            for r in app.routes
            for method in (r.methods or ())
            if r.path == "/" or r.path.startswith((web.PREFIX, "/agent-beta"))
        }

    def _mount_app(self, monkeypatch, *, write: bool):
        monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        if write:
            monkeypatch.setenv("AGENT_WEB_WRITE", "1")
        return _mount(monkeypatch, cidrs="10.0.0.0/8" if write else None)

    # 公开的 HTML 和跳转均不含数据，API 只豁免登录与一次性下载票据。
    PUBLIC_PAGES = {
        ("GET", "/"),
        ("GET", "/agent-web"),
        ("GET", "/agent-web/"),
        ("GET", "/agent-beta"),
        ("GET", "/agent-beta/{path:path}"),
    }
    LOGIN_API = ("POST", "/agent-web/api/login")
    # 备份下载文件流：浏览器原生导航带不上 Authorization 头，凭 POST 确认
    # 后下发的一次性 HttpOnly 票据（90s/单次/绑定文件名与 IP）+ CIDR 鉴权。
    # 无票/伪造/过期/换 IP 的回归见 TestBackupAPI。
    TICKET_PAGE = ("GET", "/agent-web/api/backup/download/file")

    @classmethod
    def _assert_all_routes_authed_and_unique(cls, app):
        """L6（REVIEW-ee39c8e..e55cab5）：清单只比 (method,path) 会漏掉两类回归——
        新路由忘挂 `_auth`（未鉴权暴露），以及同一 (method,path) 重复注册
        （后者先到先得，清单看不出来）。"""
        seen: set[tuple[str, str]] = set()
        dupes: list[tuple[str, str]] = []
        unauthed: set[tuple[str, str]] = set()
        for route in app.routes:
            if route.path != "/" and not route.path.startswith(
                (web.PREFIX, "/agent-beta")
            ):
                continue
            dependant = getattr(route, "dependant", None)
            deps = (
                [getattr(dep.call, "__name__", "") for dep in dependant.dependencies]
                if dependant
                else []
            )
            for method in route.methods or ():
                key = (method, route.path)
                if key in seen:
                    dupes.append(key)
                seen.add(key)
                if "_auth" not in deps:
                    unauthed.add(key)
        assert not dupes, f"路由被重复注册：{dupes}"
        assert unauthed == cls.PUBLIC_PAGES | {cls.LOGIN_API, cls.TICKET_PAGE}

    def test_read_only_inventory(self, monkeypatch):
        app = self._mount_app(monkeypatch, write=False)
        assert self._routes(app) == self.READ_ONLY
        self._assert_all_routes_authed_and_unique(app)

    def test_write_inventory(self, monkeypatch):
        app = self._mount_app(monkeypatch, write=True)
        assert self._routes(app) == (self.READ_ONLY | self.WRITE_ONLY)
        self._assert_all_routes_authed_and_unique(app)


class TestAuth:
    def test_missing_token_401(self, monkeypatch):
        app = _mount(monkeypatch)
        r = TestClient(app).get(f"{web.PREFIX}/api/overview")
        assert r.status_code == 401

    def test_wrong_token_401(self, monkeypatch):
        app = _mount(monkeypatch)
        r = TestClient(app, headers={"Authorization": "Bearer nope"}).get(
            f"{web.PREFIX}/api/overview"
        )
        assert r.status_code == 401

    def test_raw_token_cannot_access_data_plane(self, monkeypatch):
        """**原始 token 直连数据面必须 401**——2FA 前移到登录后的关键
        不变量：token（无 2FA）若还能直接调 API，登录门就形同虚设，
        写面等于退回单因素。"""
        app = _mount(monkeypatch)
        r = TestClient(app, headers={"Authorization": "Bearer t0ken"}).get(
            f"{web.PREFIX}/api/overview"
        )
        assert r.status_code == 401

    def test_session_access_200(self, monkeypatch):
        app = _mount(monkeypatch)
        client, _ = _client(app)
        r = client.get(f"{web.PREFIX}/api/overview")
        assert r.status_code == 200
        assert r.json()["generated_at"] > 0

    def test_token_in_query_is_rejected(self, monkeypatch):
        """query 传 token 一律不认——query 会进反代/访问日志。"""
        app = _mount(monkeypatch)
        r = TestClient(app).get(f"{web.PREFIX}/api/overview?token=t0ken")
        assert r.status_code == 401

    def test_token_compared_in_constant_time(self):
        """时序侧信道在功能测试里观测不到，用源码护栏钉住 compare_digest。

        与仓库既有先例一致（tests/test_music_route.py 的
        test_handler_passes_matcher_send）：验的是文本，但是唯一可行的护栏。
        """
        from pathlib import Path

        src = Path("plugins/qq_agent_adapter/web_routes_core.py").read_text(
            encoding="utf-8"
        )
        assert "secrets.compare_digest" in src
        assert "supplied != token" not in src

    def test_ip_allowlist_blocks_other_source(self, monkeypatch):
        """数据面 IP 闸独立于会话：白名单内登录拿到会话，白名单外 IP 携会话
        照样 403（session 不绑 IP，IP 闸在每次请求上独立判）。"""
        app = _mount(monkeypatch, cidrs="127.0.0.1")
        session = _login(
            app,
            client=TestClient(
                app,
                headers={"Authorization": "Bearer t0ken"},
                client=("127.0.0.1", 1),
            ),
        )
        c = TestClient(app, headers={"Authorization": f"Bearer {session}"})
        # TestClient 默认源地址是 "testclient"（非法 IP）→ 解析失败即拒
        assert c.get(f"{web.PREFIX}/api/overview").status_code == 403

    def test_ip_allowlist_allows_listed_source(self, monkeypatch):
        app = _mount(monkeypatch, cidrs="10.0.0.0/8")
        c = _client_ip(app)
        assert c.get(f"{web.PREFIX}/api/overview").status_code == 200

    def test_ip_allowlist_supports_wildcard_patterns(self, monkeypatch):
        app = _mount(monkeypatch, cidrs="192.168.*.*,10.*")
        c = _client_ip(app, addr=("192.168.7.9", 5000))
        assert c.get(f"{web.PREFIX}/api/overview").status_code == 200
        c2 = _client_ip(app, addr=("10.9.8.7", 5000))
        assert c2.get(f"{web.PREFIX}/api/overview").status_code == 200
        denied = TestClient(
            app,
            headers={"Authorization": "Bearer t0ken"},
            client=("172.16.0.1", 5000),
        ).post(f"{web.PREFIX}/api/login", json={})
        assert denied.status_code == 403

    def test_no_allowlist_means_token_only(self, monkeypatch):
        """不配白名单时任何源地址都可过（登录是唯一门），别默认拒掉自己。"""
        app = _mount(monkeypatch)
        c, _ = _client(app)
        assert c.get(f"{web.PREFIX}/api/overview").status_code == 200

    def test_page_literal_is_raw_string(self):
        """页面模板与内联资源片段必须是 raw string —— 这不是风格问题。

        普通三引号会把 JS 里的 ``join("\\n")`` 转义吃成**真实换行** → 整个
        <script> 语法错误 → 页面白屏；而 pytest 只拿到一个字符串、完全看不到
        （实测踩过一次，只有浏览器/node --check 报错）。模板和各资源片段都必须
        用 raw string，钉住声明形式与那个必须活到浏览器的转义。
        """
        import re
        from pathlib import Path

        src = Path("plugins/qq_agent_adapter/web_page.py").read_text(encoding="utf-8")
        assert '_PAGE = r"""' in src, "必须用 raw string 声明"
        assert 'join("\\n")' in web._PAGE, "JS 转义必须原样到浏览器"
        parts = Path("plugins/qq_agent_adapter/web_page_parts")
        fragments = [p for p in parts.glob("*.py") if p.name != "__init__.py"]
        assert fragments, "页面资源片段不能为空"
        for path in fragments:
            fragment = path.read_text(encoding="utf-8")
            assert re.search(r"(?m)^_[A-Z_]+ = r\"\"\"", fragment), (
                f"{path} 的页面片段必须用 raw string 声明"
            )

    def test_css_and_markup_class_names_stay_in_sync(self):
        """类名双向一致：用到的都有定义、定义的都被用到。

        没有浏览器可截图时，"类名打错 → 样式静默丢失"是唯一看不出来的失效模式；
        反向还能顺手抓出死代码（实测抓到过 btn--ghost / stat--wide 两个）。
        提取规则：纯字面量 class 属性取全部 token；含拼接的取首个 token（一定是
        字面量）；JS 里带 __ / -- 的引号字面量按类名处理。
        """
        import re

        src = web._PAGE
        css = re.search(r"<style>(.*?)</style>", src, re.DOTALL).group(1)
        body = src.split("</style>", 1)[1]
        declared = set(re.findall(r"\.([A-Za-z][\w-]*)", css))

        used = set()
        for raw in re.findall(r'class="([^"]*)"', body):
            toks = raw.split()
            if toks and re.fullmatch(r"[a-z][\w-]*", toks[0]):
                used.add(toks[0])
            if not re.search(r"['\"+(?|]", raw):
                used.update(t for t in toks if re.fullmatch(r"[a-z][\w-]*", t))
        for lit in re.findall(r'"([a-z][\w]*(?:__[\w-]+|--[\w-]+)+)"', body):
            used.add(lit)
        for base in (
            "bar",
            "dot",
            "chip",
            "panel",
            "row",
            "stat",
            "tbl",
            "sec",
            "ev",
            "errs",
            "hero",
            "toast",
            "chartrange",
        ):
            if re.search(rf'["\']{base}[ "\\\']', body):
                used.add(base)
        if "is-over" in body:
            used.add("is-over")

        assert not (used - declared), (
            f"这些类名没有 CSS 定义（样式会静默丢失）：{sorted(used - declared)}"
        )
        assert not (declared - used), (
            f"CSS 里这些类没有任何地方使用（死代码）：{sorted(declared - used)}"
        )

    def test_page_is_self_contained(self):
        """页面不得引用任何外部资源——离线内网部署也必须完整。"""
        assert "fonts.googleapis" not in web._PAGE
        assert not re.search(r"""(?:src|href)\s*=\s*["']https?://""", web._PAGE), (
            "页面存在外链资源：内网/离线部署会静默丢失样式或字体"
        )

    def test_page_reads_fragment_token_and_prefills(self):
        """#token=xxx：fragment 不进服务器日志，页面读到手**预填**输入框并立刻
        从地址栏抹掉。2026-10-31 起登录还要 2FA 码，token 单独进不了后台——
        旧行为「直接 setItem 登录态」已删，这里钉住新语义 + 抹除不忘做。"""
        assert "location.hash.match(/token=" in web._PAGE
        assert "history.replaceState" in web._PAGE, "读到手必须抹掉地址栏"
        assert 'getElementById("tok").value = decodeURIComponent' in web._PAGE
        assert "sessionStorage.setItem(KEY, decodeURIComponent" not in web._PAGE, (
            "token 单独不得进入登录态：2FA 前移后它只是预填，不是凭证"
        )

    def test_login_bar_aligns_with_form(self):
        """登录页竖向基准线对齐：顶栏（YunBot 总览 / CONTROL·只读）与
        表单内容（01·AUTH、欢迎回来、SESSION 面板）的水平内边距必须同值，
        否则顶栏文字比下方内容各凸出一点——2026-10-31 视觉对齐回归。"""
        import re as _re

        css = _re.search(r"<style>(.*?)</style>", web._PAGE, _re.DOTALL).group(1)
        bar = _re.search(r"\.gate__bar\{[^}]*padding:([\d ]+)px\s+(\d+)px", css)
        form = _re.search(r"\.gate__form\{[^}]*padding:(\d+)px\s+(\d+)px", css)
        assert bar and form, "gate__bar / gate__form 声明必须存在"
        assert int(bar.group(2)) == int(form.group(2)), (
            f"顶栏水平内边距 {bar.group(2)}px ≠ 表单 {form.group(2)}px，边缘不对齐"
        )
        # 移动端断点同样对齐
        mobile = _re.search(
            r"\.gate__bar\{padding:[\d ]+px\s+(\d+)px[^}]*\}",
            css[css.index("@media") :],
        )
        assert mobile is None or int(mobile.group(1)) == 14, (
            "移动端顶栏应与表单 14px 同缘"
        )

    def test_html_page_is_public_but_api_is_locked(self, monkeypatch):
        """**页面公开、API 强制鉴权**——线上实测的教训：

        早期连页面也挂 _auth，未带 token 的访问拿到 401 JSON，用户永远看不到
        登录框（鸡生蛋）。页面只是表单 + JS、零机密，公开是正确形态；数据面
        （api/overview）仍然 401。这条用例钉住两侧，别再把页面锁回去。
        """
        app = _mount(monkeypatch)
        r = TestClient(app).get("/agent-web/")
        assert r.status_code == 200, "登录页必须可达，否则没人能输入 token"
        assert "<span>YunBot 总览</span>" in r.text
        # 页面本身不得内嵌 token
        assert "t0ken" not in r.text
        # 数据面没 token 照样拒
        assert TestClient(app).get(f"{web.PREFIX}/api/overview").status_code == 401

    def test_single_port_entries(self, monkeypatch):
        client = TestClient(_mount(monkeypatch), base_url="http://testserver:9090")
        for source, target in [("/", "/agent-beta"), ("/agent-web", "/agent-web/")]:
            redirect = client.get(source, follow_redirects=False)
            assert redirect.status_code == 307
            assert redirect.headers["location"] == target
        legacy = client.get("/agent-web")
        assert legacy.text == web._PAGE
        assert (
            str(legacy.url.join("api/login"))
            == "http://testserver:9090/agent-web/api/login"
        )
        assert client.get("/agent-web/api/overview").status_code == 401
        for path in (
            "/agent-web/beta/",
            "/api/overview",
            "/agent-web/api/unknown",
            "/overview",
        ):
            assert client.get(path).status_code == 404

    def test_beta_page_is_public_and_self_contained(self, monkeypatch):
        client = TestClient(_mount(monkeypatch))
        for path in (
            "/agent-beta",
            "/agent-beta/",
            "/agent-beta/settings/models?q=test",
        ):
            response = client.get(path, follow_redirects=False)
            assert response.status_code == 200
            assert response.text == web._BETA_PAGE
        assert '<div id="root"></div>' in web._BETA_PAGE
        assert not re.search(r"<script[^>]+src=", web._BETA_PAGE)
        assert not re.search(r"<link[^>]+rel=[\"']stylesheet[\"']", web._BETA_PAGE)
        assert not re.search(r"""(?:src|href)\s*=\s*["']https?://""", web._BETA_PAGE)
        assert "t0ken" not in web._BETA_PAGE


class TestWebTwoFaState:
    def test_defaults_enabled_and_persists_toggle(self):
        from plugins.qq_agent_adapter import web_twofa

        assert web_twofa.is_enabled() is True
        web_twofa.set_enabled(False)
        assert web_twofa.is_enabled() is False
        assert web_twofa.STATE_FILE.stat().st_mode & 0o777 == 0o600
        web_twofa.set_enabled(True)
        assert web_twofa.is_enabled() is True

    def test_corrupt_or_symlink_falls_back_to_enabled(self, tmp_path, monkeypatch):
        import json

        from plugins.qq_agent_adapter import web_twofa

        bad = tmp_path / "bad.json"
        bad.write_text("{", encoding="utf-8")
        monkeypatch.setattr(web_twofa, "STATE_FILE", bad)
        assert web_twofa.is_enabled() is True

        target = tmp_path / "target.json"
        target.write_text(
            json.dumps({"version": 1, "enabled": False}), encoding="utf-8"
        )
        link = tmp_path / "link.json"
        link.symlink_to(target)
        monkeypatch.setattr(web_twofa, "STATE_FILE", link)
        assert web_twofa.is_enabled() is True


class TestLoginSession:
    """登录门（token + 2FA → 会话）：2FA 从写路径前移到登录后的核心回归面。"""

    IP = ("10.1.2.3", 5000)

    def _write_app(self, monkeypatch):
        monkeypatch.setenv("AGENT_WEB_WRITE", "1")
        return _mount(monkeypatch, cidrs="10.0.0.0/8")

    def _c(self, app, token="t0ken"):
        # 白名单部署下 TestClient 默认 host "testclient" 解析不了 IP，登录口
        # 一样吃 403——用例统一带白名单内源地址
        return TestClient(
            app, headers={"Authorization": f"Bearer {token}"}, client=self.IP
        )

    def test_login_without_2fa_needs_code(self, monkeypatch):
        """写面开启：只有 token 不给会话（totp_required）。"""
        app = self._write_app(monkeypatch)
        r = self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
        assert r.status_code == 401
        assert r.json()["detail"] == "totp_required"
        assert not web._sessions

    def test_login_without_2fa_when_toggle_disabled(self, monkeypatch):
        """写面开启但 /2fa off：只校验访问密码，不再要求 totp_code。"""
        from plugins.qq_agent_adapter import web_twofa

        app = self._write_app(monkeypatch)
        web_twofa.set_enabled(False)
        r = self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
        assert r.status_code == 200
        assert r.json()["session"]
        assert web_twofa.is_enabled() is False

    def test_login_wrong_token_never_reaches_2fa(self, monkeypatch):
        """token 错直接 401，不进 TOTP 流程（不泄漏；计失败并参与限速——线3-L2）。"""
        app = self._write_app(monkeypatch)
        r = self._c(app, "nope").post(
            f"{web.PREFIX}/api/login", json={"totp_code": _totp()}
        )
        assert r.status_code == 401
        assert r.json()["detail"] == "invalid token"

    def test_login_with_2fa_issues_session(self, monkeypatch):
        app = self._write_app(monkeypatch)
        r = self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
        assert r.status_code == 200
        session = r.json()["session"]
        assert session and r.json()["expires_in"] >= 5 * 60
        # 签发的会话能访问数据面
        r2 = TestClient(
            app, headers={"Authorization": f"Bearer {session}"}, client=self.IP
        ).get(f"{web.PREFIX}/api/overview")
        assert r2.status_code == 200

    def test_login_bad_2fa_counted_and_locked(self, monkeypatch):
        """错码计失败；15 分钟 5 次后锁（H4 在线爆破面平移到登录）。"""
        app = self._write_app(monkeypatch)
        c = self._c(app)
        for _ in range(5):
            r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": "000000"})
            assert r.status_code == 401
            assert r.json()["detail"] == "totp_invalid"
        # 第 6 次即便码对也锁
        r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
        assert r.status_code == 429
        assert r.json()["detail"] == "too_many_attempts"
        assert not web._sessions

    def test_webunlock_clears_login_lockout(self, monkeypatch):
        """登录被锁后，/webunlock 的清理动作可立即恢复登录。"""
        from plugins.qq_agent_adapter import web_state

        app = self._write_app(monkeypatch)
        c = self._c(app)
        for _ in range(5):
            r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": "000000"})
            assert r.status_code == 401
        assert (
            c.post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()}).status_code
            == 429
        )
        assert web_state.clear_login_lockouts() == 1
        r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
        assert r.status_code == 200
        assert r.json()["session"]

    def test_login_failures_not_counted_when_disabled(self, monkeypatch):
        """AGENT_WEB_LOGIN_FAIL_COUNT=0 时错误登录不累计、不锁定（测试环境）。"""
        monkeypatch.setenv("AGENT_WEB_LOGIN_FAIL_COUNT", "0")
        app = self._write_app(monkeypatch)
        c = self._c(app, "bad-token")
        for _ in range(6):
            r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
            assert r.status_code == 401
        assert not web._login_fails
        r = self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
        assert r.status_code == 200

    def test_login_failures_audited_with_source_ip(self, monkeypatch):
        """M10（REVIEW-63f9444..858afcc）：登录失败审计必须带来源 IP。

        锁定本按源 IP 记账，旧实现审计事件不带 IP——H4 爆破被锁后取证断链；
        且「失败/锁定记审计、成功不记」此前零测试覆盖，删掉 _record 全量照绿。
        """
        import agentcore.diagnostics as diag

        app = self._write_app(monkeypatch)
        # recent() 是进程级全局（此前用例可能已有 web_login 事件），用基线差量
        mark = len([e for e in diag.recent() if e.get("kind") == "web_login"])
        self._c(app, "nope").post(
            f"{web.PREFIX}/api/login", json={"totp_code": _totp()}
        )
        self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": "000000"})
        events = [e for e in diag.recent() if e.get("kind") == "web_login"][mark:]
        assert events, "登录失败必须记审计"
        assert {e.get("reason") for e in events} == {"invalid_token", "totp_invalid"}
        assert all(e.get("source_ip") == "10.1.2.3" for e in events), events
        # 成功登录不进事件流（防刷 recent 面板，既有决策）
        before = len([e for e in diag.recent() if e.get("kind") == "web_login"])
        self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
        after = len([e for e in diag.recent() if e.get("kind") == "web_login"])
        assert after == before, "成功登录不得产生 web_login 事件"

    def test_invalid_token_is_rate_limited(self, monkeypatch):
        """线3-L2（REVIEW-63f9444..858afcc）：无效 token 不再可线速刷。

        旧实现 invalid_token 无限速且逐笔进 50 槽 recent 面板——未认证洪泛
        可把真实运维事件全部挤出。现在 5 次后 429，且锁定后不再逐笔 record。
        """
        import agentcore.diagnostics as diag

        app = self._write_app(monkeypatch)
        c = self._c(app, "bad-token")
        for _ in range(5):
            r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
            assert r.status_code == 401
        r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
        assert r.status_code == 429
        before = len([e for e in diag.recent() if e.get("kind") == "web_login"])
        c.post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
        after = len([e for e in diag.recent() if e.get("kind") == "web_login"])
        assert after == before, "锁定后的尝试不得逐笔刷 recent 面板"

    def test_login_fail_keys_pruned(self, monkeypatch):
        """线3-L3（REVIEW-63f9444..858afcc）：失败 IP 键过期清理。

        旧实现只有成功登录 pop 自己的键——IPv6 轮换/伪造源下失败键无界累积
        （对照 _used_confirms 有 600s stale 清理）。
        """
        app = self._write_app(monkeypatch)
        self._c(app, "nope").post(
            f"{web.PREFIX}/api/login", json={"totp_code": _totp()}
        )
        assert "10.1.2.3" in web._login_fails
        # 把失败时间拨出窗口 → 下次登录时应被清掉
        web._login_fails["10.1.2.3"] = [int(time.time()) - web._LOGIN_FAIL_WINDOW_S - 1]
        self._c(app).post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
        assert "10.1.2.3" not in web._login_fails

    def test_readonly_deployment_login_without_2fa(self, monkeypatch):
        """只读部署（写面关）：纯 token 登录，空码也发会话。"""
        monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        app = _mount(monkeypatch)
        r = TestClient(app, headers={"Authorization": "Bearer t0ken"}).post(
            f"{web.PREFIX}/api/login", json={"totp_code": ""}
        )
        assert r.status_code == 200
        assert r.json()["session"]

    def test_logout_invalidates_session(self, monkeypatch):
        app = _mount(monkeypatch)
        client, _ = _client(app)
        assert client.post(f"{web.PREFIX}/api/logout").status_code == 200
        # 登出后旧凭证立即失效（服务端删除，不是只靠前端清 localStorage）
        r = client.get(f"{web.PREFIX}/api/overview")
        assert r.status_code == 401

    def test_session_expiry(self, monkeypatch):
        """会话过期后 401（把签发时间拨老，懒清理顺手清掉）。"""
        app = _mount(monkeypatch)
        client, _ = _client(app)
        sid = next(iter(web._sessions))
        web._sessions[sid]["at"] -= web._session_ttl_s() + 1
        r = client.get(f"{web.PREFIX}/api/overview")
        assert r.status_code == 401
        assert sid not in web._sessions

    def test_session_ttl_env_respected(self, monkeypatch):
        monkeypatch.setenv("AGENT_WEB_SESSION_TTL_MIN", "30")
        app = _mount(monkeypatch)
        r = TestClient(app, headers={"Authorization": "Bearer t0ken"}).post(
            f"{web.PREFIX}/api/login", json={"totp_code": ""}
        )
        assert 1790 <= r.json()["expires_in"] <= 1800

    def test_session_ttl_invalid_value_falls_back(self, monkeypatch):
        """认不出的 TTL 值：告警 + 默认 720min（不静默吞错值）。"""
        monkeypatch.setenv("AGENT_WEB_SESSION_TTL_MIN", "abc")
        monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        app = _mount(monkeypatch)
        r = TestClient(app, headers={"Authorization": "Bearer t0ken"}).post(
            f"{web.PREFIX}/api/login", json={"totp_code": ""}
        )
        assert r.status_code == 200
        assert 43190 <= r.json()["expires_in"] <= 43200

    @pytest.mark.parametrize("raw", ["nan", "inf", "-inf"])
    def test_session_ttl_nonfinite_falls_back(self, monkeypatch, raw):
        """M11：nan/inf 不能让会话永不过期或让签发接口崩溃。"""
        monkeypatch.setenv("AGENT_WEB_SESSION_TTL_MIN", raw)
        monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        monkeypatch.setattr(web, "_ttl_warned", False)
        app = _mount(monkeypatch)
        r = TestClient(app, headers={"Authorization": "Bearer t0ken"}).post(
            f"{web.PREFIX}/api/login", json={"totp_code": ""}
        )
        assert r.status_code == 200
        assert 43190 <= r.json()["expires_in"] <= 43200

    def test_login_rate_limit_uses_forwarded_client_behind_loopback_proxy(
        self, monkeypatch
    ):
        """L27：同机反代后的不同客户端不能共享一个登录失败桶。"""
        app = _mount(monkeypatch)
        for _ in range(5):
            r = TestClient(
                app,
                headers={
                    "Authorization": "Bearer bad",
                    "X-Forwarded-For": "198.51.100.1",
                },
                client=("127.0.0.1", 5000),
            ).post(f"{web.PREFIX}/api/login", json={})
            assert r.status_code == 401
        locked = TestClient(
            app,
            headers={"Authorization": "Bearer bad", "X-Forwarded-For": "198.51.100.1"},
            client=("127.0.0.1", 5000),
        ).post(f"{web.PREFIX}/api/login", json={})
        assert locked.status_code == 429
        other = TestClient(
            app,
            headers={"Authorization": "Bearer bad", "X-Forwarded-For": "198.51.100.2"},
            client=("127.0.0.1", 5000),
        ).post(f"{web.PREFIX}/api/login", json={})
        assert other.status_code == 401

    def test_untrusted_peer_cannot_spoof_login_bucket(self):
        from types import SimpleNamespace

        request = SimpleNamespace(
            client=SimpleNamespace(host="192.0.2.10"),
            headers={"x-forwarded-for": "198.51.100.1"},
        )
        assert web._login_client_ip(request) == "192.0.2.10"

    def test_allow_cidrs_does_not_trust_forwarded_headers(self, monkeypatch):
        """客户端准入 0.0.0.0/0 不得把任意 peer 变成可信代理。"""
        app = _mount(monkeypatch, cidrs="0.0.0.0/0")
        for n in range(5):
            r = TestClient(
                app,
                headers={
                    "Authorization": "Bearer bad",
                    "X-Forwarded-For": f"198.51.100.{n + 1}",
                },
                client=("192.0.2.10", 5000),
            ).post(f"{web.PREFIX}/api/login", json={})
            assert r.status_code == 401
        r = TestClient(
            app,
            headers={"Authorization": "Bearer bad", "X-Forwarded-For": "198.51.100.99"},
            client=("192.0.2.10", 5000),
        ).post(f"{web.PREFIX}/api/login", json={})
        assert r.status_code == 429, "伪造 X-Forwarded-For 不得绕过真实 peer 的失败桶"

    def test_explicit_trusted_proxy_can_forward_client_ip(self, monkeypatch):
        from types import SimpleNamespace

        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", "192.0.2.0/24,2001:db8::/32")
        request = SimpleNamespace(
            client=SimpleNamespace(host="192.0.2.10"),
            headers={"x-forwarded-for": "198.51.100.1"},
        )
        assert web._login_client_ip(request) == "198.51.100.1"

    def test_trusted_proxy_ignores_client_supplied_xff(self, monkeypatch):
        """M-5（REVIEW-4aa677a..7553fa1）：反代不清洗 XFF 时预置的最左跳必须被忽略。

        nginx 的 proxy_add_x_forwarded_for 是**追加**——客户端自己发的
        ``X-Forwarded-For: 1.2.3.4`` 会留在最左边。旧实现取第一跳，等于让
        客户端决定 2FA 锁定桶（每伪造一个 IP 得 5 次尝试）。
        """
        from types import SimpleNamespace

        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", "10.0.0.0/8")
        request = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.2"),
            headers={"x-forwarded-for": "1.2.3.4, 203.0.113.9"},
        )
        assert web._login_client_ip(request) == "203.0.113.9"

    def test_all_trusted_chain_falls_back_to_leftmost(self, monkeypatch):
        """整条链都是可信代理时无从分辨客户端，取最左跳（不回落到 peer）。"""
        from types import SimpleNamespace

        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", "10.0.0.0/8")
        request = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.2"),
            headers={"x-forwarded-for": "10.0.0.5, 10.0.0.9"},
        )
        assert web._login_client_ip(request) == "10.0.0.5"

    def test_malformed_hop_fails_closed_to_peer(self, monkeypatch):
        """链上有非法值时不猜（fail-closed），按真实 peer 计桶。"""
        from types import SimpleNamespace

        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", "10.0.0.0/8")
        request = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.2"),
            headers={"x-forwarded-for": "1.2.3.4, not-an-ip"},
        )
        assert web._login_client_ip(request) == "10.0.0.2"

    def test_login_fail_keys_capped(self, monkeypatch):
        """M-5：失败桶键空间有上限，超限按「最久未失败」淘汰。

        过期清理（test_login_fail_keys_pruned）挡不住窗口内的伪造源洪泛——
        每伪造一个 IP 打一次就留下一个键，内存随攻击线性增长。
        """
        app = self._write_app(monkeypatch)
        cap = web._LOGIN_FAIL_MAX_KEYS
        now = int(time.time())
        for i in range(cap + 50):
            web._login_fails[f"10.9.{i // 256}.{i % 256}"] = [now - 1]
        web._login_fails["10.9.255.255"] = [now - 30]  # 最久未失败
        web._login_fails["10.1.2.3"] = [now - 1]  # 本次登录的桶，插入最晚
        self._c(app, "nope").post(
            f"{web.PREFIX}/api/login", json={"totp_code": _totp()}
        )
        assert len(web._login_fails) <= cap
        assert "10.9.255.255" not in web._login_fails, "最久未失败的键应先被淘汰"
        assert "10.1.2.3" in web._login_fails, "当前登录的桶不得被淘汰"

    def test_login_ip_whitelist_enforced(self, monkeypatch):
        """白名单同样约束登录口，否则白名单形同虚设。"""
        app = self._write_app(monkeypatch)
        # TestClient 默认 host=testclient → ip_address() 解析失败 → 拒
        r = TestClient(app, headers={"Authorization": "Bearer t0ken"}).post(
            f"{web.PREFIX}/api/login", json={"totp_code": _totp()}
        )
        assert r.status_code == 403

    def test_write_without_2fa_after_login(self, monkeypatch, tmp_path):
        """本次需求的主行为：登录后写操作不再要求 2FA（payload 无 totp_code）。"""
        from plugins.qq_agent_adapter import config_write as cw

        env_file = tmp_path / ".env"
        env_file.write_text("LLM_TEMPERATURE=0.7\n", encoding="utf-8")
        monkeypatch.setenv("AGENT_ENV_FILE", str(env_file))
        app = self._write_app(monkeypatch)
        client = _client_ip(app)  # 内部已用真实 2FA 登录
        r1 = client.post(
            f"{web.PREFIX}/api/settings/write",
            json={"key": "LLM_TEMPERATURE", "value": "0.3"},
        )
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = client.post(
            f"{web.PREFIX}/api/settings/write",
            json={
                "key": "LLM_TEMPERATURE",
                "value": "0.3",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
                # 故意不带 totp_code —— 会话本身就是 2FA 的凭证
            },
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["ok"] is True
        assert (
            cw.parse_env_value(env_file.read_text(encoding="utf-8"), "LLM_TEMPERATURE")
            == "0.3"
        )


class TestOverviewPayload:
    def test_shape_and_no_secrets(self, monkeypatch):
        app = _mount(monkeypatch)
        c, _ = _client(app)
        d = c.get(f"{web.PREFIX}/api/overview").json()
        for key in (
            "generated_at",
            "bots",
            "llm",
            "budget",
            "memory_backend",
            "skills",
            "recent_events",
        ):
            assert key in d, f"缺少 {key}"
        blob = str(d)
        # 密钥/内网地址绝不进响应体（它们会被渲染进浏览器）
        assert "api_key" not in blob and "apikey" not in blob.lower()
        assert "192.168." not in blob and "10.0.0." not in blob

    def test_recent_events_surfaced(self, monkeypatch):
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import record as _record

        _clear()
        try:
            _record("llm_fallback", primary_model="m1")
            app = _mount(monkeypatch)
            c, _ = _client(app)
            d = c.get(f"{web.PREFIX}/api/overview").json()
            assert d["recent_events"][0]["kind"] == "llm_fallback"
            assert d["recent_events"][0]["primary_model"] == "m1"
        finally:
            _clear()

    def test_unreachable_sections_degrade_not_500(self, monkeypatch):
        """取不到数据的块置 null + 记 errors，绝不让整个页面 500。"""
        app = _mount(monkeypatch)
        c, _ = _client(app)
        d = c.get(f"{web.PREFIX}/api/overview").json()
        # 测试环境没有 NoneBot driver：这些块应当是 null 且 errors 说明了原因
        assert d["budget"] is not None, "budget 不依赖 driver，应能取到"
        assert isinstance(d["errors"], list)


class TestUsageCharts:
    """总览首屏的 7/15 天折线图：位置/接线 + SVG 数据映射。"""

    def test_overview_wires_range_toggle_and_series(self):
        page = web._PAGE
        assert "function setUsageRange(" in page
        assert "let usageRange = 7;" in page
        assert 'onclick="setUsageRange(' in page
        assert "rangeBtn(7)" in page and "rangeBtn(15)" in page
        assert "function usageChartForSeries(" in page
        assert "function usageHasSecondaryAxis(" in page
        assert "const embedChart = series => usageChartForSeries(rows, series);" in page
        assert "embedChart(tokSeries)" in page
        assert "embedChart(reqSeries)" in page
        assert "usageLegend(tokSeries, usageHasSecondaryAxis(tokSeries))" in page
        assert "usageLegend(reqSeries, usageHasSecondaryAxis(reqSeries))" in page
        assert "b.series" in page
        # 两张图并排放在 hero（当前模型/协议端）下面、正文 sections 上面
        hero = page.index('<div class="hero__grid" id="hero">')
        charts = page.index('id="usageCharts"')
        sections = page.index('<div id="sections">')
        assert hero < charts < sections
        assert 'document.getElementById("usageCharts").innerHTML = charts;' in page
        assert '<div class="usagecharts__grid">' in page
        assert 'panel("TOKEN 用量"' in page
        assert 'panel("请求数"' in page
        # 旧的「用量与成本」内嵌位置已移除
        assert 's2 += panel("用量趋势"' not in page

    def test_usage_charts_are_two_up_then_stack_on_narrow(self):
        css = re.search(r"<style>(.*?)</style>", web._PAGE, re.DOTALL).group(1)
        assert (
            ".usagecharts__grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))"
            in css
        )
        i = css.index("@media (max-width:640px){")
        j = css.index("@media (max-width:360px){")
        assert ".usagecharts__grid{grid-template-columns:1fr}" in css[i:j]

    def test_usage_chart_maps_series_to_svg(self):
        """node：两个序列各自成折线，虚线/图例/坐标轴齐全，7/15 不出界。"""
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
            fn(name)
            for name in (
                "esc",
                "num",
                "usageAxisMax",
                "usageAxisText",
                "usageChart",
                "usageHasSecondaryAxis",
                "usageChartForSeries",
                "usageLegend",
            )
        )
        script = r"""
const vm = require("vm");
const code = require("fs").readFileSync(0, "utf8");
const ctx = {};
vm.createContext(ctx);
vm.runInContext(code, ctx);
const rows = [
  { date: "2026-12-01", total: 1200, chat_requests: 4, embedding_tokens: 0, embedding_requests: 0 },
  { date: "2026-12-02", total: 0, chat_requests: 0, embedding_tokens: 30, embedding_requests: 2 },
  { date: "2026-12-03", total: 600, chat_requests: 2, embedding_tokens: 10, embedding_requests: 1 },
];
const tok = [
  { label: "对话 token", color: "#111111", values: rows.map(r => r.total) },
  { label: "embedding token", color: "#8a8782", dash: true, embedding: true, values: rows.map(r => r.embedding_tokens) },
];
const req = [
  { label: "对话请求", color: "#111111", values: rows.map(r => r.chat_requests) },
  { label: "embedding 请求", color: "#8a8782", dash: true, embedding: true, values: rows.map(r => r.embedding_requests) },
];
const svg = ctx.usageChart(rows, tok);
if (!svg.includes("<svg") || !svg.includes("</svg>")) throw new Error("svg missing");
if ((svg.match(/<polyline/g) || []).length !== 2) throw new Error("expected two polylines");
if (!svg.includes('stroke-dasharray="4 4"')) throw new Error("embedding series must be dashed");
if (!svg.includes("12-01") || !svg.includes("12-03")) throw new Error("x labels missing");
if (ctx.usageAxisMax(0) !== 4) throw new Error("zero series should keep a 4-unit axis");
if (ctx.usageAxisMax(1200) < 1200) throw new Error("axis max below peak");
if (ctx.usageAxisText(1200) !== "1.2k") throw new Error("compact axis label broken");
if (ctx.usageAxisText(37.5) !== "37.5") throw new Error("half tick must stay exact");
if (ctx.usageAxisText(12.5) !== "12.5") throw new Error("small half tick must stay exact");
if (ctx.usageAxisText(1250) !== "1.25k") throw new Error("compact label must keep two decimals");
const legend = ctx.usageLegend(tok);
if (!legend.includes("对话 token") || !legend.includes("embedding token")) throw new Error("legend missing");
const reqSvg = ctx.usageChart(rows, req);
if ((reqSvg.match(/<polyline/g) || []).length !== 2) throw new Error("request chart series missing");
// embedding 有明显值时走双轴：右轴保留自己的峰值刻度，不能把 embedding 压到左轴底边。
const wideRows = [
  { date: "2026-12-01", total: 120000000, chat_requests: 100000, embedding_tokens: 1200, embedding_requests: 30 },
  { date: "2026-12-02", total: 90000000, chat_requests: 80000, embedding_tokens: 300, embedding_requests: 10 },
];
const wideTok = [
  { label: "对话 token", color: "#111111", values: wideRows.map(r => r.total) },
  { label: "embedding token", color: "#8a8782", dash: true, embedding: true, values: wideRows.map(r => r.embedding_tokens) },
];
const shared = ctx.usageChart(wideRows, wideTok);
const dual = ctx.usageChartForSeries(wideRows, wideTok);
const pointsOf = (svg, expected) => {
  const points = Array.from(svg.matchAll(/<circle[^>]*cy="([^"]+)"/g)).map(m => Number(m[1]));
  if (points.length !== expected) throw new Error("expected " + expected + " point markers, got " + points.length);
  return points;
};
const sharedPoints = pointsOf(shared, 4);
const dualPoints = pointsOf(dual, 4);
// 圆点顺序：对话第 1/2 天、embedding 第 1/2 天。
if (!(sharedPoints[1] >= sharedPoints[0])) throw new Error("shared axis should flatten embedding");
// 同一天 embedding 的峰值点在双轴下应离开共用轴底部。
if (!(dualPoints[2] < sharedPoints[2])) throw new Error("secondary axis should lift embedding");
if (!dual.includes("2k")) throw new Error("secondary axis label missing");
if (!dual.includes("200M")) throw new Error("primary axis label missing");
if (!dual.includes("stroke-dasharray=\"4 4\"")) throw new Error("embedding series must stay dashed");
const rightX = Number(dual.match(/<text x="(\d+)"[^>]*text-anchor="start"/)[1]);
if (420 - rightX < 40) throw new Error("right axis label can overflow the svg");
const dualLegend = ctx.usageLegend(wideTok, true);
if (!dualLegend.includes("对话 token（左轴）") || !dualLegend.includes("embedding token（右轴）")) throw new Error("legend must identify axes");
if (!dual.includes('aria-label="用量趋势；左轴：对话 token；右轴：embedding token"')) throw new Error("svg must expose axis mapping");
// 主序列有数、embedding 全零：页面自动判断与显式 secondaryAxis 都不应画右轴或预留右边距。
const emptyEmbedding = wideTok.map(s => ({ ...s, values: s.embedding ? [0, 0] : s.values }));
const emptyExplicit = ctx.usageChart(wideRows, emptyEmbedding, true);
const emptyAuto = ctx.usageChartForSeries(wideRows, emptyEmbedding);
if (ctx.usageHasSecondaryAxis(emptyEmbedding)) throw new Error("zero embedding must not advertise a second axis");
const emptyLegend = ctx.usageLegend(emptyEmbedding, ctx.usageHasSecondaryAxis(emptyEmbedding));
if (emptyLegend.includes("（左轴）") || emptyLegend.includes("（右轴）")) throw new Error("single-axis legend must not label axes");
for (const [name, candidate] of [["explicit", emptyExplicit], ["auto", emptyAuto]]) {
  if (candidate.includes('text-anchor="start"')) throw new Error(name + " zero embedding should not open a second axis");
  const xs = Array.from(candidate.matchAll(/<circle[^>]*cx="([^"]+)"/g)).map(m => Number(m[1]));
  const baseXs = Array.from(shared.matchAll(/<circle[^>]*cx="([^"]+)"/g)).map(m => Number(m[1]));
  if (xs[0] !== baseXs[0] || xs[1] !== baseXs[1]) throw new Error(name + " empty secondary axis must not reserve margin");
}
const oneRow = [{ date: "2026-12-01", total: 10, embedding_tokens: 0 }];
const oneTok = [
  { label: "对话 token", color: "#111111", values: [10] },
  { label: "embedding token", color: "#8a8782", dash: true, embedding: true, values: [0] },
];
const oneAuto = ctx.usageChartForSeries(oneRow, oneTok);
if (oneAuto.includes('text-anchor="start"')) throw new Error("single-point zero embedding should not open a second axis");
// 零值必须严格落在零刻度线上，不能抬成正用量或制造假趋势。
const zeroRows = [{ date: "2026-12-01" }, { date: "2026-12-02" }];
const tinyThenZero = [{ label: "对话 token", color: "#111111", values: [0.01, 0] }];
const tinyPoints = pointsOf(ctx.usageChart(zeroRows, tinyThenZero), 2);
if (Math.abs(tinyPoints[1] - 156) > 1e-6) throw new Error("zero point must sit on the zero gridline");
if (!(tinyPoints[1] > tinyPoints[0])) throw new Error("zero must not be drawn above a positive value");
const allZeroPoints = pointsOf(ctx.usageChart(zeroRows, [{ label: "对话 token", color: "#111111", values: [0, 0] }]), 2);
if (allZeroPoints.some(y => Math.abs(y - 156) > 1e-6)) throw new Error("all-zero points must sit on the zero gridline");
const singleZero = pointsOf(ctx.usageChart([zeroRows[0]], [{ label: "对话 token", color: "#111111", values: [0] }]), 1);
if (Math.abs(singleZero[0] - 156) > 1e-6) throw new Error("single zero point must sit on the zero gridline");
"""
        r = subprocess.run(
            [node, "-e", script], input=code, capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr + "\nSTDOUT:\n" + r.stdout
