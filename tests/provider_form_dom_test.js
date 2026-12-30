// provider 表单行为断言：node tests/provider_form_dom_test.js <提取后的页面 JS>
// 由 tests/test_web_layout.py::TestProviderFormJs 调用（无 node 的环境 skip）。
// 覆盖：协议下拉来自后端注册表 / 「获取模型列表」请求体形状 / datalist 渲染 /
// 失败与 409 提示 / 空模型框自动回填 / 编辑已存 provider 用服务端 key 自动拉取。
// 背景：页面 JS 的引号/语法与交互错误 pytest 抓不到，node + DOM shim 是唯一防线。
const fs = require("fs");
const pageJs = fs.readFileSync(process.argv[2], "utf8");

// ---- 按花括号配平提取被测函数（不做等价重写）----
function extract(name) {
  const i = pageJs.indexOf("function " + name + "(");
  if (i < 0) throw new Error("not found: " + name);
  // async 函数要把前缀带上，否则 eval 出来的声明不是 async（await 语法错）
  const start = pageJs.slice(i - 6, i) === "async " ? i - 6 : i;
  let depth = 0;
  for (let j = pageJs.indexOf("{", i); j < pageJs.length; j++) {
    const c = pageJs[j];
    if (c === "{") depth++;
    else if (c === "}" && --depth === 0) return pageJs.slice(start, j + 1);
  }
  throw new Error("unbalanced: " + name);
}

// ---- 最小 DOM shim ----
class El {
  constructor(tag, attrs) {
    this.tagName = tag;
    this.attrs = attrs || {};
    this.id = (attrs || {}).id || "";
    this.children = [];
    this.parent = null;
    this.value = (attrs || {}).value || "";
    this.type = (attrs || {}).type || (tag === "INPUT" ? "text" : "");
    this.style = {};
    this.innerHTML = "";
    this.textContent = "";
    this.onclick = null;
    this.listeners = {};
  }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  dispatch(t, ev) {
    const h = this["on" + t];
    if (typeof h === "function") h(ev || { target: this });
    (this.listeners[t] || []).forEach(fn => fn(ev || { target: this }));
  }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  remove() {
    if (!this.parent) return;
    const i = this.parent.children.indexOf(this);
    if (i >= 0) this.parent.children.splice(i, 1);
    this.parent = null;
  }
}
const body = new El("BODY", {});
function parseAttrs(s) {
  const attrs = {};
  const pairRe = /([\w-]+)\s*=\s*"([^"]*)"/g;
  let a;
  while ((a = pairRe.exec(s))) attrs[a[1]] = a[2];
  return attrs;
}
function buildFromHtml(html) {
  const out = [];
  // select 整体解析：需要知道哪个 option 是 selected
  const selectRe = /<select\b([^>]*)>([\s\S]*?)<\/select>/g;
  let m;
  while ((m = selectRe.exec(html))) {
    const el = new El("SELECT", parseAttrs(m[1]));
    const optRe = /<option\b([^>]*)>/g;
    let o;
    let first = null;
    let selected = null;
    while ((o = optRe.exec(m[2]))) {
      const attrs = parseAttrs(o[1]);
      if (first === null) first = attrs.value || "";
      if (/\bselected\b/.test(o[1])) selected = attrs.value || "";
    }
    el.value = selected !== null ? selected : (first || "");
    out.push(el);
  }
  const tagRe = /<(input|button|textarea|datalist|span|div)\b([^>]*)>/g;
  while ((m = tagRe.exec(html))) {
    out.push(new El(m[1].toUpperCase(), parseAttrs(m[2])));
  }
  return out;
}
const docShim = { body: body };
docShim.getElementById = function (id) {
  let found = null;
  const walk = n => n.children.forEach(c => { if (c.id === id) found = c; walk(c); });
  walk(this.body);
  return found;
};
body.insertAdjacentHTML = function (_pos, html) {
  buildFromHtml(html).forEach(el => this.appendChild(el));
};
globalThis.document = docShim;

// ---- 页面依赖的桩 ----
let lastSettings = { llm: { protocols: [
  { value: "openai", label: "OpenAI 兼容（/chat/completions）" },
  { value: "anthropic", label: "Anthropic Messages（/v1/messages）" },
  { value: "gemini", label: "Google Gemini（generateContent）" },
  { value: "ollama", label: "Ollama 原生（/api/chat）" },
], providers: [] } };
let posts = [];
let responses = [];
let toasts = [];
let busyCalls = [];
let savedOnSave = null;
globalThis.esc = s => String(s);
globalThis.chip = () => "";
globalThis.rowActsMenu = buttons => buttons;
globalThis.toast = (msg, kind) => { toasts.push(msg); };
globalThis.field = (label, html, _hint) => html;
globalThis.openModal = (title, html, onSave) => {
  docShim.body.children.slice().forEach(c => c.remove());
  body.insertAdjacentHTML("beforeend", html);
  savedOnSave = onSave;
};
globalThis.closeModal = () => { docShim.body.children.slice().forEach(c => c.remove()); };
globalThis.load = async () => {};
globalThis.setBusy = (btn, text) => { busyCalls.push(text); return () => {}; };
globalThis.doPost = async (url, bodyObj) => {
  posts.push({ url: url, body: bodyObj });
  const next = responses.shift();
  if (!next) throw new Error("no queued response");
  return next;
};
let providerPosts = [];
globalThis.providerPost = async bodyObj => {
  providerPosts.push(bodyObj);
  return { ok: true };
};

eval(extract("providerProtocols"));
eval(extract("providerFetchModels"));
eval(extract("providerEdit"));
eval(extract("providerList"));
eval(extract("providerPanel"));
eval(extract("providerMove"));

let pass = 0, fail = 0;
function check(name, cond) {
  if (cond) { pass++; console.log("  ok  " + name); }
  else { fail++; console.log("FAIL  " + name); }
}
const get = id => docShim.getElementById(id);
const protocolValues = () => {
  // select 的 option 集合从渲染出的 HTML 里数：shim 只保留 selected 值
  return get("pvProtocol") ? get("pvProtocol").value : null;
};

(async () => {
  // 1) 协议选项来自后端注册表
  const reg = providerProtocols();
  check("1a 注册表四项齐全", reg.map(o => o.value).join(",") === "openai,anthropic,gemini,ollama");
  check("1b label 来自后端", reg[2].label === "Google Gemini（generateContent）");
  const keep = lastSettings;
  lastSettings = { llm: {} };
  check("1c 后端没给时回退两项", providerProtocols().map(o => o.value).join(",") === "openai,anthropic");
  lastSettings = keep;

  // 1d/1e) 面板底部提示列出的协议也来自注册表
  const panelHtml = providerPanel({ llm: { providers: [], protocols: keep.llm.protocols } });
  check("1d 面板提示列出四种协议",
    panelHtml.includes("OpenAI 兼容 / Anthropic Messages / Google Gemini / Ollama 原生"));
  const panelFallback = providerPanel({ llm: { providers: [] } });
  check("1e 面板提示回退两项", panelFallback.includes("OpenAI 兼容 / Anthropic Messages；key 只写不回显"));
  const orderedPanel = providerPanel({ llm: { active_id: "act", providers: [
    { id: "act", name: "Act", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
    { id: "s1", name: "S1", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
    { id: "s2", name: "S2", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
  ] } });
  check("1f active 行不显示移动按钮", !orderedPanel.includes('data-provider-action="move" data-pid="act"'));
  check("1g 首个 standby 不能上移越过 active", !orderedPanel.includes('data-provider-action="move" data-pid="s1" data-dir="-1"'));

  const unorderedProviders = [
    { id: "s1", name: "S1", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
    { id: "s2", name: "S2", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
    { id: "act", name: "Act", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
    { id: "s3", name: "S3", protocol: "openai", endpoint: "", model: "m", key_set: true, enabled: true },
  ];
  const unorderedPanel = providerPanel({ llm: { active_id: "act", providers: unorderedProviders } });
  check("1h 乱序输入仍按 active-first 展示",
    unorderedPanel.indexOf('data-pid="act"') < unorderedPanel.indexOf('data-pid="s1"'));
  check("1i 乱序输入时 active 仍无移动按钮",
    !unorderedPanel.includes('data-provider-action="move" data-pid="act"'));
  check("1j 乱序输入时首个 standby 无上移",
    !unorderedPanel.includes('data-provider-action="move" data-pid="s1" data-dir="-1"'));
  lastSettings = { llm: { active_id: "act", providers: unorderedProviders } };
  providerPosts = [];
  await providerMove("s3", -1);
  check("1k 乱序输入时移动先归一化且不跨越 active",
    providerPosts.length === 1 &&
    JSON.stringify(providerPosts[0].ids) === JSON.stringify(["act", "s1", "s3", "s2"]));

  // 2) 新增 provider：表单元素在场，且不会自动打上游
  posts = []; responses = []; busyCalls = [];
  providerEdit("");
  check("2a 协议下拉默认值", protocolValues() === "openai");
  check("2b 模型输入框绑定 datalist", get("pvModel").attrs.list === "pvModelList");
  check("2c datalist / 按钮 / 提示在场",
    !!get("pvModelList") && !!get("pvFetch") && !!get("pvModelsHint"));
  check("2d 新增时不自动请求", posts.length === 0);

  // 3) 没填端点点按钮：不发请求，只提示
  await get("pvFetch").onclick();
  check("3a 缺端点不发请求", posts.length === 0);
  check("3b 缺端点有提示", get("pvModelsHint").textContent.includes("先填端点"));

  // 4) 正常拉取：请求体形状 + datalist 渲染 + 空模型框回填
  get("pvEndpoint").value = "https://api.x/v1";
  get("pvKey").value = "sk-form";
  get("pvProtocol").value = "gemini";
  responses.push({ status: 200, data: { ok: true, models: ["gemini-2.0-flash", "gemini-2.5-pro"], detail: "" } });
  const models = await get("pvFetch").onclick();
  check("4a 发起一次 models 请求", posts.length === 1 && posts[0].url === "api/settings/llm/providers");
  check("4b 请求体形状", JSON.stringify(posts[0].body) === JSON.stringify({
    action: "models",
    provider: { protocol: "gemini", endpoint: "https://api.x/v1", api_key: "sk-form" },
  }));
  check("4c 新增不带 id", !("id" in posts[0].body));
  check("4d datalist 渲染两个 option",
    get("pvModelList").innerHTML === '<option value="gemini-2.0-flash"></option><option value="gemini-2.5-pro"></option>');
  check("4e 提示数量", get("pvModelsHint").textContent.includes("2"));
  check("4f 空模型框回填第一个", get("pvModel").value === "gemini-2.0-flash");
  check("4g 返回值", Array.isArray(models) && models.length === 2);
  check("4h 按钮进入忙碌态", busyCalls.length === 1);

  // 5) 模型框已有值时不覆盖
  get("pvModel").value = "我选的";
  responses.push({ status: 200, data: { ok: true, models: ["other"], detail: "" } });
  await get("pvFetch").onclick();
  check("5a 已有模型名不被覆盖", get("pvModel").value === "我选的");

  // 6) 409（H2）：改端点/协议未给新 key
  get("pvKey").value = "";
  responses.push({ status: 409, data: { detail: "provider_key_required_for_endpoint_change" } });
  const none = await get("pvFetch").onclick();
  check("6a 409 返回 null", none === null);
  check("6b 409 提示需新 key", get("pvModelsHint").textContent.includes("新的 API key"));

  // 7) 上游失败（ok:false）：提示 detail，datalist 不被清空
  responses.push({ status: 200, data: { ok: false, models: [], detail: "获取模型列表失败：HTTP 401" } });
  await get("pvFetch").onclick();
  check("7a 失败提示 detail", get("pvModelsHint").textContent.includes("401"));
  check("7b 失败不覆盖 datalist", get("pvModelList").innerHTML.includes("other"));

  // 8) 编辑已存 provider（key_set）：打开即用服务端 key 拉一次，表单不回显 key
  lastSettings = { llm: { protocols: keep.llm.protocols, providers: [
    { id: "main", name: "Main", protocol: "ollama", endpoint: "http://127.0.0.1:11434",
      model: "qwen2.5:7b", key_set: true, enabled: true, temperature: null, max_tokens: null },
  ] } };
  posts = []; responses = []; providerPosts = [];
  responses.push({ status: 200, data: { ok: true, models: ["qwen2.5:7b", "llama3.1:8b"], detail: "" } });
  providerEdit("main");
  check("8a 协议选中已存值", protocolValues() === "ollama");
  check("8b 打开即自动拉取", posts.length === 1);
  check("8c 自动请求带 id、不带 key", posts[0].body.id === "main" && !("api_key" in posts[0].body.provider));
  check("8d 自动请求用已存端点/协议",
    posts[0].body.provider.endpoint === "http://127.0.0.1:11434" && posts[0].body.provider.protocol === "ollama");
  check("8e key 框为空（不回显）", get("pvKey").value === "");
  check("8f 已有模型名保持", get("pvModel").value === "qwen2.5:7b");

  // 9) 保存路径不受影响：仍走 providerPost({action:"save", provider})
  get("pvName").value = "Main2";
  await savedOnSave();
  check("9a 保存请求一条", providerPosts.length === 1 && providerPosts[0].action === "save");
  check("9b 保存体带协议/端点/模型",
    providerPosts[0].provider.protocol === "ollama" &&
    providerPosts[0].provider.endpoint === "http://127.0.0.1:11434" &&
    providerPosts[0].provider.model === "qwen2.5:7b" &&
    providerPosts[0].provider.id === "main");

  // 10) 已存协议不在注册表里（脏数据）也保留
  lastSettings = { llm: { protocols: [{ value: "openai", label: "OpenAI 兼容（/chat/completions）" }], providers: [
    { id: "old", name: "Old", protocol: "legacy", endpoint: "http://h", model: "m", key_set: false, enabled: true },
  ] } };
  posts = []; responses = [];
  providerEdit("old");
  check("10a 未知协议保留为选项", protocolValues() === "legacy");
  check("10b 无 key 不自动拉取", posts.length === 0);

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
