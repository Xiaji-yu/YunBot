"""管理页面 JavaScript：登录认证、总览渲染与轮询调度。"""

_CORE = r"""
const KEY = "agent_web_token";
const THEME_KEY = "yunbot_ui_theme";
function tok() { return sessionStorage.getItem(KEY) || ""; }
/* 主题切换：与新版 /agent-beta 共用 localStorage 键，storage 事件跨标签同步 */
function applyTheme(theme, persist) {
  const next = theme === "classic" ? "classic" : "blueprint";
  document.documentElement.dataset.theme = next;
  if (persist) {
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
  }
  syncThemeButtons();
}
function syncThemeButtons() {
  const current = document.documentElement.dataset.theme === "classic" ? "classic" : "blueprint";
  document.querySelectorAll("[data-theme-set]").forEach(function (btn) {
    btn.setAttribute("aria-pressed", btn.getAttribute("data-theme-set") === current ? "true" : "false");
  });
}
function setTheme(theme) {
  if (theme !== "classic" && theme !== "blueprint") return;
  applyTheme(theme, true);
}
window.addEventListener("storage", function (ev) {
  if (ev.key === THEME_KEY) applyTheme(ev.newValue, false);
});
(function initThemeControls() {
  let stored = null;
  try { stored = localStorage.getItem(THEME_KEY); } catch (e) {}
  applyTheme(stored === "classic" ? "classic" : "blueprint", false);
})();

/* 修改密码 / 首次登录强制改密 */
let pwdForced = false;
let pwdBusy = false;
const PWD_ERRORS = {
  "current_password_invalid": "当前密码不正确。",
  "password_too_short": "新密码至少需要 12 个字符。",
  "password_too_long": "新密码不能超过 128 个字符。",
  "password_invalid_chars": "新密码只能包含 ASCII 可见字符，不能含空白或控制字符。",
  "password_unchanged": "新密码不能与当前密码相同。",
  "password_write_failed": "密码保存失败，请检查服务端 data/state 目录是否可写。",
  "current_password_required": "请输入当前密码。",
};
function pwdErr(msg) { document.getElementById("pwdErr").textContent = msg || ""; }
function pwdReset() {
  ["pwdCur", "pwdNew", "pwdConfirm"].forEach(function (id) {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
}
function passwordFormActive() {
  const modal = document.getElementById("pwdModal");
  return !!modal && !modal.hidden;
}
function showPwdModal(forced) {
  const modal = document.getElementById("pwdModal");
  const wantForced = Boolean(forced);
  const alreadyOpen = !modal.hidden;
  // 轮询/延迟响应可能重复触发：弹窗已打开时不重置表单、焦点和入场动画。
  // 已打开的普通改密弹窗被服务端升级为强制态时只切文案和不可取消，不丢已填内容。
  if (alreadyOpen && (pwdForced || !wantForced)) return;
  pwdForced = wantForced;
  modal.hidden = false;
  document.getElementById("pwdCancel").hidden = pwdForced;
  document.getElementById("pwdModalTitle").textContent = pwdForced ? "首次登录 · 修改初始密码" : "修改访问密码";
  document.getElementById("pwdModalMode").textContent = pwdForced ? "必须修改" : "ACCOUNT";
  document.getElementById("pwdModalWelcome").textContent = pwdForced ? "首次登录，请修改初始密码" : "修改访问密码";
  document.getElementById("pwdModalSub").textContent = pwdForced
    ? "初始密码仅用于首次登录。请设置新的访问密码，完成后才能进入控制台；密码保存在本机 data/state，不随更新覆盖。"
    : "输入当前密码并设置新密码；新密码至少 12 位，保存在服务端 data/state，不随更新覆盖。";
  document.getElementById("pwdSubmit").textContent = pwdForced ? "保存新密码并进入控制台" : "保存新密码";
  if (alreadyOpen) return;
  pwdReset();
  pwdErr("");
  playViewEnter(document.getElementById("pwdForm"));
  const cur = document.getElementById("pwdCur");
  if (cur) cur.focus();
}
function openPasswordModal() { showPwdModal(false); }
function closePwdModal() {
  if (pwdForced || pwdBusy) return;
  document.getElementById("pwdModal").hidden = true;
  clearViewEnter(document.getElementById("pwdForm"));
  pwdErr("");
  pwdReset();
}
async function savePassword(ev) {
  if (ev) ev.preventDefault();
  if (pwdBusy) return false;
  const cur = document.getElementById("pwdCur").value;
  const next = document.getElementById("pwdNew").value;
  const confirm = document.getElementById("pwdConfirm").value;
  if (!cur) { pwdErr("请输入当前密码。"); return false; }
  if (next.length < 12) { pwdErr("新密码至少需要 12 个字符。"); return false; }
  if (next.length > 128) { pwdErr("新密码不能超过 128 个字符。"); return false; }
  if (!/^[\x21-\x7e]+$/.test(next)) { pwdErr("新密码只能包含 ASCII 可见字符，不能含空白或控制字符。"); return false; }
  if (next === cur) { pwdErr("新密码不能与当前密码相同。"); return false; }
  if (next !== confirm) { pwdErr("两次输入的新密码不一致。"); return false; }
  pwdBusy = true;
  const btn = document.getElementById("pwdSubmit");
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "保存中…";
  pwdErr("");
  try {
    const r = await fetch("api/account/password", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + tok() },
      body: JSON.stringify({ current_password: cur, new_password: next }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      const detail = String((d && d.detail) || "");
      if (r.status === 429) pwdErr("尝试次数过多，请稍后再试。");
      else if (r.status === 401) pwdErr("会话已失效，请重新登录。");
      else if (r.status === 403) pwdErr(detail === "password_change_required" ? "请先修改初始密码。" : "来源 IP 不在允许列表内。");
      else pwdErr(PWD_ERRORS[detail] || ("修改失败：" + (detail || r.status)));
      return false;
    }
    if (!d || typeof d.session !== "string" || !d.session.trim()) {
      pwdErr("响应缺少有效的会话凭证，请刷新后重试。");
      return false;
    }
    sessionStorage.setItem(KEY, d.session);
    document.getElementById("pwdModal").hidden = true;
    clearViewEnter(document.getElementById("pwdForm"));
    const wasForced = pwdForced;
    pwdForced = false;
    pwdReset();
    if (wasForced) {
      document.getElementById("login").hidden = true;
      document.getElementById("app").hidden = true;
      await load();
    } else {
      toast("访问密码已修改，其他旧会话已失效", "ok");
    }
  } catch (e) {
    pwdErr("请求失败：" + e);
  } finally {
    pwdBusy = false;
    btn.disabled = false;
    btn.textContent = label;
  }
  return false;
}
function gateErr(msg) { document.getElementById("lerr").textContent = msg || ""; }
/* token 不对：输入条抖一下、底线变红（gate__field--error 挂上后由 animationend 摘掉） */
function gateShake() {
  const f = document.getElementById("gateField");
  f.classList.remove("gate__field--error");
  void f.offsetWidth; // 重排以重启动画
  f.classList.add("gate__field--error");
}
function gateErrorEnd() { document.getElementById("gateField").classList.remove("gate__field--error"); }
/* 大写锁定警告：token 区分大小写，开着大小写锁输入必错 */
function gateCaps(e) {
  const on = typeof e.getModifierState === "function" && e.getModifierState("CapsLock");
  document.getElementById("gateCapsWarn").hidden = !on;
}
function gateCapsOff() { document.getElementById("gateCapsWarn").hidden = true; }
function toggleShow() {
  const inp = document.getElementById("tok");
  const show = inp.type === "password";
  inp.type = show ? "text" : "password";
  document.getElementById("gateShow").textContent = show ? "隐藏" : "显示";
}
function gateInput() {
  document.getElementById("gateSubmit").disabled = !document.getElementById("tok").value.trim();
}
const LOGIN_ERRORS = {
  "totp_required": "需要 2FA 验证码：私聊 bot 发「/2fa」获取 6 位滚动码。",
  "totp_invalid": "2FA 验证码不正确，请私聊 bot 发「/2fa」重新获取。",
  "too_many_attempts": "尝试次数过多，已锁定 15 分钟，稍后再试。",
};
let gateBusy = false;
async function save(ev) {
  if (ev) ev.preventDefault();
  if (gateBusy) return false;
  const t = document.getElementById("tok").value.trim();
  if (!t) { gateErr("请输入访问密码。"); gateShake(); return false; }
  gateBusy = true;
  const btn = document.getElementById("gateSubmit");
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "验证中…";
  sessionStorage.removeItem(KEY); // 清旧会话，避免半失效凭证残留
  let mustChangeNow = false;
  try {
    // 登录 = 访问密码（头）+ 2FA（体）→ 服务端签发会话凭证；之后所有请求
    // 都带它。原始密码不落 sessionStorage：登录后它就完成了使命。
    const r = await fetch("api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + t },
      body: JSON.stringify({ totp_code: document.getElementById("totp").value.trim() }),
    });
    if (r.status !== 200) {
      const d = await r.json().catch(() => ({ detail: "" }));
      const detail = String((d && d.detail) || "");
      if (r.status === 403) gateErr("来源 IP 不在允许列表内。");
      else if (detail === "invalid token") gateErr("访问密码不正确。");
      else gateErr(LOGIN_ERRORS[detail] || ("登录失败：" + (detail || r.status)));
      gateShake();
      const codeInp = document.getElementById("totp");
      if (detail === "totp_required" || detail === "totp_invalid") codeInp.focus();
      else document.getElementById("tok").focus();
      return false;
    }
    const d = await r.json();
    if (!d || typeof d.session !== "string" || !d.session.trim()) {
      gateErr("登录响应缺少有效的会话凭证。");
      gateShake();
      return false;
    }
    sessionStorage.setItem(KEY, d.session);
    if (d.must_change_password) mustChangeNow = true;
    else await load();
  } finally {
    gateBusy = false;
    btn.disabled = false;
    btn.textContent = label;
    gateInput(); // 与输入框当前内容对齐
  }
  if (mustChangeNow) {
    gateErr("");
    document.getElementById("login").hidden = true;
    document.getElementById("app").hidden = true;
    document.getElementById("betaLink").hidden = true;
    document.getElementById("logoutBtn").hidden = true;
    document.getElementById("pwdBtn").hidden = true;
    showPwdModal(true);
    return false;
  }
  // load() 失败时登录门仍可见：抖一下提示，焦点放回输入框并全选方便重输
  if (!document.getElementById("login").hidden) {
    gateShake();
    const inp = document.getElementById("tok");
    inp.focus();
    inp.select();
  }
  return false;
}
async function logout() {
  // 必须等服务端撤销成功再清本地；失败时保留会话并提示重试，避免用户
  // 以为已退出而旧凭证仍可用到 TTL。
  const s = tok();
  const btn = document.getElementById("logoutBtn");
  if (btn) btn.disabled = true;
  try {
    const r = await fetch("api/logout", { method: "POST", headers: { "Authorization": "Bearer " + s } });
    if (!r.ok) throw new Error("http " + r.status);
  } catch (e) {
    if (btn) btn.disabled = false;
    toast("服务端退出失败，请重试（本地会话仍保留）", "err");
    return;
  }
  sessionStorage.removeItem(KEY);
  if (btn) btn.disabled = false;
  pwdForced = false;
  document.getElementById("pwdModal").hidden = true;
  setView("overview"); // 从任意标签退出都回到总览，避免再登录时 load 停在日志视图的「不取数」分支
  document.getElementById("login").hidden = false;
  document.getElementById("app").hidden = true;
  document.getElementById("betaLink").hidden = true;
  document.getElementById("logoutBtn").hidden = true;
  document.getElementById("pwdBtn").hidden = true;
  const t = document.getElementById("tok");
  t.value = "";
  t.type = "password";
  document.getElementById("gateShow").textContent = "显示";
  document.getElementById("totp").value = "";
  document.getElementById("gateSubmit").disabled = true;
  document.getElementById("gateCapsWarn").hidden = true;
  document.getElementById("gateField").classList.remove("gate__field--error");
  gateErr("");
  t.focus();
}
// 支持 #token=xxx：fragment 不会发给服务器（不进反代/访问日志，比 ?token= 安全）。
// 2026-10-31 起只作**预填**：登录还要 2FA 码，token 单独进不了后台；读到手
// 就从地址栏抹掉，避免 token 留在历史/截屏里。
(function () {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) {
    document.getElementById("tok").value = decodeURIComponent(m[1]);
    history.replaceState(null, "", location.pathname + location.search);
    gateInput();
    document.getElementById("totp").focus();
  }
})();

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function num(n) { return (n === null || n === undefined) ? "—" : Number(n).toLocaleString(); }
function pct(a, b) { return (b > 0) ? Math.min(100, Math.round(a / b * 100)) : 0; }
// 用量趋势：纯 SVG 折线图（不依赖外部图表库，局域网页面保持自包含）。
function usageAxisMax(v) {
  if (!(v > 0)) return 4;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  const k = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10;
  return Math.max(4, k * p);
}
function usageAxisText(v) {
  const unit = v >= 1e6 ? 1e6 : v >= 1e3 ? 1e3 : 1;
  const suffix = unit === 1e6 ? "M" : unit === 1e3 ? "k" : "";
  // 保留 37.5 / 12.5 / 1.25k 这类精确刻度，不用 toFixed(1) 把非整刻度读成相邻值。
  const scaled = Number((v / unit).toFixed(2));
  return String(scaled) + suffix;
}
function usageChart(rows, series, secondaryAxis) {
  // 各轴按自身峰值取整；只有明确有 embedding 数据的轴才打开，避免把 0 画成一条独立的线。
  const primaryPeak = Math.max(0, ...series.filter(s => !s.embedding).flatMap(s => s.values));
  const secondaryPeak = Math.max(0, ...series.filter(s => s.embedding).flatMap(s => s.values));
  const primary = { peak: primaryPeak, max: usageAxisMax(primaryPeak) };
  const secondary = secondaryAxis && secondaryPeak > 0
    ? { peak: secondaryPeak, max: usageAxisMax(secondaryPeak) }
    : null;
  // 右轴是否真正打开必须与右轴对象同源；embedding 全零时不能预留 38/48px 空白。
  const W = 420, H = 180, L = 42, R = secondary ? 48 : 8, T = 12, B = 24;
  const iw = W - L - R, ih = H - T - B;
  const n = rows.length;
  const max = primary.max;
  const X = i => (n <= 1 ? L + iw / 2 : L + iw * i / (n - 1));
  const Y = (v, axis) => T + ih - ih * (axis.max > 0 ? v / axis.max : 0);
  let g = "";
  for (let k = 0; k <= 4; k++) {
    const yy = T + ih * k / 4;
    g += '<line x1="' + L + '" y1="' + yy + '" x2="' + (W - R) + '" y2="' + yy +
      '" stroke="#e4e2dc" stroke-width="1"/>' +
      '<text x="' + (L - 7) + '" y="' + (yy + 4) + '" text-anchor="end" ' +
      'font-family="ui-monospace,monospace" font-size="11" fill="#8a8782">' +
      usageAxisText(max * (1 - k / 4)) + "</text>";
    if (secondary) {
      g += '<text x="' + (W - R + 7) + '" y="' + (yy + 4) + '" text-anchor="start" ' +
        'font-family="ui-monospace,monospace" font-size="11" fill="#8a8782">' +
        usageAxisText(secondary.max * (1 - k / 4)) + "</text>";
    }
  }
  let idxs;
  if (n <= 7) idxs = rows.map((_, i) => i);
  else idxs = [0, Math.floor((n - 1) / 2), n - 1];
  idxs.forEach(i => {
    g += '<text x="' + X(i) + '" y="' + (H - 6) + '" text-anchor="middle" ' +
      'font-family="ui-monospace,monospace" font-size="11" fill="#8a8782">' +
      esc((rows[i].date || "").slice(5)) + "</text>";
  });
  series.forEach(s => {
    const axis = secondary && s.embedding ? secondary : primary;
    const pts = s.values.map((v, i) => X(i) + "," + Y(v, axis)).join(" ");
    g += '<polyline points="' + pts + '" fill="none" stroke="' + s.color +
      '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"' +
      (s.dash ? ' stroke-dasharray="4 4"' : "") + "/>";
    s.values.forEach((v, i) => {
      g += '<circle cx="' + X(i) + '" cy="' + Y(v, axis) + '" r="2.6" fill="' + s.color + '">' +
        "<title>" + esc(rows[i].date) + " · " + esc(s.label) + " " + num(v) + "</title></circle>";
    });
  });
  const axisLabels = secondary
    ? "；左轴：" + esc(series.filter(s => !s.embedding).map(s => s.label).join("、")) +
      "；右轴：" + esc(series.filter(s => s.embedding).map(s => s.label).join("、"))
    : "";
  return '<svg class="spark" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="用量趋势' +
    axisLabels + '">' + g + "</svg>";
}
function usageHasSecondaryAxis(series) {
  return series.some(s => s.embedding && s.values.some(v => v > 0));
}
function usageChartForSeries(rows, series) {
  return usageChart(rows, series, usageHasSecondaryAxis(series));
}
function usageLegend(series, secondaryAxis) {
  return '<div class="chartlegend">' + series.map(s => {
    const axis = secondaryAxis ? (s.embedding ? "（右轴）" : "（左轴）") : "";
    return "<span><i style=\"background:" + s.color + '"></i>' + esc(s.label) + axis + "</span>";
  }).join("") + "</div>";
}
function row(k, v, cls) {
  return '<div class="row"><span class="row__k">' + k + '</span><span class="row__v ' + (cls || "") + '">' + v + "</span></div>";
}
function chip(t, kind) { return '<span class="chip ' + (kind || "") + '">' + t + "</span>"; }
function panel(label, note, inner) {
  return '<div class="panel"><div class="panel__hd mono">' + label +
    (note ? "<em>" + esc(note) + "</em>" : "") + '</div><div class="panel__bd">' + inner + "</div></div>";
}
function secHead(n, title, en) {
  return '<div class="sec-head"><span class="mono sec-head__num">' + n + '</span>' +
    '<span class="sec-head__title">' + title + '</span>' +
    '<span class="mono sec-head__en">' + en + "</span></div>";
}
function stat(k, v, x) {
  return '<div class="stat"><div class="mono stat__k">' + k +
    '</div><div class="stat__v">' + v + "</div>" + (x ? '<div class="stat__x">' + x + "</div>" : "") + "</div>";
}
/* 表格装饰：外包 .tbl__wrap 滚动盒 + 按表头给每个 td 写 data-label
   （窄屏 CSS 据此把 ≤6 列的表改成卡片）。每次渲染/轮询后调用，幂等：
   已包过的不重复包，表头变了会重写 data-label。 */
function decorateTables(root) {
  const scope = root || document;
  if (!scope || !scope.querySelectorAll) return;
  for (const tb of scope.querySelectorAll("table.tbl")) {
    const head = tb.querySelector("thead");
    const labels = head ? Array.from(head.querySelectorAll("th")).map(th => (th.textContent || "").trim()) : [];
    // >6 列不卡片化：窄屏继续靠 .tbl__wrap 横滚兜底，不硬塞成卡片
    tb.classList.toggle("tbl--wide", labels.length > 6);
    for (const tr of tb.querySelectorAll("tbody tr")) {
      Array.from(tr.children).forEach((td, i) => {
        if (td.tagName !== "TD") return;
        td.setAttribute("data-label", labels[i] || "");
      });
    }
    const parent = tb.parentNode;
    if (parent && parent.classList && parent.classList.contains("tbl__wrap")) continue;
    const wrap = document.createElement("div");
    wrap.className = "tbl__wrap";
    if (parent) {
      parent.insertBefore(wrap, tb);
      wrap.appendChild(tb);
    }
  }
}

let view = "overview";
let lastSettings = null;
let statsState = { at: 0 };
// 总览用量趋势的显示范围（数据后端一次给 15 天，切换只重绘不再追加请求）
let usageRange = 7;
function setUsageRange(n) { usageRange = n === 15 ? 15 : 7; load(); }
/* 窄屏导航是横向滚动条：右侧还有 tab 没滚到时挂 tabs--more（CSS 边缘渐隐提示） */
function syncTabsHint() {
  const bar = document.querySelector(".tabs");
  if (!bar) return;
  bar.classList.toggle("tabs--more", bar.scrollWidth - bar.clientWidth - bar.scrollLeft > 4);
}
/* 页面进入动画：子元素依次由下向上归位（staggered translateY + opacity）。
   JS 负责给当前视图的直接子块（单层包装如下钻）写 [data-enter-item] 和 --enter-i；
   CSS 的 .view--enter 才播放，不会改动 hidden / 事件，也避开星云等自带 transform 的容器。 */
const ENTER_STAGGER_MS = 45;
const ENTER_MAX_INDEX = 8;
const ENTER_DURATION_MS = 340;
let viewEnterPending = false;
function enterItems(root) {
  if (!root) return [];
  let items = Array.from(root.children || []);
  // 有的视图把内容包在一层 #nebOut/#cronOut/#statsOut 里：下钻一层才能逐块上浮
  while (items.length === 1 && items[0].children && items[0].children.length > 1) {
    items = Array.from(items[0].children);
  }
  return items.filter(function (el) {
    return !el.hidden && el.getAttribute("aria-hidden") !== "true";
  });
}
function clearViewEnter(root) {
  if (!root) return;
  if (root._enterTimer) {
    clearTimeout(root._enterTimer);
    root._enterTimer = 0;
  }
  root.classList.remove("view--enter");
  if (root.querySelectorAll) {
    root.querySelectorAll("[data-enter-item]").forEach(function (el) {
      el.removeAttribute("data-enter-item");
      if (el.style && el.style.removeProperty) el.style.removeProperty("--enter-i");
    });
  }
}
function playViewEnter(root) {
  if (!root) return;
  clearViewEnter(root);
  const reduced = typeof window !== "undefined" && window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduced) return;
  const items = enterItems(root);
  if (!items.length) return;
  items.forEach(function (el, i) {
    const idx = Math.min(i, ENTER_MAX_INDEX);
    el.setAttribute("data-enter-item", "");
    if (el.style && el.style.setProperty) el.style.setProperty("--enter-i", String(idx));
  });
  void root.offsetWidth; // 重排以重启动画
  root.classList.add("view--enter");
  const maxIdx = Math.min(items.length - 1, ENTER_MAX_INDEX);
  root._enterTimer = setTimeout(function () {
    root._enterTimer = 0;
    clearViewEnter(root);
  }, ENTER_DURATION_MS + maxIdx * ENTER_STAGGER_MS + 30);
}
function currentViewPane() {
  const panes = {
    overview: "overviewView", settings: "settingsView", model: "modelView", tts: "ttsView",
    mcp: "mcpView", persona: "personaView", memory: "memoryView", backup: "backupView",
    stats: "statsView", nudge: "nudgeView", cron: "cronView", logs: "logsView",
  };
  return document.getElementById(panes[view] || "overviewView");
}
function flushViewEnter() {
  if (!viewEnterPending) return;
  viewEnterPending = false;
  const pane = currentViewPane();
  if (!pane) return;
  const items = enterItems(pane);
  // 首屏渲染只改了子内容（如总览的 hero/sections 内部）且入口动画仍在播时不要重启
  if (pane.classList.contains("view--enter") && items.length &&
      items.every(function (el) { return el.hasAttribute("data-enter-item"); })) return;
  playViewEnter(pane);
}
function setView(v) {
  const changed = v !== view;
  view = v;
  // 切 tab 前收起「⋯」菜单：留在隐藏面板里的展开态会让新视图的轮询一直跳过
  // （doLoad 的 rowActsOpen 守卫只看文档里有没有展开菜单，不看可见性）
  closeRowActs();
  const tabs = [["overview", "Overview", "overviewView"], ["settings", "Settings", "settingsView"], ["model", "Model", "modelView"], ["tts", "Tts", "ttsView"], ["mcp", "Mcp", "mcpView"], ["persona", "Persona", "personaView"], ["memory", "Memory", "memoryView"], ["backup", "Backup", "backupView"], ["stats", "Stats", "statsView"], ["nudge", "Nudge", "nudgeView"], ["cron", "Cron", "cronView"], ["logs", "Logs", "logsView"]];
  let target = null;
  for (const [key, tab, div] of tabs) {
    document.getElementById("tab" + tab).classList.toggle("is-on", v === key);
    const pane = document.getElementById(div);
    pane.hidden = v !== key;
    if (v === key) target = pane;
    else clearViewEnter(pane);
  }
  // 当前 tab 滚进可视区（block:'nearest' 不动页面纵向位置，避免吸顶条把页面拽走）
  const hit = tabs.find(t => t[0] === v);
  const onTab = hit ? document.getElementById("tab" + hit[1]) : null;
  if (onTab && onTab.scrollIntoView) onTab.scrollIntoView({ inline: "center", block: "nearest" });
  syncTabsHint();
  if (target && changed) {
    playViewEnter(target);
    viewEnterPending = true;
  }
  if (v === "logs") logState.dirty = true; // 进入日志视图强制首刷
  if (v === "memory") nebState.dirty = true; // 星云只在进入/手刷时取数
  if (v === "stats") statsState.at = 0; // 进入统计视图强制首刷
  load();
}

// 在途互斥：5s 轮询不等上一次 fetch，响应 >5s 时两个增量请求会带同一游标、
// 同批行追加两次（REVIEW-3ce6e0a..de09478 L2）。手动刷新撞上在途轮询时跳过
// 本次（下个 tick 自带新游标，最多晚 5s）。
let logInFlight = false;
let loadSeq = 0;
async function load() {
  // 改密弹窗打开期间暂停自动轮询/刷新，避免干扰正在编辑的密码表单。
  if (passwordFormActive()) return;
  if (view === "logs") {
    if (logInFlight) return;
    logInFlight = true;
  }
  try {
    await doLoad();
    // 每次渲染/轮询后统一装饰表格（包滚动盒 + data-label），各视图不必各自调用
    decorateTables();
  } finally {
    logInFlight = false;
  }
}
async function doLoad() {
  const afterRender = () => { if (typeof flushViewEnter === "function") flushViewEnter(); };
  // 行操作菜单展开期间不轮询：各视图渲染是整体重写 innerHTML，展开的「⋯」菜单
  // 会连同展开态一起被换掉（实测：点开后什么都不做，5s 后菜单自己关掉）；重渲染
  // 落在 mousedown/mouseup 之间还会吞掉那一下点击。菜单收起后下个 tick 自会补刷。
  if (rowActsOpen()) return;
  // 日志视图：自动刷新关闭时轮询不取数也不推进游标（手动刷新置 dirty）
  if (view === "logs" && !document.getElementById("logAuto").checked && !logState.dirty) return;
  logState.dirty = false;
  // 记忆星云同理：只在进入视图/手动刷新时取数，不跟 5s 轮询（它是观赏图，不是状态面）
  if (view === "memory" && !nebState.dirty) return;
  nebState.dirty = false;
  // 统计页聚合查询重：5s 轮询只当刷新心跳，实际取数按 60s 节流
  if (view === "stats" && Date.now() - statsState.at < 60000) return;
  const seq = ++loadSeq;
  const session = tok();
  const requestView = view;
  const stillCurrent = function () {
    return seq === loadSeq && tok() === session && view === requestView && !passwordFormActive();
  };
  let d;
  try {
    const url = requestView === "settings" || requestView === "model" || requestView === "tts" || requestView === "mcp" ? "api/settings" : requestView === "persona" ? "api/personas" : requestView === "backup" ? "api/backup" : requestView === "nudge" ? "api/nudge" : requestView === "cron" ? "api/cron" : requestView === "logs" ? logUrl() : requestView === "stats" ? "api/group-stats" : requestView === "memory" ? "api/memory/nebula" + (nebState.force ? "?refresh=1" : "") : "api/overview";
    nebState.force = false;
    const r = await fetch(url, { headers: { "Authorization": "Bearer " + session } });
    if (!stillCurrent()) return;
    if (r.status === 401 || r.status === 403) {
      let detail = "";
      try { const j = await r.json(); detail = String((j && j.detail) || ""); } catch (e) {}
      if (!stillCurrent()) return;
      if (r.status === 403 && detail === "password_change_required") {
        document.getElementById("login").hidden = true;
        document.getElementById("app").hidden = true;
        document.getElementById("betaLink").hidden = true;
        document.getElementById("logoutBtn").hidden = true;
        document.getElementById("pwdBtn").hidden = true;
        showPwdModal(true);
        return;
      }
      // 没输过 token 的首访保持安静（401 是常态而非错误）；带 token 被拒才提示
      const had = Boolean(tok());
      document.getElementById("login").hidden = false;
      document.getElementById("app").hidden = true;
      document.getElementById("betaLink").hidden = true;
      document.getElementById("logoutBtn").hidden = true;
      document.getElementById("pwdBtn").hidden = true;
      gateErr(r.status === 403 ? "来源 IP 不在允许列表内。" : (had ? "会话已过期或失效，请重新登录。" : ""));
      return;
    }
    d = await r.json();
    if (!stillCurrent()) return;
  } catch (e) {
    if (stillCurrent()) gateErr("请求失败：" + e);
    return;
  }
  const enteringConsole = document.getElementById("app").hidden;
  document.getElementById("login").hidden = true;
  document.getElementById("app").hidden = false;
  document.getElementById("betaLink").hidden = false;
  document.getElementById("logoutBtn").hidden = false;
  document.getElementById("pwdBtn").hidden = false;
  if (enteringConsole && typeof viewEnterPending !== "undefined") viewEnterPending = true; // 登录进入控制台 / 强制改密完成后补播进入动画
  const when = new Date(d.generated_at * 1000);
  document.getElementById("ts").textContent = when.toLocaleString();
  // 登录页的「上次校验」：成功一次记一次，退出/过期后回到登录页能看到
  document.getElementById("gateLastCheck").textContent = when.toLocaleTimeString();
  if (view === "settings") { renderSettings(d); afterRender(); return; }
  if (view === "model") { renderModelView(d); afterRender(); return; }
  if (view === "tts") { renderTtsView(d); afterRender(); return; }
  if (view === "mcp") { renderMcpView(d); afterRender(); return; }
  if (view === "persona") { renderPersonaView(d); afterRender(); return; }
  if (view === "backup") { renderBackup(d); afterRender(); return; }
  if (view === "logs") { await renderLogs(d); afterRender(); return; }
  if (view === "stats") { statsState.at = Date.now(); renderStats(d); afterRender(); return; }
  if (view === "nudge") { renderNudge(d); afterRender(); return; }
  if (view === "cron") { renderCron(d); afterRender(); return; }
  if (view === "memory") { renderMemory(d); afterRender(); return; }

  const l = d.llm || {};
  const degraded = l.line === "fallback";
  const online = (d.bots || []).length > 0;
  document.getElementById("hdrStatus").innerHTML =
    '<span class="dot ' + (online ? "dot--on" : "dot--off") + '"></span>' +
    (online ? "ONLINE" : "OFFLINE") + " &nbsp;/&nbsp; " + when.toLocaleTimeString();

  /* ---- 首屏数据带 ---- */
  const b = d.budget || {}, t = (b.today || {}), h = b.history || {};
  const used = t.total || 0, cap = b.daily_tokens || 0;
  let hero = "";
  hero += stat("当前模型", esc(l.active || "—"),
    degraded ? chip("备用线路", "chip--hatch") : chip("主线路", "chip--ink"));
  hero += stat("今日对话", num(used) + ' <span class="mono" style="font-size:12px;color:var(--muted)">tok</span>',
    cap ? num(cap) + " 上限 · " + pct(used, cap) + "%" + (b.enforce ? " · 硬闸" : " · 软闸") : "未设上限");
  hero += stat("今日请求", num(t.chat_requests),
    b.cost_today === null || b.cost_today === undefined ? "未配单价" : "≈ " + Number(b.cost_today).toFixed(2) + " 元");
  hero += stat("协议端", online ? (d.bots || []).length + ' <span class="mono" style="font-size:12px;color:var(--muted)">个</span>' : "0",
    online ? "reverse-WS 已连接" : "reverse-WS 未连接");
  document.getElementById("hero").innerHTML = hero;

  /* ---- 首屏用量趋势：两张图并排放在「当前模型 / 协议端」数据带下面 ---- */
  {
    const all = b.series || [];
    let charts = "";
    if (!all.length) {
      charts = panel("用量趋势", "暂无账本",
        '<div class="row row__v--muted">逐日用量账本还没有数据（产生 LLM 调用后出现）</div>');
    } else {
      const rows = all.slice(-usageRange);
      const tokSeries = [
        { label: "对话 token", color: "#111111", values: rows.map(x => Number(x.total) || 0) },
        { label: "embedding token", color: "#8a8782", dash: true, embedding: true, values: rows.map(x => Number(x.embedding_tokens) || 0) },
      ];
      const reqSeries = [
        { label: "对话请求", color: "#111111", values: rows.map(x => Number(x.chat_requests) || 0) },
        { label: "embedding 请求", color: "#8a8782", dash: true, embedding: true, values: rows.map(x => Number(x.embedding_requests) || 0) },
      ];
      // 对话与 embedding 差三四个数量级，共用纵轴会把 embedding 压成贴底的零线。
      // embedding 有数据时独立一轴（含刻度），避免数值被读成 0。
      const embedChart = series => usageChartForSeries(rows, series);
      const rangeBtn = n => '<button type="button" class="chartrange' +
        (usageRange === n ? " is-on" : "") + '" onclick="setUsageRange(' + n + ')">' +
        "<span>近 " + n + " 天</span></button>";
      charts = '<div class="usagecharts__hd"><span class="mono usagecharts__t">用量趋势 · 近 ' +
        usageRange + ' 天</span><div class="chartbar"><span>范围</span>' +
        rangeBtn(7) + rangeBtn(15) + "</div></div>" +
        '<div class="usagecharts__grid">' +
          panel("TOKEN 用量", null,
            embedChart(tokSeries) + usageLegend(tokSeries, usageHasSecondaryAxis(tokSeries))) +
          panel("请求数", null,
            embedChart(reqSeries) + usageLegend(reqSeries, usageHasSecondaryAxis(reqSeries))) +
        "</div>";
    }
    document.getElementById("usageCharts").innerHTML = charts;
  }

  /* ---- 01 运行状态 ---- */
  let s1 = "";
  s1 += panel("LLM 线路",
    degraded ? "DEGRADED" : "PRIMARY",
    row("当前生效", '<span class="mono">' + esc(l.active || "—") + "</span>") +
    row("线路", degraded ? chip("备用 · 主模型不可用", "chip--alert") : chip("主线路", "chip--ink")) +
    row("主模型", '<span class="mono">' + esc(l.primary || "—") + "</span>") +
    row("备用模型", l.fallback ? '<span class="mono">' + esc(l.fallback) + "</span>" : "未配置", "row__v--muted"));
  if (cap) {
    const p = pct(used, cap);
    s1 += panel("今日预算", p + "%",
      row("已用", num(used) + " / " + num(cap)) +
      row("闸门", b.enforce ? chip("硬闸 · 超限拦截", "chip--hatch") : "软闸 · 仅告警") +
      '<div class="bar' + (p >= 100 ? " is-over" : "") + '"><i style="width:' + p + '%"></i></div>');
  }
  s1 += panel("运行组件", null,
    row("记忆后端", '<span class="mono">' + esc(d.memory_backend || "未初始化") + "</span>") +
    row("默认人格", esc(d.persona_default || "（无）")) +
    row("已装 skill", num((d.skills || []).length)) +
    (d.flags ? row("群上下文", d.flags.group_context ? chip("开启", "chip--ink") : "关闭") +
      row("vision", d.flags.vision ? chip("开启", "chip--ink") : "关闭") : ""));
  s1 += panel("协议端", online ? "ONLINE" : "OFFLINE",
    online ? (d.bots || []).map(x => row("bot " + esc(x.self_id), chip("已连接", "chip--ink"))).join("")
      : row("状态", chip("未连接", "chip--alert")));

  /* ---- 02 用量 ---- */
  let s2 = "";
  s2 += panel("今日构成", t.date || null,
    row("prompt", num(t.prompt)) +
    row("completion", num(t.completion)) +
    row("合计", num(t.total)) +
    row("embedding", num(t.embedding_tokens) + " tok / " + num(t.embedding_requests) + " 次", "row__v--muted"));
  s2 += panel("历史累计",
    h.chat_requests ? num(h.chat_requests) + " 次请求" : null,
    row("对话 token", num(h.total)) +
    row("prompt / completion", num(h.prompt) + " / " + num(h.completion)) +
    row("embedding token", num(h.embedding_tokens), "row__v--muted"));
  const models = Object.entries(t.by_model || {})
    .sort((a, c) => (c[1].prompt + c[1].completion) - (a[1].prompt + a[1].completion));
  s2 += panel("今日按模型", models.length ? models.length + " 个" : null,
    models.length
      ? '<table class="tbl"><thead><tr><th>model</th><th class="num">prompt</th>' +
        '<th class="num">completion</th><th class="num">req</th></tr></thead><tbody>' +
        models.map(([m, v]) => "<tr><td>" + esc(m) + '</td><td class="num">' + num(v.prompt) +
          '</td><td class="num">' + num(v.completion) + '</td><td class="num">' + num(v.requests) +
          "</td></tr>").join("") + "</tbody></table>"
      : '<div class="row row__v--muted">今日暂无调用</div>');
  const routes = Object.entries(t.by_route || {})
    .sort((a, c) => (c[1].prompt + c[1].completion) - (a[1].prompt + a[1].completion)).slice(0, 8);
  s2 += panel("今日按路由", routes.length ? "TOP " + routes.length : null,
    routes.length
      ? '<table class="tbl"><thead><tr><th>route</th><th class="num">tok</th>' +
        '<th class="num">req</th></tr></thead><tbody>' +
        routes.map(([k, v]) => "<tr><td>" + esc(k) + '</td><td class="num">' +
          num(v.prompt + v.completion) + '</td><td class="num">' + num(v.requests) +
          "</td></tr>").join("") + "</tbody></table>"
      : '<div class="row row__v--muted">今日暂无调用</div>');

  /* ---- 03 知识库 ---- */
  let s3 = "";
  if (d.kb) {
    const ks = d.kb.stats || {}, kd = d.kb.describe || {};
    s3 += panel("知识库", kd.enabled ? "ENABLED" : "DISABLED",
      row("状态", kd.enabled ? chip("启用", "chip--ink") : "关闭") +
      row("chunks", num(ks.chunks)) +
      row("来源数", num(ks.sources)) +
      row("top_k / 阈值", num(kd.top_k) + " / " + (kd.threshold === null || kd.threshold === undefined ? "—" : kd.threshold)) +
      row("向量", kd.embedding === "on" ? chip("开启", "chip--ink") : "关闭") +
      row("蒸馏 cron", '<span class="mono">' + esc(kd.digest_cron || "—") + "</span>", "row__v--muted"));
  } else {
    s3 += panel("知识库", null, '<div class="row row__v--muted">未初始化</div>');
  }
  const skills = d.skills || [];
  const pub = skills.filter(s => s.permission === "public").length;
  s3 += panel("已注册 skill", skills.length + " 个",
    row("public", num(pub)) +
    row("非 public", num(skills.length - pub)) +
    row("清单", skills.map(s => '<span class="mono">' + esc(s.name) + "</span>").join(" &middot; "), "row--stack"));

  /* ---- 04 事件 ---- */
  const evs = d.recent_events || [];
  let s4 = panel("最近事件", evs.length ? evs.length + " 条" : null,
    evs.length
      ? '<table class="tbl"><thead><tr><th>time</th><th>kind</th><th>detail</th></tr></thead><tbody>' +
        evs.map(e => {
          const detail = Object.fromEntries(Object.entries(e).filter(([k]) => k !== "ts" && k !== "kind"));
          return "<tr><td>" + new Date(e.ts * 1000).toLocaleTimeString() + "</td>" +
            '<td class="kind">' + esc(e.kind) + "</td>" +
            '<td><div class="ev" title="' + esc(JSON.stringify(detail)) + '">' +
            esc(JSON.stringify(detail)) + "</div></td></tr>";
        }).join("") + "</tbody></table>"
      : '<div class="row row__v--muted">暂无事件</div>');
  if (d.errors && d.errors.length) {
    s4 += panel("取数失败的部分", d.errors.length + " 项",
      '<div class="errs">' + d.errors.map(esc).join("\n") + "</div>");
  }

  /* ---- 05 待决定区（P4） ---- */
  /* 三类「发生了但没有结论」的事项：悬空投递 / 被预算拦下 / 没跑成的一次性任务。
     每类自己 try 不到了，区块置灰也不影响其他节。 */
  let s5 = "";
  {
    const p = d.pending;
    if (!p) {
      s5 += panel("待处理事项", null, '<div class="row row__v--muted">取数失败</div>');
    } else {
      /* ① 出站悬空投递：结果不确定 ⇒ 铁律绝不自动重发，列出来等人确认 */
      const oc = p.outbox_uncertain || [];
      s5 += panel("出站悬空投递", oc.length ? oc.length + " 条" : "无",
        oc.length
          ? '<table class="tbl"><thead><tr><th>time</th><th>target</th><th>ref</th><th>原因</th></tr></thead><tbody>' +
            oc.map(e => "<tr><td>" + new Date(e.ts * 1000).toLocaleString() + "</td><td>" +
              '<span class="mono">' + esc(e.target) + "</span></td><td>" + mono(e.ref) +
              "</td><td>" + esc(e.detail || "—") + "</td></tr>").join("") + "</tbody></table>" +
            '<div class="row row__v--muted">结果不确定，铁律是绝不自动重发；确认没送达请手动补发</div>'
          : '<div class="row row__v--muted">没有悬空的出站投递</div>');
      /* ② 被全局打扰预算拦下的主动投递：拦下不补发，只能等明天或调高上限 */
      const bb = p.budget_blocked;
      const bt = bb ? Object.entries(bb.targets || {}).sort((a, c) => c[1].total - a[1].total).slice(0, 8) : [];
      s5 += panel("被打扰预算拦下", bb ? (bt.length ? "上限 " + num(bb.limit) + " / 日" : "无") : null,
        !bb
          ? '<div class="row row__v--muted">取数失败</div>'
          : bt.length
            ? '<table class="tbl"><thead><tr><th>target</th><th class="num">合计</th><th>明细</th></tr></thead><tbody>' +
              bt.map(([t, v]) => "<tr><td>" + '<span class="mono">' + esc(t) + "</span></td>" +
                '<td class="num">' + num(v.total) + "</td><td>" +
                Object.entries(v).filter(([k]) => k !== "total").map(([k, n]) => esc(k) + " " + num(n)).join(" &middot; ") +
                "</td></tr>").join("") + "</tbody></table>" +
              '<div class="row row__v--muted">已拦下的主动投递不会补发；' + esc(bb.day || "") +
                " 上限 " + num(bb.limit) + "/日（AGENT_NOTIFY_DAILY_LIMIT，0 = 不限）</div>"
            : '<div class="row row__v--muted">今天没有被拦下的主动投递</div>');
      /* ③ 待处理的一次性 job：按 state.json 的 last_status 判定（跑成的不再挂榜） */
      const js = p.one_shot_jobs || [];
      s5 += panel("待处理的一次性任务", (p.one_shot_jobs_total || 0) ? p.one_shot_jobs_total + " 个" : "无",
        js.length
          ? '<table class="tbl"><thead><tr><th>id</th><th>目标</th><th>cron</th><th>下次</th><th>状态</th></tr></thead><tbody>' +
            js.map(j => "<tr><td>" + '<span class="mono">' + esc(j.id) + "</span></td><td>" +
              '<span class="mono">' + esc(j.to) + "</span></td><td>" + mono(j.cron) + "</td><td>" +
              (j.overdue ? chip("已过期", "chip--ink") : (j.next_run_at_ms ? new Date(j.next_run_at_ms).toLocaleString() : "—")) +
              "</td><td>" + esc(j.last_status || "—") + "</td></tr>").join("") + "</tbody></table>" +
            (p.one_shot_jobs_errors ? '<div class="errs">jobs.json 里有 ' + num(p.one_shot_jobs_errors) + " 条解析不过的条目，它们一条都不会跑</div>" : "")
          : '<div class="row row__v--muted">没有待处理的一次性任务</div>');
      if (p.errors && p.errors.length) {
        s5 += panel("取数失败的部分", p.errors.length + " 项",
          '<div class="errs">' + p.errors.map(esc).join("\n") + "</div>");
      }
    }
  }
  document.getElementById("sections").innerHTML =
    '<section class="sec">' + secHead("01", "运行状态", "RUNTIME") +
      '<div class="sec__grid">' + s1 + "</div></section>" +
    '<section class="sec">' + secHead("02", "用量与成本", "USAGE") +
      '<div class="sec__grid">' + s2 + "</div></section>" +
    '<section class="sec">' + secHead("03", "知识与技能", "KNOWLEDGE") +
      '<div class="sec__grid">' + s3 + "</div></section>" +
    '<section class="sec">' + secHead("04", "事件", "EVENTS") +
      '<div class="sec__grid">' + s4 + "</div></section>" +
    '<section class="sec">' + secHead("05", "待决定区", "PENDING") +
      '<div class="sec__grid">' + s5 + "</div></section>";
  afterRender();
}
"""
