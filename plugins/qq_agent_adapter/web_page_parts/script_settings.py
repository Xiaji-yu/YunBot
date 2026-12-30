"""管理页面 JavaScript：设置项浏览、编辑与写入流程。"""

_SETTINGS = r"""/* ---- 设置视图：只读展示当前生效配置；受控写入面板（D2-1）---- */
function mono(s) {
  return '<span class="mono">' + esc(s === null || s === undefined || s === "" ? "—" : s) + "</span>";
}
function boolRow(k, v) {
  if (v === null || v === undefined) return row(k, "—");
  return row(k, v ? chip("开启", "chip--ink") : "关闭");
}
let SETTINGS_INDEX = new Map();
function indexSettings(d) {
  const m = new Map();
  const put = items => (items || []).forEach(it => m.set(it.key, it));
  ((d.settings || {}).groups || []).forEach(g => put(g.items));
  ((d.config || {}).groups || []).forEach(g => put(g.items));
  SETTINGS_INDEX = m;
}
function fmtSetting(it) {
  // 凭据只回「是否已设置」：值永不出后端，页面不显示长度/末位等任何片段
  if (it.secret) return it.is_set ? "••••••" : "（未设置）";
  const v = it.value;
  if (v === null || v === undefined) return it.default ? "（未设置，默认 " + it.default + "）" : "（未设置）";
  if (Array.isArray(v)) return v.length ? v.join(",") : "（空）";
  if (String(v) === "") return it.default ? "（空，默认 " + it.default + "）" : "（空）";
  return String(v);
}
function settingRow(it, cluster) {
  const isGate = cluster && cluster.gate_key === it.key;
  const locked = cluster && !cluster.enabled && !isGate;
  // live 只表达生效时机（即时/重启），可写与否由 writable（含 env 缺失只读）决定。
  const eff = it.live ? chip("即时生效", "chip--ink") : chip("重启生效", "chip--hatch");
  const danger = it.risk === "danger" ? chip("危险", "chip--alert") : "";
  const itemReadonly = it.writable === false;
  const ro = it.legacy
    ? chip("已迁移", "chip--muted")
    : (itemReadonly ? chip("只读", "chip--muted") : "");
  const legacyHint = it.legacy
    ? '<span class="row__v--muted" style="font-size:11px">已迁移 → Providers（此处等同改 .env）</span>'
    : "";
  const envRoHint = (!locked && itemReadonly && (!it.scope || it.scope === "env"))
    ? '<span class="row__v--muted" style="font-size:11px">无 .env 只读（挂载 .env 或设 AGENT_ENV_FILE）</span>'
    : "";
  const btn = (locked || itemReadonly)
    ? '<span class="row__v--muted" style="font-size:11px">' + (locked ? "簇已关闭" : "只读") + '</span>'
    : '<button type="button" class="btn" data-setting-key="' + esc(it.key) + '"><span>编辑</span></button>';
  const hay = (it.key + " " + (it.label || "") + " " + (it.description || "")).toLowerCase();
  // 危险键的影响说明与确认弹窗同源（后端 _write_warning），行内先给一行，避免"点了才知道"
  const warn = it.warning
    ? '<span class="wrow__warn">' + esc(it.warning) + "</span>"
    : "";
  // wrow--set：窄屏下由 CSS 重排成「标签 + chips / 值 / 按钮」三段（见 @media 640px）
  const rowOpen = locked
    ? '<div class="wrow srow wrow--set is-locked" data-k="'
    : '<div class="wrow srow wrow--set" data-k="';
  return rowOpen + esc(hay) + '">' +
    '<span class="wk"><b>' + esc(it.label || it.key) + '</b> ' +
    '<span style="color:var(--muted)">' + esc(it.key) + '</span>' +
    '<span style="color:var(--muted);font-size:11px">' + esc(it.description || "") + "</span>" +
    warn + "</span>" +
    '<span class="wrow__side">' +
    '<span class="wrow__chips">' + eff + danger + ro + '</span>' +
    '<span class="mono wrow__val">' + esc(fmtSetting(it)) + '</span>' +
    '<span class="wrow__act">' + legacyHint + envRoHint + btn + '</span></span></div>';
}
function writeFailureText(data) {
  const d = data || {};
  const reason = d.reason || d.detail || "";
  if (reason === "env_file_missing") {
    return "未找到 .env 文件，环境变量写面当前只读；请挂载 .env 文件，或设置 AGENT_ENV_FILE 指向 .env 文件后重启容器。config.yaml 与 Provider 写面不受影响。";
  }
  if (reason === "env_file_is_symlink") {
    return ".env 是符号链接，环境变量写面当前只读；请挂载普通 .env 文件，或设置 AGENT_ENV_FILE 指向普通文件后重启容器。config.yaml 与 Provider 写面不受影响。";
  }
  if (reason === "read_only") return "该设置项当前只读，不可通过 Web 修改。";
  return d.detail || JSON.stringify(d);
}
// 动态键只进转义后的 data 属性，点击统一委托，避免 inline handler 拼接注入。
function bindSettingRowActions(id = "clusterPanel") {
  const box = document.getElementById(id);
  if (!box) return;
  box.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-setting-key]");
    if (!btn || !box.contains(btn)) return;
    editKey(btn.getAttribute("data-setting-key") || "");
  });
}
function toast(msg, kind) {
  let wrap = document.getElementById("toasts");
  if (!wrap) {
    document.body.insertAdjacentHTML("beforeend", '<div id="toasts" class="toast-wrap"></div>');
    wrap = document.getElementById("toasts");
  }
  const el = document.createElement("div");
  el.className = "toast " + (kind === "err" ? "toast--err" : "toast--ok");
  el.textContent = String(msg);
  wrap.appendChild(el);
  setTimeout(() => {
    el.classList.add("toast--out");
    setTimeout(() => el.remove(), 240);
  }, 2800);
}
function flashRow(pid) {
  const el = document.querySelector('[data-pid="' + pid + '"]');
  if (!el) return;
  el.classList.add("srow--flash");
  setTimeout(() => el.classList.remove("srow--flash"), 1600);
}
function setBusy(btn, text) {
  if (!btn) return () => {};
  const html = btn.innerHTML;
  btn.classList.add("btn--busy");
  btn.innerHTML = "<span>" + text + "</span>";
  return () => {
    btn.classList.remove("btn--busy");
    btn.innerHTML = html;
  };
}
async function doPost(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + tok() },
    body: JSON.stringify(body),
  });
  return { status: r.status, data: await r.json().catch(() => ({})) };
}
// 列表行操作收进右侧「⋯」菜单（折叠后不在行内排开）。按钮仍留在同一
// 容器里，data-* 委托与 inline onclick 都不受影响；开关由 bindRowActsMenus
// 统一处理（点外部 / 选中任一项 / ESC 收起）。
function rowActsMenu(buttons) {
  return '<span class="rowacts">' +
    '<button type="button" class="btn rowacts__toggle" data-rowacts-toggle ' +
      'aria-expanded="false" aria-label="更多操作" title="更多操作"><span>⋯</span></button>' +
    '<span class="rowacts__menu">' + buttons + '</span>' +
    "</span>";
}
function closeRowActs() {
  document.querySelectorAll(".rowacts--open").forEach((el) => {
    el.classList.remove("rowacts--open");
    const t = el.querySelector("[data-rowacts-toggle]");
    if (t) t.setAttribute("aria-expanded", "false");
  });
}
// 只认仍在文档里的展开菜单：节点被别处重写掉后 querySelector 自然落空，
// 不会让轮询永久停摆。
function rowActsOpen() {
  return Boolean(document.querySelector(".rowacts--open"));
}
function bindRowActsMenus() {
  document.addEventListener("click", (event) => {
    const toggle = event.target.closest("[data-rowacts-toggle]");
    if (toggle) {
      const acts = toggle.closest(".rowacts");
      if (!acts) return;
      const open = !acts.classList.contains("rowacts--open");
      closeRowActs();
      if (open) {
        acts.classList.add("rowacts--open");
        toggle.setAttribute("aria-expanded", "true");
      }
      return;
    }
    // 点菜单外的任意位置收起；菜单内动作执行后也收起（失败提示留在页面）
    if (!event.target.closest(".rowacts__menu")) closeRowActs();
    else if (event.target.closest(".rowacts__menu button")) closeRowActs();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeRowActs();
  });
}
function providerList(l) {
  const ps = (l && l.providers) || [];
  const activeId = (l && l.active_id) || "";
  const activeIndex = ps.findIndex(p => p.id === activeId);
  return activeIndex > 0
    ? [ps[activeIndex], ...ps.slice(0, activeIndex), ...ps.slice(activeIndex + 1)]
    : ps.slice();
}
function providerPanel(d) {
  const l = d.llm || {};
  const ps = providerList(l);
  const activeId = l.active_id || "";
  const activeAtTop = ps.length > 0 && ps[0].id === activeId;
  const rows = ps.map((p, i) => {
    const cur = p.id === activeId;
    const canUp = !cur && i > (activeAtTop ? 1 : 0);
    const canDown = !cur && i < ps.length - 1;
    const pid = esc(p.id);
    const meta = esc(p.protocol) + " · " + esc(p.endpoint || "") + " · " + esc(p.model) +
      (p.key_set ? " · key 已设置" : " · 无 key") + (p.enabled ? "" : " · 已停用");
    return '<div class="wrow" data-pid="' + pid + '"><span class="wk"><b>' + esc(p.name) + '</b> ' +
      '<span style="color:var(--muted)">' + pid + '</span>' +
      '<span style="color:var(--muted);font-size:11px">' + meta + '</span></span>' +
      rowActsMenu(
        (cur ? chip("当前", "chip--ink")
          : (p.enabled
            ? '<button type="button" class="btn" data-provider-action="set_active" data-pid="' + pid + '"><span>设为主</span></button>'
            : chip("已停用", "chip--muted"))) +
        '<button type="button" class="btn" data-provider-action="test" data-pid="' + pid + '"><span>测试</span></button>' +
        '<button type="button" class="btn" data-provider-action="edit" data-pid="' + pid + '"><span>编辑</span></button>' +
        (canUp ? '<button type="button" class="btn" data-provider-action="move" data-pid="' + pid + '" data-dir="-1"><span>↑</span></button>' : '') +
        (canDown ? '<button type="button" class="btn" data-provider-action="move" data-pid="' + pid + '" data-dir="1"><span>↓</span></button>' : '') +
        '<button type="button" class="btn btn--danger" data-provider-action="delete" data-pid="' + pid + '"><span>删除</span></button>') +
      "</div>";
  }).join("");
  // 协议清单来自后端注册表（settings.llm.protocols），新增协议不用再改页面
  const protoLabels = (l.protocols || []).filter(o => o && o.value).map(o => String(o.label || o.value));
  const protoNames = (protoLabels.length ? protoLabels : ["OpenAI 兼容", "Anthropic Messages"])
    .map(s => s.split("（")[0].trim()).join(" / ");
  return '<div class="sgrp-h">LLM Providers（' + ps.length + '）</div>' +
    (rows || '<div class="row row__v--muted">尚未配置 provider</div>') +
    '<div class="wrow"><span class="wk">新增 provider' +
    '<span style="color:var(--muted);font-size:11px">' + esc(protoNames) + '；key 只写不回显</span></span>' +
    '<button type="button" class="btn btn--solid" data-provider-action="edit"><span>新增</span></button></div>';
}
// LLM/搜索源共用 modelView 委托；data-pid 已转义，浏览器读回原始 id。
function bindProviderPanelActions() {
  const view = document.getElementById("modelView");
  if (!view) return;
  view.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-provider-action],button[data-search-action]");
    if (!btn || !view.contains(btn)) return;
    const id = btn.getAttribute("data-pid") || "";
    const providerAction = btn.getAttribute("data-provider-action");
    if (providerAction) {
      if (providerAction === "test") providerTest(event, id);
      else if (providerAction === "edit") providerEdit(id);
      else if (providerAction === "move") providerMove(id, Number(btn.getAttribute("data-dir")));
      else if (providerAction === "set_active" || providerAction === "delete") providerAct(event, providerAction, id);
      return;
    }
    const searchAction = btn.getAttribute("data-search-action");
    if (searchAction === "test") searchProviderTest(event, id);
    else if (searchAction === "edit") searchProviderEdit(id);
    else if (searchAction === "move") searchProviderMove(id, Number(btn.getAttribute("data-dir")));
    else if (searchAction === "delete") searchProviderAct(event, searchAction, id);
  });
}
async function providerPost(body) {
  let res = await doPost("api/settings/llm/providers", body);
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return null;
  }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog(
      "确认 " + (res.data.action || "provider") + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(res.data.action || "provider") + "</span>" +
        '<div class="mfield__hint">' + esc(JSON.stringify(pv)) + "</div>" +
        '<div class="mfield__hint">key 不回显</div></div>',
      "确认");
    if (!ok) return null;
    res = await doPost("api/settings/llm/providers", {
      ...body,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) {
      toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
      return null;
    }
  }
  return res.data;
}
async function providerTest(ev, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "测试中…");
  const res = await doPost("api/settings/llm/providers", { action: "test", id: id });
  done();
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  toast(res.data.ok ? "连接正常：" + id : res.data.detail, res.data.ok ? "ok" : "err");
}
async function providerAct(ev, action, id) {
  const ps = (lastSettings.llm || {}).providers || [];
  const p = ps.find(x => x.id === id);
  const label = p ? (p.name + " / " + p.model) : id;
  const verb = action === "set_active" ? "切换中…" : action === "delete" ? "删除中…" : "保存中…";
  const done = setBusy(ev && ev.target && ev.target.closest("button"), verb);
  const data = await providerPost({ action: action, id: id, expected_rev: action === 'delete' ? p?.revision : undefined });
  done();
  if (!data || !data.ok) return;
  await load();
  if (action === "set_active") {
    toast("已切换主模型 → " + label);
    flashRow(id);
  } else if (action === "delete") {
    toast("已删除 provider：" + id);
  } else {
    toast("已更新 provider：" + id);
  }
}
async function providerMove(id, dir) {
  const l = lastSettings.llm || {};
  const ps = providerList(l);
  const ids = ps.map(p => p.id);
  const activeIndex = ids.indexOf(l.active_id || "");
  const i = ids.indexOf(id), j = i + dir;
  if (i < 0 || j < 0 || j >= ids.length || i === activeIndex || j === activeIndex) return;
  const tmp = ids[i]; ids[i] = ids[j]; ids[j] = tmp;
  const data = await providerPost({ action: "reorder", ids: ids });
  if (data && data.ok) { await load(); toast("已更新 provider 顺序"); }
}
let modalOnSave = null;
let modalResolve = null;
// 被 confirmDialog 暂存的编辑框（DOM 节点摘下存内存，事件与已填值都在）。
// 确认取消/动作失败时原样恢复——「保存前弹确认，取消后表单还在」。
let _stashedModal = null;
// 打开编辑框时的输入快照 + 恢复后的强制脏标记（未保存内容回来了就是脏的）
let _modalSnapshot = "";
let _modalForceDirty = false;
function _removeModal() {
  const m = document.getElementById("modalMask");
  if (m) m.remove();
}
function _collectModalInputs() {
  const m = document.getElementById("modalMask");
  if (!m) return "";
  return JSON.stringify(
    [...m.querySelectorAll("input,select,textarea")].map(el =>
      el.type === "checkbox" || el.type === "radio" ? el.checked : el.value
    )
  );
}
function _snapshotModal() {
  _modalSnapshot = _collectModalInputs();
  _modalForceDirty = false;
}
function _modalDirty() {
  return _modalForceDirty || _collectModalInputs() !== _modalSnapshot;
}
function closeModal() {
  // 关闭当前 modal。若当前是**确认框**且有暂存的编辑框（confirmDialog 打开时
  // 摘下的），恢复它——取消确认 = 回到编辑现场，带着已填的值；若当前是
  // **编辑框**自身（用户取消/保存成功后的收尾），暂存一并丢弃。
  const isConfirm = modalResolve !== null;
  _removeModal();
  modalOnSave = null;
  const r = modalResolve;
  modalResolve = null;
  if (r) r(false);
  if (isConfirm) _restoreStashed();
  else { _stashedModal = null; _modalForceDirty = false; }
}
function _restoreStashed() {
  if (!_stashedModal) return;
  // DOM 节点从内存挂回：事件监听与用户已填的输入值原样保留
  document.body.appendChild(_stashedModal.node);
  modalOnSave = _stashedModal.onSave;
  _bindModalSave();
  _modalForceDirty = true; // 恢复回来的就是「填过还没保存」的内容
  _stashedModal = null;
}
function confirmDialog(title, body, label) {
  // 纯确认对话框（防手滑 + 展示 old/new）：2FA 已前移到登录，写操作本身的
  // 门禁是登录签发的会话凭证 + 后端 challenge 绑定值（防确认框与实际写入
  // 不一致），这里不再收验证码。
  // 若当前开着编辑框：摘下暂存而非销毁——确认取消（closeModal）或失败后
  // 编辑框都会原样回来；确认成功则先恢复、由调用方成功后 closeModal 收尾
  // （用户全程看着自己的编辑在场，不会「莫名消失」）。
  return new Promise(resolve => {
    const editing = document.getElementById("modalMask");
    if (editing && modalOnSave) {
      editing.remove();
      _stashedModal = { node: editing, onSave: modalOnSave };
      modalOnSave = null;
    } else {
      _removeModal();
    }
    modalResolve = resolve;
    document.body.insertAdjacentHTML("beforeend",
      '<div id="modalMask" class="modal-mask"><div class="modal">' +
        '<div class="modal__hd mono">' + esc(title) + "</div>" +
        '<div class="modal__bd">' + body + "</div>" +
        '<div class="modal__ft">' +
          '<button class="btn" onclick="closeModal()"><span>取消</span></button>' +
          '<button class="btn btn--solid" id="modalOk"><span>' + esc(label || "确认") + "</span></button>" +
        "</div></div></div>");
    // modal 语义：只能通过按钮操作。点蒙层不关闭——误触蒙层丢掉已填表单
    // 是实测踩过的坑（2026-10-31 管理员反馈）。
    document.getElementById("modalOk").onclick = () => {
      _removeModal();
      modalOnSave = null;
      const r = modalResolve;
      modalResolve = null;
      _restoreStashed();
      if (r) r(true);
    };
  });
}
function openModal(title, body, onSave) {
  closeModal();
  // 防御：切换编辑框时废弃任何未消费的暂存（正常路径到不了这里还带着
  // stash——mask 全屏遮挡下点不到页面按钮；留着会在恢复时出现双 modalMask）
  _stashedModal = null;
  document.body.insertAdjacentHTML("beforeend",
    '<div id="modalMask" class="modal-mask"><div class="modal">' +
      '<div class="modal__hd mono">' + esc(title) + "</div>" +
      '<div class="modal__bd">' + body + "</div>" +
      '<div class="modal__ft">' +
        // P2：取消单击即关。旧口径是脏状态要点两次「取消」，把误触成本转嫁给
        // 填了一半的用户；防误触改由「点蒙层不关 + ESC 脏检查」承担（确认框的
        // 取消本来就是 closeModal()，两处口径就此统一）。
        '<button class="btn" onclick="closeModal()"><span>取消</span></button>' +
        '<button class="btn btn--solid" id="modalSave"><span>保存</span></button>' +
      "</div></div></div>");
  // 同上：点蒙层不关闭（modal 必须经按钮关闭）
  modalOnSave = onSave;
  _snapshotModal();
  _bindModalSave();
}
function _bindModalSave() {
  const btn = document.getElementById("modalSave");
  if (btn) btn.onclick = async () => {
    if (modalOnSave) await modalOnSave();
  };
}
function field(label, html, hint) {
  return '<div class="mfield"><span class="mfield__label">' + esc(label) + "</span>" + html +
    (hint ? '<div class="mfield__hint">' + esc(hint) + "</div>" : "") + "</div>";
}
// 协议下拉的选项来自后端注册表（settings.llm.protocols）；后端没给时回退两项，
// 保证旧数据/旧响应下表单仍可用。
function providerProtocols() {
  const list = ((lastSettings.llm || {}).protocols) || [];
  const out = list
    .filter(o => o && o.value)
    .map(o => ({ value: String(o.value), label: String(o.label || o.value) }));
  return out.length ? out : [
    { value: "openai", label: "OpenAI 兼容（/chat/completions）" },
    { value: "anthropic", label: "Anthropic Messages（/v1/messages）" },
  ];
}
// 拉取端点的模型列表：只读动作（不需两段确认），服务端只用 key 去请求上游，
// 响应只回白名单过滤后的模型 id，不回显上游响应体。
async function providerFetchModels(id) {
  const hint = document.getElementById("pvModelsHint");
  const list = document.getElementById("pvModelList");
  const modelInput = document.getElementById("pvModel");
  const protocolEl = document.getElementById("pvProtocol");
  const endpointEl = document.getElementById("pvEndpoint");
  const keyEl = document.getElementById("pvKey");
  const say = text => { if (hint) hint.textContent = text; };
  if (!protocolEl || !endpointEl) return null;
  const endpoint = endpointEl.value.trim();
  if (!endpoint) { say("先填端点，再获取模型列表"); return null; }
  const provider = { protocol: protocolEl.value, endpoint: endpoint };
  const key = keyEl ? keyEl.value : "";
  if (key) provider.api_key = key;
  const body = { action: "models", provider: provider };
  if (id) body.id = id;
  const btn = document.getElementById("pvFetch");
  const done = setBusy(btn, "获取中…");
  let res;
  try {
    res = await doPost("api/settings/llm/providers", body);
  } finally {
    done();
  }
  if (res.status !== 200) {
    const detail = res.data.detail || JSON.stringify(res.data);
    say("失败：" + (detail === "provider_key_required_for_endpoint_change"
      ? "改了端点或协议，需同时填入新的 API key" : detail));
    return null;
  }
  if (!res.data.ok) { say(res.data.detail || "获取模型列表失败"); return null; }
  const models = res.data.models || [];
  if (list) list.innerHTML = models.map(m => '<option value="' + esc(m) + '"></option>').join("");
  if (modelInput && !modelInput.value.trim() && models.length) modelInput.value = models[0];
  say(models.length ? "已获取 " + models.length + " 个模型，可下拉选择或直接输入" : "端点未返回模型");
  return models;
}
function providerEdit(id) {
  const ps = (lastSettings.llm || {}).providers || [];
  const p = ps.find(x => x.id === id) ||
    { name: "", protocol: "openai", endpoint: "", model: "", enabled: true, key_set: false, temperature: null, max_tokens: null };
  const sel = (v, want) => (v === want ? " selected" : "");
  // 协议选项来自后端注册表；已存 provider 的协议若不在注册表里（理论上不会）也保留
  const protoOpts = providerProtocols();
  if (p.protocol && !protoOpts.some(o => o.value === p.protocol)) {
    protoOpts.push({ value: p.protocol, label: p.protocol });
  }
  const body =
    field("展示名", '<input id="pvName" class="mfield__input" value="' + esc(p.name) + '">') +
    field("协议",
      '<select id="pvProtocol" class="mfield__sel">' +
        protoOpts.map(o =>
          '<option value="' + esc(o.value) + '"' + sel(p.protocol, o.value) + ">" + esc(o.label) + "</option>").join("") +
      "</select>") +
    field("端点", '<input id="pvEndpoint" class="mfield__input" value="' + esc(p.endpoint || "") + '" placeholder="https://api.stepfun.com/v1">') +
    field("模型名",
      '<input id="pvModel" class="mfield__input" list="pvModelList" value="' + esc(p.model) +
        '" placeholder="可直接输入，或获取后下拉选择">' +
      '<datalist id="pvModelList"></datalist>' +
      '<div style="margin-top:6px">' +
        '<button type="button" class="btn" id="pvFetch"><span>获取模型列表</span></button>' +
        '<span id="pvModelsHint" style="color:var(--muted);font-size:11px;margin-left:8px"></span>' +
      "</div>") +
    field("API key",
      '<input id="pvKey" class="mfield__input" type="password" value="" placeholder="' +
        (p.key_set ? "已设置；留空 = 保持不变" : "只写不回显") + '">') +
    field("启用",
      '<select id="pvEnabled" class="mfield__sel">' +
        '<option value="1"' + (p.enabled ? " selected" : "") + ">启用</option>" +
        '<option value="0"' + (!p.enabled ? " selected" : "") + ">停用</option>" +
      "</select>") +
    field("温度（可选）", '<input id="pvTemp" class="mfield__input" value="' + esc(p.temperature == null ? "" : p.temperature) + '" placeholder="留空 = 使用全局默认">') +
    field("max_tokens（可选）", '<input id="pvMaxTokens" class="mfield__input" value="' + esc(p.max_tokens == null ? "" : p.max_tokens) + '" placeholder="留空 = 使用全局默认">');
  openModal(id ? "编辑 Provider · " + p.name : "新增 Provider", body, async () => {
    const name = document.getElementById("pvName").value.trim();
    const protocol = document.getElementById("pvProtocol").value;
    const endpoint = document.getElementById("pvEndpoint").value.trim();
    const model = document.getElementById("pvModel").value.trim();
    const key = document.getElementById("pvKey").value;
    const enabled = document.getElementById("pvEnabled").value === "1";
    const temp = document.getElementById("pvTemp").value.trim();
    const maxTokens = document.getElementById("pvMaxTokens").value.trim();
    if (!name || !endpoint || !model) { toast("展示名 / 端点 / 模型名不能为空", "err"); return; }
    const provider = { name: name, protocol: protocol, endpoint: endpoint, model: model, enabled: enabled };
    if (id) provider.id = id;
    if (key) provider.api_key = key;
    if (temp !== "") provider.temperature = temp;
    if (maxTokens !== "") provider.max_tokens = maxTokens;
    const data = await providerPost({ action: "save", provider: provider, expected_rev: id ? p.revision : undefined });
    if (data && data.ok) {
      closeModal();
      await load();
      toast("已保存 provider：" + name);
    }
  });
  // 模型列表：按钮显式拉取；端点 / key 改完（失焦）自动拉一次；编辑已存
  // provider 且 key 在服务端时打开即拉，省掉一次点击。
  const fetchBtn = document.getElementById("pvFetch");
  if (fetchBtn) fetchBtn.onclick = () => providerFetchModels(id);
  const endpointEl = document.getElementById("pvEndpoint");
  if (endpointEl) endpointEl.addEventListener("change", () => providerFetchModels(id));
  const keyInput = document.getElementById("pvKey");
  if (keyInput) keyInput.addEventListener("change", () => providerFetchModels(id));
  if (id && p.key_set && p.endpoint) providerFetchModels(id);
}
// M3 Embedding 编辑：modal 表单（挂 body 下，不受 5s 轮询清空）。端点/key 是
// 凭据，用密码框只写不回显（留空=保持不变）；保存时逐个走 writeSetting
// （单键 + 两段确认），未改动的非凭据项跳过以减少确认次数。
function embeddingEdit() {
  if (lastSettings.env_write && lastSettings.env_write.writable === false) {
    toast(writeFailureText({ detail: "env_file_missing" }), "err");
    return;
  }
  const emb = ((lastSettings.model_config || {}).embedding) || {};
  const body =
    field("模型名", '<input id="emModel" class="mfield__input" value="' + esc(emb.model || "") + '" placeholder="text-embedding-3-small">') +
    field("维度", '<input id="emDim" class="mfield__input" value="' + esc(emb.dim || "") + '" placeholder="1024">') +
    field("端点", '<input id="emEndpoint" class="mfield__input" type="password" value="" placeholder="' +
      (emb.endpoint_set ? "已设置；留空 = 保持不变" : "https://...（留空走本地 hash 降级）") + '">') +
    field("API Key", '<input id="emKey" class="mfield__input" type="password" value="" placeholder="' +
      (emb.key_set ? "已设置；留空 = 保持不变" : "只写不回显") + '">');
  openModal("编辑 Embedding 配置", body, async () => {
    const model = document.getElementById("emModel").value.trim();
    const dim = document.getElementById("emDim").value.trim();
    const endpoint = document.getElementById("emEndpoint").value.trim();
    const key = document.getElementById("emKey").value.trim();
    // 不提前关框：每个 writeSetting 的确认框会暂存编辑框，任一确认取消都
    // 带原值恢复；全部写成功才在此收尾（旧实现先关框，取消一处就全丢）。
    // 取消任一键即中止剩余（框已带着原值回来，改完可整单重试）
    if (model && model !== (emb.model || "")) { if (!await writeSetting("EMBEDDING_MODEL", model)) return; }
    if (dim && dim !== (emb.dim || "")) { if (!await writeSetting("EMBEDDING_DIM", dim)) return; }
    if (endpoint) { if (!await writeSetting("EMBEDDING_BASE_URL", endpoint)) return; }
    if (key) { if (!await writeSetting("EMBEDDING_API_KEY", key)) return; }
    closeModal();
  });
}
// M4 搜索源 CRUD：多源按顺序 fallback。照搬 provider* 但无 set_active（顺序即
// 优先级），格式下拉动态渲染（数据源 = 后端 model_config.search.formats，
// 即 search_providers.FORMATS 注册表——加格式只改后端）。key 密码框只写不回显。
function searchProviderPanel(d) {
  const s = ((d.model_config || {}).search) || {};
  const ps = s.providers || [];
  const fmtNames = (s.formats || []).map(f => f.value).join(" / ");
  const degraded = s.degraded
    ? '<div class="row" style="color:var(--warn)">search-providers.json 损坏：运行态已回落 ' +
      'env 单源（SEARCH_API_KEY）。请修复或删除该文件后重载。</div>'
    : "";
  const rows = ps.map((p, i) => {
    const pid = esc(p.id);
    const meta = esc(p.format) + " · " + (p.endpoint ? esc(p.endpoint) : "默认端点") +
      (p.key_set ? " · key 已设置" : " · 无 key") + (p.enabled ? "" : " · 已停用");
    return '<div class="wrow" data-pid="' + pid + '"><span class="wk"><b>' + esc(p.name) + '</b> ' +
      '<span style="color:var(--muted)">' + pid + '</span>' +
      '<span style="color:var(--muted);font-size:11px">' + meta + '</span></span>' +
      rowActsMenu(
        (p.enabled ? "" : chip("已停用", "chip--muted")) +
        '<button type="button" class="btn" data-search-action="test" data-pid="' + pid + '"><span>测试</span></button>' +
        '<button type="button" class="btn" data-search-action="edit" data-pid="' + pid + '"><span>编辑</span></button>' +
        (i > 0 ? '<button type="button" class="btn" data-search-action="move" data-pid="' + pid + '" data-dir="-1"><span>↑</span></button>' : '') +
        (i < ps.length - 1 ? '<button type="button" class="btn" data-search-action="move" data-pid="' + pid + '" data-dir="1"><span>↓</span></button>' : '') +
        '<button type="button" class="btn btn--danger" data-search-action="delete" data-pid="' + pid + '"><span>删除</span></button>') +
      "</div>";
  }).join("");
  return '<div class="sgrp-h">搜索源（' + ps.length + '，按顺序 fallback）</div>' +
    degraded +
    (rows || '<div class="row row__v--muted">尚未配置搜索源</div>') +
    '<div class="wrow"><span class="wk">新增搜索源' +
    '<span style="color:var(--muted);font-size:11px">' + esc(fmtNames) + '；key 只写不回显</span></span>' +
    '<button type="button" class="btn btn--solid" data-search-action="edit"><span>新增</span></button></div>';
}
async function searchProviderPost(body) {
  let res = await doPost("api/settings/search/providers", body);
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return null;
  }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog(
      "确认 " + (res.data.action || "搜索源") + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(res.data.action || "搜索源") + "</span>" +
        '<div class="mfield__hint">' + esc(JSON.stringify(pv)) + "</div>" +
        '<div class="mfield__hint">key 不回显</div></div>',
      "确认");
    if (!ok) return null;
    res = await doPost("api/settings/search/providers", {
      ...body,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) {
      toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
      return null;
    }
  }
  return res.data;
}
async function searchProviderTest(ev, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "测试中…");
  const res = await doPost("api/settings/search/providers", { action: "test", id: id });
  done();
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  toast(res.data.ok ? "连接正常：" + id : res.data.detail, res.data.ok ? "ok" : "err");
}
async function searchProviderAct(ev, action, id) {
  const ps = ((lastSettings.model_config || {}).search || {}).providers || [];
  const p = ps.find(x => x.id === id);
  const label = p ? (p.name + " / " + p.format) : id;
  const done = setBusy(ev && ev.target && ev.target.closest("button"), action === "delete" ? "删除中…" : "保存中…");
  const data = await searchProviderPost({ action: action, id: id, expected_rev: p?.revision });
  done();
  if (data && data.ok) {
    await load();
    flashRow(id);
    toast(action === "delete" ? "已删除搜索源：" + label : "已更新搜索源：" + label);
  }
}
async function searchProviderMove(id, dir) {
  const ps = ((lastSettings.model_config || {}).search || {}).providers || [];
  const idx = ps.findIndex(x => x.id === id);
  const j = idx + dir;
  if (idx < 0 || j < 0 || j >= ps.length) return;
  const ids = ps.map(x => x.id);
  [ids[idx], ids[j]] = [ids[j], ids[idx]];
  const data = await searchProviderPost({ action: "reorder", ids: ids });
  if (data && data.ok) { await load(); toast("已更新搜索源顺序"); }
}
function searchProviderEdit(id) {
  const s = ((lastSettings.model_config || {}).search) || {};
  const ps = s.providers || [];
  const p = ps.find(x => x.id === id) ||
    { name: "", format: "bocha", endpoint: "", key_set: false, enabled: true };
  const sel = (v, want) => (v === want ? " selected" : "");
  // 格式下拉数据源 = model_config.search.formats（后端 FORMATS 注册表）；异常
  // 缺失时回落「仅当前值」保证编辑弹窗可用
  const formats = (s.formats && s.formats.length)
    ? s.formats
    : [{ value: p.format, label: p.format }];
  const defaultByFmt = {};
  formats.forEach(f => {
    if (f && f.value) defaultByFmt[f.value] = String(f.default_endpoint || "");
  });
  const fmtHint = f => {
    const url = defaultByFmt[f] || "";
    return "留空使用所选格式的默认端点" + (url ? "：" + esc(url) : "") + "。";
  };
  const fmtOptions = formats.map(f =>
    '<option value="' + esc(f.value) + '"' + sel(p.format, f.value) + ">" +
    esc(f.label || f.value) + "</option>").join("");
  const body =
    field("展示名", '<input id="spName" class="mfield__input" value="' + esc(p.name) + '">') +
    field("格式",
      '<select id="spFormat" class="mfield__sel">' + fmtOptions + "</select>") +
    field("端点（可选）", '<input id="spEndpoint" class="mfield__input" value="' + esc(p.endpoint || "") + '" placeholder="留空用格式默认端点">' +
      '<div class="mfield__hint" id="spFormatHint">' + fmtHint(p.format) + "</div>") +
    field("API key",
      '<input id="spKey" class="mfield__input" type="password" value="" placeholder="' +
        (p.key_set ? "已设置；留空 = 保持不变" : "只写不回显") + '">') +
    field("启用",
      '<select id="spEnabled" class="mfield__sel">' +
        '<option value="1"' + (p.enabled ? " selected" : "") + ">启用</option>" +
        '<option value="0"' + (!p.enabled ? " selected" : "") + ">停用</option>" +
      "</select>");
  openModal(id ? "编辑搜索源 · " + p.name : "新增搜索源", body, async () => {
    const name = document.getElementById("spName").value.trim();
    const format = document.getElementById("spFormat").value;
    const endpoint = document.getElementById("spEndpoint").value.trim();
    const key = document.getElementById("spKey").value;
    const enabled = document.getElementById("spEnabled").value === "1";
    if (!name) { toast("展示名不能为空", "err"); return; }
    const provider = { name: name, format: format, endpoint: endpoint, enabled: enabled };
    if (id) provider.id = id;
    if (key) provider.api_key = key;
    const data = await searchProviderPost({ action: "save", provider: provider, expected_rev: id ? p.revision : undefined });
    if (data && data.ok) {
      closeModal();
      await load();
      toast("已保存搜索源：" + name);
    }
  });
  const fmtSel = document.getElementById("spFormat");
  if (fmtSel && fmtSel.addEventListener) {
    fmtSel.addEventListener("change", () => {
      const hint = document.getElementById("spFormatHint");
      if (hint) hint.innerHTML = fmtHint(fmtSel.value);
    });
  }
}
function clusterBody(c, fromSettings = false) {
  const gate = c.gate_key ? c.items.find(it => it.key === c.gate_key) : null;
  const rest = c.items.filter(it => !gate || it.key !== gate.key);
  const groups = new Map();
  rest.forEach(it => {
    const g = it.group || "其他";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(it);
  });
  if (fromSettings && c.id === "tts") {
    return '<div class="wrow" style="border-bottom:none"><span class="wk">语音合成配置' +
      '<span style="color:var(--muted);font-size:11px">已移至顶层「语音」标签（数据与接口同源）</span></span>' +
      '<button class="btn" onclick="setView(\'tts\')"><span>前往语音</span></button></div>';
  }
  let html = (c.id === "llm"
    ? '<div class="wrow" style="border-bottom:none"><span class="wk">LLM Provider 管理' +
      '<span style="color:var(--muted);font-size:11px">已移至顶层「模型」标签（数据与接口同源）</span></span>' +
      '<button class="btn" onclick="setView(\'model\')"><span>前往模型</span></button></div>'
    : "") +
    (gate ? settingRow(gate, c) : "");
  groups.forEach((items, name) => {
    html += '<div class="sgrp-h">' + esc(name) + "</div>" +
      items.map(it => settingRow(it, c)).join("");
  });
  return html;
}
let CLUSTERS = [];
let currentCluster = "llm";
let clusterSearch = "";
// P4：「仅看已设置 / 未设置」过滤（"" / "set" / "unset"），与搜索词叠加
let clusterFilter = "";
function itemHay(it) {
  return (it.key + " " + (it.label || "") + " " + (it.description || "")).toLowerCase();
}
function itemPassSet(it) {
  if (clusterFilter === "set") return !!it.is_set;
  if (clusterFilter === "unset") return !it.is_set;
  return true;
}
function renderClusterNav() {
  const nav = document.getElementById("clusterNav");
  if (!nav) return;
  nav.innerHTML = CLUSTERS.map(c => {
    const on = c.id === currentCluster;
    const open = on ? '<button class="cbtn is-on"' : '<button class="cbtn"';
    const off = c.gate_key && c.gate_value === false
      ? '<span class="cbtn__off">关</span>' : "";
    // 可写 N / 危险 M：簇内计数直接放在按钮上，扫一眼就知道哪一簇危险键多
    const cnt = '<span class="cbtn__n">' + num(c.writable) + "/" + num(c.danger || 0) + "</span>";
    return open + ' onclick="selectCluster(\'' + c.id + '\')">' +
      esc(c.title) + off + cnt + "</button>";
  }).join("");
}
function renderClusterPanel() {
  const box = document.getElementById("clusterPanel");
  if (!box) return;
  if (clusterSearch || clusterFilter) {
    const q = clusterSearch.toLowerCase();
    const hits = [];
    CLUSTERS.forEach(c => {
      const clusterHit = (c.title + " " + (c.description || "")).toLowerCase().includes(q);
      c.items.forEach(it => {
        if ((clusterHit || itemHay(it).includes(q)) && itemPassSet(it)) hits.push([it, c]);
      });
    });
    const byCluster = new Map();
    hits.forEach(([it, c]) => {
      if (!byCluster.has(c.id)) byCluster.set(c.id, { c: c, items: [] });
      byCluster.get(c.id).items.push(it);
    });
    const head = (clusterSearch ? "搜索结果" : "已设置过滤") +
      (clusterFilter === "set" ? " · 仅已设置" : clusterFilter === "unset" ? " · 仅未设置" : "");
    box.innerHTML = panel(head, num(hits.length) + " 项", hits.length
      ? Array.from(byCluster.values()).map(({ c, items }) =>
          '<div class="sgrp-h">' + esc(c.title) + "（" + items.length + "）</div>" +
          items.map(it => settingRow(it, c)).join("")
        ).join("")
      : '<div class="row row__v--muted">没有匹配的设置项（可试键名或说明）。</div>');
    return;
  }
  const c = CLUSTERS.find(x => x.id === currentCluster) || CLUSTERS[0];
  if (!c) { box.innerHTML = ""; return; }
  const meta = num(c.total) + " 项 · 可写 " + num(c.writable) + " 项 · 危险 " + num(c.danger || 0) + " 项" +
    (c.gate_key ? (c.enabled ? " · 已开启" : " · 簇已关闭") : "");
  box.innerHTML = panel(c.title, meta, clusterBody(c, true));
}
function selectCluster(id) {
  currentCluster = id;
  clusterSearch = "";
  clusterFilter = "";
  const inp = document.getElementById("settingSearch");
  if (inp) inp.value = "";
  const sel = document.getElementById("settingFilter");
  if (sel) sel.value = "";
  renderClusterNav();
  renderClusterPanel();
}
function initClusters(d) {
  CLUSTERS = d.clusters || [];
  if (!CLUSTERS.find(c => c.id === currentCluster)) {
    currentCluster = (CLUSTERS[0] || {}).id || "";
  }
  const inp = document.getElementById("settingSearch");
  if (inp && inp.value !== clusterSearch) inp.value = clusterSearch;
  const sel = document.getElementById("settingFilter");
  if (sel && sel.value !== clusterFilter) sel.value = clusterFilter;
  renderClusterNav();
  renderClusterPanel();
}
function filterSettings(q) {
  clusterSearch = (q || "").trim();
  renderClusterPanel();
}
function setSettingFilter(v) {
  clusterFilter = v || "";
  renderClusterPanel();
}
function settingEditor(it) {
  const raw = (it.value === null || it.value === undefined) ? "" : String(it.value);
  // 未设置时预选默认值：否则下拉会落到第一项（例如温度默认 0.7 会显示成 0）
  const cur = raw !== "" ? raw : String(it.default == null ? "" : it.default);
  if (it.secret) {
    // 凭据永不回显：输入框留空 = 不修改现有值；看不清自己敲了什么用「显示」
    return '<input id="modalValue" type="password" class="mfield__input" value="" ' +
      'placeholder="留空表示不修改" autocomplete="new-password">' +
      '<button type="button" class="btn mfield__toggle" id="modalSecretToggle">显示</button>';
  }
  if (it.kind === "bool") {
    const on = !["0", "false", "no", "off", ""].includes(cur.trim().toLowerCase());
    return '<select id="modalValue" class="mfield__sel">' +
      '<option value="true"' + (on ? " selected" : "") + ">开</option>" +
      '<option value="false"' + (!on ? " selected" : "") + ">关</option>" +
      "</select>";
  }
  if (it.options && it.options.length) {
    const opts = it.options.slice();
    if (cur && !opts.includes(cur)) opts.push(cur);
    return '<select id="modalValue" class="mfield__sel" onchange="toggleCustom(this)">' +
      opts.map(o => '<option value="' + esc(o) + '"' + (o === cur ? " selected" : "") + ">" + esc(o) + "</option>").join("") +
      '<option value="__custom">自定义…</option></select>' +
      '<input id="modalCustom" class="mfield__input" style="margin-top:6px;display:none" value="' + esc(cur) + '">';
  }
  return '<input id="modalValue" class="mfield__input" value="' + esc(cur) + '">';
}
function toggleCustom(sel) {
  const inp = document.getElementById("modalCustom");
  if (!inp) return;
  inp.style.display = sel.value === "__custom" ? "" : "none";
  if (sel.value === "__custom") inp.focus();
}
function toggleSecret() {
  const el = document.getElementById("modalValue");
  if (!el) return;
  const show = el.type === "password";
  el.type = show ? "text" : "password";
  const b = document.getElementById("modalSecretToggle");
  if (b) b.textContent = show ? "隐藏" : "显示";
}
function readSettingValue() {
  const el = document.getElementById("modalValue");
  let v = el ? el.value : "";
  if (v === "__custom") {
    const c = document.getElementById("modalCustom");
    v = c ? c.value : "";
  }
  return v;
}
// P4：本次会话写过、但要重启才生效的键；设置页顶部据此显示「待重启」提示条。
// 存页面内存而不是后端——它描述的是"这个浏览器会话里我改过什么"，重启后页面重载自然清空。
const PENDING_BOOT = new Set();
async function writeSetting(key, value, rev, opts) {
  // P5 乐观锁：rev 是打开设置页时看到的版本号，写入时带回；
  // 被别人改过就 409，避免后写静默覆盖前写。
  const clear = !!(opts && opts.clear);
  const lock = rev ? { base_rev: rev } : {};
  const extra = clear ? { clear: true } : {};
  let res = await doPost("api/settings/write", { key: key, value: value, ...extra, ...lock });
  if (res.status !== 200) {
    toast("失败：" + writeFailureText(res.data), "err");
    return false;
  }
  if (res.data.need_confirm) {
    const tail = res.data.effective === "live" ? "保存后立即生效。" : "保存后需重启才生效。";
    // 凭据的旧值/新值一律不显示（后端只回掩码），只说明动作本身
    const change = res.data.secret
      ? (res.data.clear ? "将清除 " + key + " 的现有值。" : "将覆盖 " + key + " 的现有值。")
      : esc(String(res.data.old ?? "（未设置）")) + " → " + esc(String(res.data.new));
    const warn = res.data.warning
      ? '<div class="mfield__hint mfield__hint--warn">' + esc(res.data.warning) + "</div>"
      : "";
    const ok = await confirmDialog("确认写入",
      '<div class="mfield"><span class="mfield__label">' + esc(key) + "</span>" +
        '<div class="mfield__hint">' + change + "</div>" +
        '<div class="mfield__hint">' + esc(tail) + "</div>" + warn + "</div>",
      "确认写入");
    if (!ok) return false;
    res = await doPost("api/settings/write", {
      key: key, value: value, base_rev: rev || "", ...extra,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
  }
  if (res.status === 409 && res.data.detail === "stale_revision") {
    toast("这个设置项已被别人改过，已刷新为最新值，请重新编辑", "err");
    load();
    return false;
  }
  if (res.status === 200 && res.data.ok) {
    if (res.data.effective === "boot") PENDING_BOOT.add(key);
    toast((res.data.effective === "live" ? "已生效：" : "已保存（重启后生效）：") + key);
    load();
    return true;
  }
  toast("失败：" + writeFailureText(res.data), "err");
  return false;
}
function editKey(key) {
  const it = SETTINGS_INDEX.get(key);
  if (!it) { toast("未知设置项：" + key, "err"); return; }
  if (it.writable === false) {
    toast(writeFailureText({ detail: (!it.scope || it.scope === "env") ? "env_file_missing" : "read_only" }), "err");
    return;
  }
  const body =
    field(it.label || it.key,
      '<div class="mfield__hint"><span class="mono">' + esc(it.key) + "</span> · " +
        (it.live ? "即时生效" : "重启生效") + " · 默认 " + esc(it.default || "—") + "</div>" +
      (it.description ? '<div class="mfield__hint">' + esc(it.description) + "</div>" : "") +
      (it.warning ? '<div class="mfield__hint mfield__hint--warn">' + esc(it.warning) + "</div>" : ""),
      "") +
    field("值", settingEditor(it)) +
    (it.can_clear
      ? '<div class="mfield">' +
        '<button type="button" class="btn mfield__toggle" id="modalClearBtn">清除此值</button>' +
        '<div class="mfield__hint">把该键写成空字符串（等同删掉这一行）。</div></div>'
      : "");
  openModal("修改 · " + (it.label || it.key), body, async () => {
    const v = readSettingValue();
    if (v === "" && it.secret) {
      // 凭据留空 = 不修改（值不回显，用户没法"确认原值"），直接收起不写
      closeModal();
      toast("未修改：" + key + "（留空表示不修改现有值）");
      return;
    }
    if (v === "" && !it.can_clear) { toast("值不能为空", "err"); return; }
    // 不先关编辑表单：writeSetting 里的 confirmDialog 会把它暂存，取消确认
    // 自动带原值恢复（旧实现这里关掉，确认一取消填的值就全没了）
    await writeSetting(key, v, it.rev);
  });
  const tb = document.getElementById("modalSecretToggle");
  if (tb) tb.onclick = toggleSecret;
  const cb = document.getElementById("modalClearBtn");
  if (cb) cb.onclick = async () => {
    const ok = await confirmDialog("清除此值？",
      '<div class="mfield"><span class="mfield__label">' + esc(key) + "</span>" +
      '<div class="mfield__hint">将把该键写成空字符串（等同未设置）。</div></div>',
      "清除");
    if (!ok) return;
    const done = await writeSetting(key, "", it.rev, { clear: true });
    if (done) closeModal();
  };
}
async function rebootBot() {
  // 原生 confirm 换页内 confirmDialog（弹窗口径统一：2026-10-31 起所有
  // 确认走同一 modal，不用浏览器原生框——样式/行为与页面其余部分割裂）
  const ok = await confirmDialog("确认重启 bot？",
    '<div class="mfield"><div class="mfield__hint">会先保存状态（防抖 flush + 归档），重启期间无法应答。</div></div>',
    "继续");
  if (!ok) return;
  let res = await doPost("api/reboot", { reason: "web-ui" });
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return;
  }
  if (res.data.need_confirm) {
    const ok = await confirmDialog("确认：立即重启",
      '<div class="mfield"><div class="mfield__hint">方式：' + esc(res.data.strategy) + "</div>" +
        '<div class="mfield__hint">恢复时间取决于看门狗（通常几秒）。</div></div>',
      "立即重启");
    if (!ok) return;
    res = await doPost("api/reboot", {
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
      reason: "web-ui",
    });
  }
  if (res.status === 200 && res.data.ok) {
    toast("重启指令已接受（" + res.data.strategy + "），页面将在数秒内断开……");
  } else {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
  }
}
"""
