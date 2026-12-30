"""管理页面 JavaScript：模型、MCP、人格、语音等视图。"""

_VIEWS = r"""// 「模型」标签：LLM provider 管理面板。数据与接口和设置页完全同源
// （GET /api/settings 的 llm 块 + POST /api/settings/llm/providers）——
// 2026-10-20 起设置 llm 簇只留跳转指引，管理入口收敛到这一处，避免双入口漂移。
function renderModelView(d) {
  lastSettings = d;
  const el = document.getElementById("modelView");
  if (!el) return;
  const l = d.llm || {};
  const gate = d.write_enabled ? "" :
    '<div class="row row__v--muted">受控写入未启用：可查看配置，修改需配置 ' +
    'AGENT_WEB_ALLOW_CIDRS 且 AGENT_WEB_WRITE=1（改后重启生效）。</div>';
  // Provider CRUD 写 JSON 不依赖 .env，无 .env 时保持可用；Embedding 走 env 写面
  const envRo = !!(d.env_write && d.env_write.writable === false);
  const mc = d.model_config || {};
  const emb = mc.embedding || {};
  const srch = mc.search || {};
  const setChip = (on) => on ? chip("已设置", "chip--ink") : chip("未设置", "row__v--muted");
  el.innerHTML =
    '<section class="sec">' + secHead("M1", "对话模型", "MODELS") +
      '<div class="sec__grid">' +
        panel("当前线路", l.line === "fallback" ? "DEGRADED" : "PRIMARY",
          row("当前生效", mono(l.active)) +
          row("线路", l.line === "fallback"
            ? chip("备用 · 主模型不可用", "chip--alert")
            : chip("主线路", "chip--ink")) +
          row("主模型", mono(l.primary)) +
          row("备用模型", l.fallback ? mono(l.fallback) : "未配置", "row__v--muted")) +
      "</div></section>" +
    '<section class="sec">' + secHead("M2", "Providers", "CRUD") +
      '<div class="sec__grid">' + panel("LLM Providers", (l.providers || []).length + " 个",
        gate + providerPanel(d)) +
      "</div></section>" +
    '<section class="sec">' + secHead("M3", "Embedding 与向量", "EMBEDDING") +
      '<div class="sec__grid">' + panel("Embedding", "语义检索",
        gate +
        row("模型", mono(emb.model || "—（本地 hash 降级）")) +
        row("维度", num(emb.dim || "—")) +
        row("端点", setChip(emb.endpoint_set)) +
        row("API Key", setChip(emb.key_set)) +
        '<div class="wrow"><span class="wk">修改 embedding 配置' +
          '<span style="color:var(--muted);font-size:11px">改后重启生效</span></span>' +
          (envRo && d.write_enabled
            ? '<span class="row__v--muted" style="font-size:11px">无 .env 只读（挂载 .env 或设 AGENT_ENV_FILE）</span>'
            : '<button class="btn" onclick="embeddingEdit()"><span>编辑</span></button>') +
          '</div>') +
      "</div></section>" +
    '<section class="sec">' + secHead("M4", "联网搜索", "SEARCH") +
      '<div class="sec__grid">' + panel("搜索源（按顺序 fallback）", (srch.providers || []).length + " 个",
        gate +
        row("语言", mono(srch.lang || "zh-CN")) +
        row("返回条数", num(srch.max_results || "—")) +
        searchProviderPanel(d)) +
      "</div></section>";
}
// 「MCP」标签：server 配置与运行状态。凭据只写不回显；保存后需重启。
function mcpPanel(d) {
  const m = d.mcp || {};
  const ps = m.servers || [];
  const runtime = m.runtime || {};
  const degraded = m.degraded
    ? '<div class="row" style="color:var(--warn)">MCP 配置损坏，请修复 data/state/mcp-servers.json 后重启。</div>'
    : "";
  const rows = ps.map((p) => {
    const pid = esc(p.id);
    const rt = runtime[p.id] || {};
    const state = rt.connected
      ? chip("已连接", "chip--ink")
      : (p.enabled ? chip("未连接", "chip--alert") : chip("已停用", "chip--muted"));
    const target = p.transport === "stdio"
      ? (p.command || "—") + " " + (p.args || []).join(" ")
      : (p.endpoint || "—");
    const meta = esc(p.transport) + " · " + esc(target) +
      (p.token_set ? " · token 已设置" : "") +
      ((p.header_names || []).length ? " · headers " + (p.header_names || []).length : "") +
      ((p.env_names || []).length ? " · env " + (p.env_names || []).length : "") +
      (rt.connected ? " · tools " + num(rt.tools || 0) + " / resources " + num(rt.resources || 0) + " / prompts " + num(rt.prompts || 0) : "");
    const testBtn = p.enabled
      ? '<button type="button" class="btn" data-mcp-action="test" data-mid="' + pid + '"><span>测试</span></button>'
      : '<button type="button" class="btn" data-mcp-action="test" data-mid="' + pid + '" disabled title="请先启用该 Server 并重启后再测试连接"><span>测试</span></button>';
    return '<div class="wrow" data-mid="' + pid + '"><span class="wk"><b>' + esc(p.name) + '</b> ' +
      '<span style="color:var(--muted)">' + pid + '</span> ' + state +
      '<span style="color:var(--muted);font-size:11px">' + meta + '</span></span>' +
      rowActsMenu(
        testBtn +
        '<button type="button" class="btn" data-mcp-action="edit" data-mid="' + pid + '"><span>编辑</span></button>' +
        '<button type="button" class="btn btn--danger" data-mcp-action="delete" data-mid="' + pid + '"><span>删除</span></button>') +
      "</div>";
  }).join("");
  return degraded + '<div class="sgrp-h">MCP Servers（' + ps.length + '）</div>' +
    (rows || '<div class="row row__v--muted">尚未配置 MCP server</div>') +
    '<div class="wrow"><span class="wk">新增 MCP server' +
    '<span style="color:var(--muted);font-size:11px">HTTP / SSE / stdio；保存后重启生效</span></span>' +
    '<button type="button" class="btn btn--solid" data-mcp-action="edit"><span>新增</span></button></div>';
}
function renderMcpView(d) {
  lastSettings = d;
  const el = document.getElementById("mcpView");
  if (!el) return;
  const gate = d.write_enabled ? "" :
    '<div class="row row__v--muted">受控写入未启用：可查看配置，修改需配置 ' +
    'AGENT_WEB_ALLOW_CIDRS 且 AGENT_WEB_WRITE=1（改后重启生效）。</div>';
  el.innerHTML = '<section class="sec">' + secHead("MCP", "服务配置", "SERVERS") +
    '<div class="sec__grid">' + panel("MCP Servers", (d.mcp || {}).servers.length + " 个",
      gate + mcpPanel(d)) + "</div></section>";
}
function bindMcpPanelActions() {
  const view = document.getElementById("mcpView");
  if (!view) return;
  view.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-mcp-action]");
    if (!btn || !view.contains(btn)) return;
    const id = btn.getAttribute("data-mid") || "";
    const action = btn.getAttribute("data-mcp-action");
    if (action === "test") mcpTest(event, id);
    else if (action === "edit") mcpEdit(id);
    else if (action === "delete") mcpAct(event, action, id);
  });
}
async function mcpPost(body) {
  let res = await doPost("api/settings/mcp/servers", body);
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return null;
  }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const reqServer = body && body.server;
    const oldServer = reqServer && ((lastSettings.mcp || {}).servers || []).find(x => x.id === reqServer.id);
    const transportSwitched = !!(oldServer && reqServer.transport && reqServer.transport !== oldServer.transport);
    const switchHint = transportSwitched
      ? '<div class="mfield__hint" style="color:var(--warn)">切换传输类型会清理旧传输类型的配置与凭据（旧凭据将被删除）。</div>'
      : "";
    const ok = await confirmDialog(
      "确认 " + (res.data.action || "MCP 配置") + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(res.data.action || "MCP 配置") + "</span>" +
        '<div class="mfield__hint">' + esc(JSON.stringify(pv)) + "</div>" +
        switchHint +
        '<div class="mfield__hint">token / header / env 值不回显；保存后需重启。</div></div>',
      "确认");
    if (!ok) return null;
    res = await doPost("api/settings/mcp/servers", {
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
function mcpExpected(id) {
  const server = ((lastSettings.mcp || {}).servers || []).find(x => x.id === id);
  return { expected_exists: !!id, expected_rev: id ? server?.revision : null };
}
async function mcpTest(ev, id) {
  const server = ((lastSettings.mcp || {}).servers || []).find(x => x.id === id);
  const stdio = !!server && server.transport === "stdio";
  if (stdio) {
    const ok = await confirmDialog(
      "允许测试 stdio Server？",
      '<div class="mfield"><span class="mfield__label">' + esc(server.name || id) + "</span>" +
        '<div class="mfield__hint">stdio 测试会按 ' + esc(server.command || "配置的 command") +
        " 启动临时本地进程、连接并等待 ready 后停止；仅在确认来源可信时继续。</div></div>",
      "允许并继续");
    if (!ok) return;
  }
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "测试中…");
  const body = { action: "test", id: id, ...mcpExpected(id) };
  if (stdio) body.allow_stdio_test = true;
  const data = await mcpPost(body);
  done();
  if (!data) return;
  toast(data.ok ? data.detail : (data.detail || "连接失败"), data.ok ? "ok" : "err");
}
async function mcpAct(ev, action, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "删除中…");
  const data = await mcpPost({ action: action, id: id, ...mcpExpected(id) });
  done();
  if (!data || !data.ok) return;
  await load();
  toast("已删除 MCP server：" + id + "（重启后生效）");
}
function mcpEdit(id) {
  const expected = mcpExpected(id);
  const ps = ((lastSettings.mcp || {}).servers) || [];
  const p = ps.find(x => x.id === id) || {
    id: "", name: "", transport: "http", endpoint: "", token_set: false,
    header_names: [], command: "", args: [], env_names: [], cwd: "",
    connect_timeout: 10, read_timeout: 120, reconnect_initial: 1, reconnect_max: 60,
    allowed_roots: [], sampling_enabled: true, elicitation_enabled: true, enabled: true,
  };
  const sel = (v, want) => (v === want ? " selected" : "");
  const checked = (v) => v ? " checked" : "";
  const body =
    field("ID", '<input id="mvId" class="mfield__input" value="' + esc(p.id || "") + '" placeholder="blog" ' + (id ? "readonly" : "") + '>') +
    field("展示名", '<input id="mvName" class="mfield__input" value="' + esc(p.name || "") + '" placeholder="Blog">') +
    field("传输", '<select id="mvTransport" class="mfield__sel">' +
      '<option value="http"' + sel(p.transport, "http") + ">Streamable HTTP</option>" +
      '<option value="sse"' + sel(p.transport, "sse") + ">SSE</option>" +
      '<option value="stdio"' + sel(p.transport, "stdio") + ">stdio</option>" +
      "</select>") +
    field("HTTP / SSE 端点", '<input id="mvEndpoint" class="mfield__input" value="' + esc(p.endpoint || "") + '" placeholder="https://blog.xiaji.xin/mcp">') +
    field("Bearer token", '<input id="mvToken" class="mfield__input" type="password" placeholder="' +
      (p.token_set ? "已设置；留空 = 保持不变" : "只写不回显；也可填 env:NAME") + '">') +
    field("清除 token", '<label class="logauto mono"><input id="mvClearToken" type="checkbox"> 清除已设置 token</label>') +
    field("自定义 headers（JSON）", '<textarea id="mvHeaders" class="mfield__input" rows="3" placeholder="留空 = 保持不变；值支持 env:NAME"></textarea>' +
      '<div class="mfield__hint">现有 header 名：' + esc((p.header_names || []).join(", ") || "无") + '</div>') +
    field("清除 headers", '<label class="logauto mono"><input id="mvClearHeaders" type="checkbox"> 清除全部 headers</label>') +
    field("stdio command", '<input id="mvCommand" class="mfield__input" value="' + esc(p.command || "") + '" placeholder="python">') +
    field("stdio args（JSON 字符串数组）", '<textarea id="mvArgs" class="mfield__input" rows="3">' + esc(JSON.stringify(p.args || [])) + "</textarea>" +
      '<div class="mfield__hint">JSON 字符串数组；保留空参数、首尾空格与换行</div>') +
    field("stdio env（JSON）", '<textarea id="mvEnv" class="mfield__input" rows="3" placeholder="留空 = 保持不变；值支持 env:NAME"></textarea>' +
      '<div class="mfield__hint">现有 env 名：' + esc((p.env_names || []).join(", ") || "无") + '</div>') +
    field("清除 env", '<label class="logauto mono"><input id="mvClearEnv" type="checkbox"> 清除全部 env</label>') +
    field("stdio cwd（可选）", '<input id="mvCwd" class="mfield__input" value="' + esc(p.cwd || "") + '">') +
    field("允许 roots（每行一个）", '<textarea id="mvRoots" class="mfield__input" rows="2">' + esc((p.allowed_roots || []).join("\n")) + "</textarea>") +
    field("连接超时（秒）", '<input id="mvConnect" class="mfield__input" value="' + esc(p.connect_timeout || 10) + '">') +
    field("读取超时（秒）", '<input id="mvRead" class="mfield__input" value="' + esc(p.read_timeout || 120) + '">') +
    field("重连初始退避（秒）", '<input id="mvBackoff" class="mfield__input" value="' + esc(p.reconnect_initial || 1) + '">') +
    field("重连最大退避（秒）", '<input id="mvBackoffMax" class="mfield__input" value="' + esc(p.reconnect_max || 60) + '">') +
    field("能力", '<label class="logauto mono"><input id="mvSampling" type="checkbox"' + checked(p.sampling_enabled) + "> sampling</label>" +
      '<label class="logauto mono"><input id="mvElicitation" type="checkbox"' + checked(p.elicitation_enabled) + "> elicitation</label>" +
      '<label class="logauto mono"><input id="mvEnabled" type="checkbox"' + checked(p.enabled) + "> enabled</label>");
  openModal(id ? "编辑 MCP Server · " + p.name : "新增 MCP Server", body, async () => {
    const transport = document.getElementById("mvTransport").value;
    const rawArgs = document.getElementById("mvArgs").value.trim();
    let args = [];
    if (rawArgs) {
      try {
        const parsed = JSON.parse(rawArgs);
        if (!Array.isArray(parsed) || parsed.some(x => typeof x !== "string")) throw new Error("not string array");
        args = parsed;
      } catch (_e) {
        toast("stdio args 必须是 JSON 字符串数组", "err");
        return;
      }
    }
    const server = {
      id: document.getElementById("mvId").value.trim(),
      name: document.getElementById("mvName").value.trim(),
      transport: transport,
      allowed_roots: document.getElementById("mvRoots").value.split("\n").map(x => x.trim()).filter(Boolean),
      connect_timeout: Number(document.getElementById("mvConnect").value),
      read_timeout: Number(document.getElementById("mvRead").value),
      reconnect_initial: Number(document.getElementById("mvBackoff").value),
      reconnect_max: Number(document.getElementById("mvBackoffMax").value),
      sampling_enabled: document.getElementById("mvSampling").checked,
      elicitation_enabled: document.getElementById("mvElicitation").checked,
      enabled: document.getElementById("mvEnabled").checked,
    };
    if (transport === "stdio") {
      server.command = document.getElementById("mvCommand").value.trim();
      server.args = args;
      server.cwd = document.getElementById("mvCwd").value.trim();
    } else {
      server.url = document.getElementById("mvEndpoint").value.trim();
    }
    if (!server.id || !server.name) { toast("ID / 展示名不能为空", "err"); return; }
    const token = document.getElementById("mvToken").value;
    if (token) server.token = token;
    const parseJsonField = (id, label) => {
      const text = document.getElementById(id).value.trim();
      if (!text) return null;
      try {
        const value = JSON.parse(text);
        if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("not object");
        return value;
      } catch (_e) {
        toast(label + " 必须是 JSON 对象", "err");
        return undefined;
      }
    };
    const headers = parseJsonField("mvHeaders", "headers");
    if (headers === undefined) return;
    const env = parseJsonField("mvEnv", "env");
    if (env === undefined) return;
    if (headers !== null) server.headers = headers;
    if (env !== null) server.env = env;
    const payload = { action: "save", server: server, ...expected };
    if (document.getElementById("mvClearToken").checked) payload.clear_token = true;
    if (document.getElementById("mvClearHeaders").checked) payload.clear_headers = true;
    if (document.getElementById("mvClearEnv").checked) payload.clear_env = true;
    const data = await mcpPost(payload);
    if (data && data.ok) {
      closeModal();
      await load();
      toast("已保存 MCP server：" + server.name + "（重启后生效）");
    }
  });
}
bindMcpPanelActions();

// 「人格」标签：导入 / 编辑 / 删除 persona（写面门禁 + 两段确认，同 provider）。
// 表单化导入：.md 文件只做前端预填（解析 frontmatter），最终保存走后端
// render_persona_md 校验——前端解析填错最多填错表单，落盘内容以后端为准。
//
// **表单只建一次、列表局部刷新**：5s 轮询的 load() 会重进本函数，整体重写
// innerHTML 会把用户正在填的表单清空（2026-10-20 实测反馈：填到一半每几秒
// 被清）。provider 面板没这问题因为它的表单在 modal 里（挂在 body 下）。
function renderPersonaView(d) {
  const el = document.getElementById("personaView");
  if (!el) return;
  if (!el.dataset.built) {
    el.innerHTML =
      '<section class="sec">' + secHead("P1", "导入 / 编辑人格", "IMPORT") +
        '<div class="sec__grid">' + panel("新建人格", "frontmatter 自动生成 · 同名覆盖自动备份",
          '<div class="mfield"><span class="mfield__label">名字（字母/数字/_-，即文件名）</span>' +
            '<input id="psName" class="mfield__input" placeholder="如 fortune_teller" spellcheck="false"></div>' +
          '<div class="mfield"><span class="mfield__label">描述（/persona list 展示，≤500 字）</span>' +
            '<input id="psDesc" class="mfield__input" placeholder="玄学顾问人格"></div>' +
          '<div class="mfield"><span class="mfield__label">正文（注入 system prompt 的行为指南，≤20000 字）</span>' +
            '<textarea id="psBody" class="mfield__input" rows="10" placeholder="现在你是一位……"></textarea></div>' +
          '<div class="mfield"><span class="mfield__label">默认人格</span>' +
            '<select id="psDefault" class="mfield__sel"><option value="0">否</option><option value="1">是</option></select>' +
            '<div class="mfield__hint">多个 default 时按名称排序取第一个；本操作不改其它文件</div></div>' +
          '<div class="mfield"><span class="mfield__label">从 .md 文件填入（解析 frontmatter 预填表单）</span>' +
            '<input id="psFile" type="file" accept=".md,.markdown,.txt,text/markdown,text/plain" class="inp" onchange="personaFillFromFile(this)"></div>' +
          '<div class="wrow" style="border-bottom:none"><span class="wk">保存' +
            '<span style="color:var(--muted);font-size:11px">同名覆盖（自动备份旧文件）· 两段确认</span></span>' +
            '<button class="btn btn--solid" onclick="personaSave()"><span>保存</span></button></div>') +
        "</div></section>" +
      '<section class="sec">' + secHead("P2", "已有的人格", "LIST") +
        '<div class="sec__grid"><div id="personaLists"></div></div></section>' +
      '<section class="sec">' + secHead("P3", "群人格", "GROUP") +
        '<div class="sec__grid">' + panel("设置群人格", "群内所有人共享 · 优先级最高 · 立即生效",
          '<div class="mfield"><span class="mfield__label">群号（ASCII 数字）</span>' +
            '<input id="pgGroup" class="mfield__input" list="psGroupList" placeholder="如 123456789" spellcheck="false">' +
            '<datalist id="psGroupList"></datalist>' +
            '<div class="mfield__hint">下拉建议来自已知会话群与群统计白名单</div></div>' +
          '<div class="mfield"><span class="mfield__label">人格</span>' +
            '<select id="pgPersona" class="mfield__sel"></select></div>' +
          '<div class="wrow" style="border-bottom:none"><span class="wk">保存' +
            '<span style="color:var(--muted);font-size:11px">覆盖已有配置 · 两段确认</span></span>' +
            '<button class="btn btn--solid" onclick="personaGroupSave()"><span>保存</span></button></div>') +
        "</div></section>" +
      '<section class="sec">' + secHead("P4", "已配置的群人格", "LIST") +
        '<div class="sec__grid"><div id="personaGroups"></div></div></section>';
    el.dataset.built = "1";
  }
  renderPersonaList(d);
  renderPersonaGroups(d);
}

// 群人格区块的局部刷新：下拉建议 / 人格选项 / 已配置列表。轮询只更新这些，
// 不碰用户正在填的表单（同 P1 的原因）。
function renderPersonaGroups(d) {
  const groups = d.group_personas || [];
  const dl = document.getElementById("psGroupList");
  if (dl) {
    dl.innerHTML = (d.known_groups || [])
      .map(g => '<option value="' + esc(g) + '"></option>').join("");
  }
  const sel = document.getElementById("pgPersona");
  if (sel) {
    const ps = d.personas || [];
    const cur = sel.value;
    const sig = ps.map(p => p.name).join(",");
    // 只有人格列表变化才重建 options，避免轮询打断正在展开的下拉
    if (sel.dataset.sig !== sig) {
      sel.innerHTML = ps.map(p => '<option value="' + esc(p.name) + '">' +
        esc(p.name) + "</option>").join("");
      sel.dataset.sig = sig;
    }
    if (cur && ps.some(p => p.name === cur)) sel.value = cur;
  }
  const box = document.getElementById("personaGroups");
  if (!box) return;
  const gate = d.write_enabled ? "" :
    '<div class="row row__v--muted">受控写入未启用：群人格配置需配置 ' +
    'AGENT_WEB_ALLOW_CIDRS 且 AGENT_WEB_WRITE=1（改后重启生效）。</div>';
  const rows = groups.map(g =>
    '<div class="wrow" data-gid="' + esc(g.group_id) + '"><span class="wk"><b>' +
      esc(g.group_id) + "</b> " +
      '<span style="color:var(--muted);font-size:11px">→ ' + esc(g.persona) + "</span></span>" +
      '<span><button class="btn" onclick="personaGroupDelete(\'' + esc(g.group_id) +
      '\')"><span>清除</span></button></span></div>').join("");
  box.innerHTML = panel("群人格配置", groups.length + " 个",
    gate + (rows || '<div class="row row__v--muted">尚未配置群人格</div>'));
}
function renderPersonaList(d) {
  const box = document.getElementById("personaLists");
  if (!box) return;
  const ps = d.personas || [];
  const gate = d.write_enabled ? "" :
    '<div class="row row__v--muted">受控写入未启用：可查看人格列表，导入/编辑/删除需配置 ' +
    'AGENT_WEB_ALLOW_CIDRS 且 AGENT_WEB_WRITE=1（改后重启生效）。</div>';
  const rows = ps.map(p =>
    '<div class="wrow" data-pname="' + esc(p.name) + '"><span class="wk"><b>' + esc(p.name) + "</b> " +
      (p.default ? chip("默认", "chip--ink") : "") +
      '<span style="color:var(--muted);font-size:11px">' + esc(p.description || "（无描述）") +
      (p.mtime ? " · " + new Date(p.mtime * 1000).toLocaleString() : "") + "</span></span>" +
      rowActsMenu(
        '<button class="btn" onclick="personaEdit(\'' + esc(p.name) + '\')"><span>编辑</span></button>' +
        (p.default ? "" : '<button class="btn btn--danger" onclick="personaDelete(\'' + esc(p.name) + '\')"><span>删除</span></button>')) +
      "</div>").join("");
  box.innerHTML = panel("Personas", ps.length + " 个",
    gate + (rows || '<div class="row row__v--muted">目录下没有可用的人格文件</div>'));
}
const PERSONA_FILE_MAX_BYTES = (20000 + 500 + 4096) * 4;
async function personaFillFromFile(input) {
  const f = input.files && input.files[0];
  if (!f) return;
  const resetInput = () => { try { input.value = ""; } catch (_e) {} };
  if (typeof f.size === "number" && f.size > PERSONA_FILE_MAX_BYTES) {
    toast("人格文件过大（上限 " + PERSONA_FILE_MAX_BYTES + " 字节）", "err");
    resetInput();
    return;
  }
  let buf;
  try {
    buf = await f.arrayBuffer();
  } catch (_e) {
    toast("读取人格文件失败", "err");
    resetInput();
    return;
  }
  if (!buf || buf.byteLength > PERSONA_FILE_MAX_BYTES) {
    toast("人格文件过大（上限 " + PERSONA_FILE_MAX_BYTES + " 字节）", "err");
    resetInput();
    return;
  }
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch (_e) {
    toast("人格文件不是有效的 UTF-8 文本", "err");
    resetInput();
    return;
  }
  let name = "", desc = "", body = text;
  if (text.startsWith("---")) {
    const end = text.indexOf("\n---", 3);
    if (end > 0) {
      const head = text.slice(4, end);
      body = text.slice(end + 4);
      head.split("\n").forEach(line => {
        const m = line.match(/^(name|description):\s*(.*)$/);
        if (m) {
          if (m[1] === "name") name = m[2].trim();
          else desc = m[2].trim();
        }
      });
    }
  }
  document.getElementById("psName").value = name || f.name.replace(/\.(md|markdown|txt)$/i, "");
  document.getElementById("psDesc").value = desc;
  document.getElementById("psBody").value = body.trim();
  toast("已从文件填入：" + f.name, "ok");
}
async function personaSave() {
  const name = document.getElementById("psName").value.trim();
  const description = document.getElementById("psDesc").value.trim();
  const body = document.getElementById("psBody").value;
  const isDefault = document.getElementById("psDefault").value === "1";
  if (!name) { toast("名字不能为空", "err"); return; }
  const payload = { name: name, description: description, body: body, default: isDefault };
  let res = await doPost("api/personas/save", payload);
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog(
      pv.overwrite ? "覆盖已有同名人格？（旧文件自动备份）" : "确认导入人格？",
      '<div class="mfield"><span class="mfield__label">' + esc(pv.name || name) + "</span>" +
        '<div class="mfield__hint">' + esc("描述：" + (pv.description || "（空）") + " · 正文 " +
          (pv.body_len || 0) + " 字" + (pv.default ? " · 设为默认" : "") +
          (pv.overwrite ? " · 覆盖并备份" : "")) + "</div></div>",
      "确认");
    if (!ok) return;
    res = await doPost("api/personas/save", {
      ...payload,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  }
  await load();
  toast("已保存人格：" + name + (res.data.backup ? "（旧文件已备份）" : ""));
}
async function personaEdit(name) {
  const r = await fetch("api/personas/detail/" + encodeURIComponent(name), {
    headers: { "Authorization": "Bearer " + tok() },
  });
  if (r.status !== 200) { toast("读取失败：" + name, "err"); return; }
  const p = await r.json();
  document.getElementById("psName").value = p.name;
  document.getElementById("psDesc").value = p.description || "";
  document.getElementById("psBody").value = p.body || "";
  document.getElementById("psDefault").value = p.default ? "1" : "0";
  toast("已载入 " + name + "，改完点保存（同名覆盖）");
}
async function personaDelete(name) {
  let res = await doPost("api/personas/delete", { name: name });
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  if (res.data.need_confirm) {
    const ok = await confirmDialog("删除人格 " + name + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(name) + "</span>" +
      '<div class="mfield__hint">文件将从人格目录移除，用户切换记录不受影响</div></div>', "删除");
    if (!ok) return;
    res = await doPost("api/personas/delete", {
      name: name,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  }
  await load();
  toast("已删除人格：" + name);
}
async function personaGroupSave() {
  const groupId = document.getElementById("pgGroup").value.trim();
  const persona = document.getElementById("pgPersona").value;
  if (!groupId || !persona) { toast("群号和人格都不能为空", "err"); return; }
  const payload = { action: "save", group_id: groupId, persona: persona };
  let res = await doPost("api/personas/group", payload);
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog("设置群人格？",
      '<div class="mfield"><span class="mfield__label">群 ' + esc(pv.group_id || groupId) + "</span>" +
      '<div class="mfield__hint">' + esc("本群所有人使用 " + (pv.persona || persona) +
        " · 覆盖已有配置 · 立即生效") + "</div></div>", "确认");
    if (!ok) return;
    res = await doPost("api/personas/group", {
      ...payload,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  }
  await load();
  toast("已设置群人格：群 " + groupId + " → " + persona);
}
async function personaGroupDelete(groupId) {
  const payload = { action: "delete", group_id: groupId };
  let res = await doPost("api/personas/group", payload);
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  if (res.data.need_confirm) {
    const ok = await confirmDialog("清除群 " + groupId + " 的人格？",
      '<div class="mfield"><span class="mfield__label">群 ' + esc(groupId) + "</span>" +
      '<div class="mfield__hint">清除后本群回落到用户选择 / 全局默认人格</div></div>', "清除");
    if (!ok) return;
    res = await doPost("api/personas/group", {
      ...payload,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  }
  await load();
  toast("已清除群人格：" + groupId);
}
function renderSettings(d) {
  lastSettings = d;
  const live = [], boot = [];

  const l = d.llm || {};
  live.push(panel("LLM 线路", null,
    row("主模型", mono(l.primary)) +
    row("备用模型", l.fallback ? mono(l.fallback) : "未配置", "row__v--muted") +
    row("当前生效", mono(l.active)) +
    row("线路", l.line === "fallback" ? chip("备用线路", "chip--alert") : chip("主线路", "chip--ink"))));
  const f = d.runtime_flags || {};
  const ww = f.wake_words || [];
  live.push(panel("运行开关", null,
    boolRow("vision", f.vision) +
    boolRow("群聊上下文", f.group_context) +
    row("唤醒词", ww.length ? ww.map(w => '<span class="mono">' + esc(w) + "</span>").join(" &middot; ") : "未配置", "row--stack")));
  const b = d.budget || {};
  const today = b.today || {};
  live.push(panel("预算限额", null,
    row("今日上限", b.daily_tokens ? num(b.daily_tokens) + " tok" : "未设上限") +
    row("闸门", b.enforce ? chip("硬闸 · 超限拦截", "chip--hatch") : "软闸 · 仅告警") +
    row("今日已用", num(today.total) + " tok", "row__v--muted") +
    row("今日成本", (b.cost_today === null || b.cost_today === undefined) ? "未配单价" : "≈ " + Number(b.cost_today).toFixed(2) + " 元", "row__v--muted")));

  const m = d.memory_summary || {};
  boot.push(panel("记忆与摘要", null,
    boolRow("事实抽取", m.extract_facts) +
    boolRow("历史裁剪与滚动摘要", m.summary_enabled) +
    row("召回条数 / 阈值", num(m.memory_facts_top_k) + " / " + (m.memory_facts_threshold === null || m.memory_facts_threshold === undefined ? "—" : m.memory_facts_threshold)) +
    row("历史 token 预算", num(m.history_token_budget)) +
    row("摘要参数", "out " + num(m.summary_max_tokens) + " · fetch " + num(m.summary_fetch_limit) + " · chars " + num(m.summary_max_chars), "row__v--muted") +
    row("历史闲置阈值", num(m.history_stale_after) === 0 ? "关闭" : num(m.history_stale_after) + " 秒", "row__v--muted") +
    row("历史时间边界", num(m.history_max_age_hours) === 0 ? "关闭" : num(m.history_max_age_hours) + " 小时", "row__v--muted")));
  // 思考步数支持热更新（REVIEW M-3）：值直接读 engine 属性，归入即时生效区
  live.push(panel("工具循环", null,
    row("思考步数（工具循环上限）", num(m.max_iterations) +
      (m.max_iterations_effective === "live" ? " · 即时生效" : " · 重启生效"), "row__v--muted")));
  const r = d.rag || null;
  boot.push(panel("RAG 检索", null, r ?
    boolRow("启用", r.enabled) +
    row("top_k / 阈值", num(r.top_k) + " / " + (r.threshold === null || r.threshold === undefined ? "—" : r.threshold)) +
    row("蒸馏 cron", mono(r.digest_cron)) +
    row("向量", r.embedding === "on" ? chip("开启", "chip--ink") : "关闭")
    : '<div class="row row__v--muted">知识库未初始化</div>'));
  const ba = d.backup_archive || {};
  const ar = ba.archive || {}, bk = ba.backup || {};
  boot.push(panel("备份与归档", null,
    row("归档目录", mono(ar.dir)) +
    row("归档保留", ar.keep_days ? num(ar.keep_days) + " 天" : "—", "row__v--muted") +
    row("备份目录", mono(bk.dir)) +
    row("备份保留", bk.keep ? num(bk.keep) + " 份" : "—", "row__v--muted") +
    row("备份 cron", mono(bk.cron)) +
    row("异地镜像", bk.mirror_dir ? mono(bk.mirror_dir) : "未配置", "row__v--muted")));

  let html =
    // P4：本次会话写过 boot 键就置顶提示条（列键名 + 重启按钮），避免"改完了以为生效了"
    (PENDING_BOOT.size
      ? '<div class="reboot-bar"><span class="reboot-bar__keys">待重启才生效：' +
        Array.from(PENDING_BOOT).map(esc).join("、") +
        '</span><button class="btn btn--solid" onclick="rebootBot()"><span>重启</span></button></div>'
      : "") +
    '<section class="sec">' + secHead("S1", "即时生效", "LIVE") +
      '<div class="sec__grid">' + live.join("") + "</div></section>" +
    '<section class="sec">' + secHead("S2", "重启生效", "BOOT") +
      '<div class="sec__grid">' + boot.join("") + "</div></section>";

  /* 受控写入（D2-1）：簇导航 + 单簇 panel。一次只看一个簇，避免长列表下滑；
     搜索时切换成跨簇结果视图。 */
  if (d.write_enabled) {
    indexSettings(d);
    const sc = (d.settings || {}).secret_count || 0;
    const tw = (d.settings || {}).total || 0;
    const envBanner = (d.env_write && d.env_write.writable === false)
      ? '<div class="row" style="margin-bottom:10px;color:var(--warn)">' +
        esc("未找到 .env 文件：环境变量写面只读（请挂载 .env 文件或设置 AGENT_ENV_FILE 后重启容器）；config.yaml 与 Provider 写面仍可正常使用。") +
        "</div>"
      : "";
    html += '<section class="sec">' + secHead("S3", "全部设置", "WRITE") +
      envBanner +
      '<div class="ctools">' +
        '<input id="settingSearch" class="inp ctools__search" ' +
          'placeholder="搜索键名 / 名称 / 说明…（跨簇）" oninput="filterSettings(this.value)">' +
        '<select id="settingFilter" class="sel ctools__filter" onchange="setSettingFilter(this.value)">' +
          '<option value="">全部</option><option value="set">仅已设置</option>' +
          '<option value="unset">仅未设置</option></select>' +
        '<span class="row__v--muted" style="font-size:11px">' + num(tw) +
          ' 个环境变量 · ' + num(sc) + ' 个凭据/端点（只写不回显）</span>' +
      "</div>" +
      '<div class="cnav" id="clusterNav"></div>' +
      '<div id="clusterPanel"></div>' +
      '<div class="sec__grid" style="margin-top:14px">' +
        panel("写入与重启", "标“待重启”的项改完必须重启",
          '<div class="wrow" style="border-bottom:none"><span class="wk">重启 bot' +
          '<span style="color:var(--muted);font-size:11px">先保存状态（防抖 flush + 归档）再重启</span>' +
          '</span><button class="btn btn--solid" onclick="rebootBot()"><span>重启</span></button></div>') +
      "</div></section>";
  } else {
    html += '<section class="sec">' + secHead("S3", "全部设置", "WRITE") +
      '<div class="sec__grid">' + panel("受控写入", "未启用",
        '<div class="row row__v--muted">需配置 AGENT_WEB_ALLOW_CIDRS 且 AGENT_WEB_WRITE=1（改后重启生效）。开启后全部键（含凭据与安全边界键）都可在此编辑：凭据只写不回显，危险键保存前会先提示影响。</div>') +
      "</div></section>";
  }

  if (d.errors && d.errors.length) {
    html += '<section class="sec">' + secHead("!!", "取数失败的部分", "ERRORS") +
      '<div class="sec__grid">' + panel("失败项", d.errors.length + " 项",
        '<div class="errs">' + d.errors.map(esc).join("\n") + "</div>") + "</div></section>";
  }
  document.getElementById("settingsView").innerHTML = html;
  initClusters(d);
  bindSettingRowActions("clusterPanel");
}

/* ---- 语音页：安全状态摘要 + 同源配置（不新增写接口） ---- */
function renderTtsView(d) {
  lastSettings = d;
  indexSettings(d);
  const t = d.tts;
  const c = ((d.clusters || []).find(x => x.id === "tts")) || null;
  const status = t
    ? panel("运行状态", t.provider_ready && t.silk_ready ? "READY" : "DEGRADED",
        boolRow("配置开关", t.enabled) +
        row("语音回复概率", num(t.voice_probability) + "% · /tts on|off|N") +
        row("Provider", t.provider_ready ? chip("就绪", "chip--ink") : chip("未就绪", "chip--alert")) +
        row("SILK 编码", t.silk_ready ? chip("就绪", "chip--ink") : chip(esc(t.silk_reason || "不可用"), "chip--alert")) +
        row("模型", mono(t.model)) +
        row("音色", mono(t.voice)) +
        row("群白名单", num(t.allowed_group_count) + " 个群") +
        row("单次上限", num(t.max_chars) + " 字"))
    : panel("运行状态", "UNAVAILABLE", '<div class="row row__v--muted">状态取数失败，请查看设置页错误区。</div>');
  let config;
  if (!c) {
    config = panel("配置", "UNAVAILABLE", '<div class="row row__v--muted">配置 schema 取数失败。</div>');
  } else if (d.write_enabled) {
    config = panel("配置", num(c.total) + " 项 · 可写 " + num(c.writable),
      '<div id="ttsConfigPanel">' + clusterBody(c) + "</div>");
  } else {
    const rows = c.items.map(it =>
      '<div class="wrow srow"><span class="wk"><b>' + esc(it.label || it.key) + '</b> ' +
      '<span style="color:var(--muted)">' + esc(it.key) + '</span></span>' +
      '<span class="mono">' + esc(fmtSetting(it)) + "</span></div>").join("");
    config = panel("配置", "写入未启用", rows +
      '<div class="row row__v--muted">受控写入未启用（需 AGENT_WEB_WRITE=1 + CIDR 白名单），以下仅展示当前值。</div>');
  }
  document.getElementById("ttsView").innerHTML =
    '<section class="sec">' + secHead("T1", "语音合成", "TTS") +
      '<div class="sec__grid">' + status + config + "</div></section>" +
    '<section class="sec">' + secHead("T2", "生效与安全", "NOTES") +
      '<div class="sec__grid">' +
      panel("生效说明", null,
        row("启用开关", "Web 修改后需重启；QQ /tts on|off|N 立即生效并持久化") +
        row("语音回复概率", "0 = 关闭，100 = 每轮；显式 text_to_speech 不受影响") +
        row("模型 / 音色 / 限额", "技能已注册时实时生效") +
        row("凭据 / 端点 / 群白名单", "只写不回显（值永不回显，编辑时留空 = 不修改）")) +
      panel("投递边界", null,
        row("私聊", "仅 SUPERUSERS") +
        row("群聊", "独立白名单，空名单全拒") +
        row("cron / unattended", "执行层拒绝") +
        row("发送不确定", "本轮熔断，绝不重发")) +
      "</div></section>";
  bindSettingRowActions("ttsConfigPanel");
}

/* ---- 日志查看：原始日志不脱敏（管理员决策 D4），同 token 门禁 ---- */
const logState = { after: 0 };
function logParams() {
  const p = new URLSearchParams({ file: document.getElementById("logFile").value || "agent.log" });
  if (logState.after > 0) p.set("after", logState.after);
  const lv = document.getElementById("logLevel").value;
  const md = document.getElementById("logModule").value.trim();
  const gr = document.getElementById("logGrep").value.trim();
  if (lv) p.set("level", lv);
  if (md) p.set("module", md);
  if (gr) p.set("grep", gr);
  return p;
}
"""
