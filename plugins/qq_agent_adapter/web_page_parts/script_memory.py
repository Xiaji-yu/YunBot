"""管理页面 JavaScript：记忆星云视图。"""

_MEMORY = r"""/* ---- 记忆星云 ----------------------------------------------------------
   只画结构化分簇（类型 → 子簇），不画语义投影：短期记忆没有向量，且 1024d→3d
   只保留约 26% 的近邻结构。悬停出概览、点击取单条详情（独立接口 + 审计）。
   连线只画归属（成员 → 簇核）——没有 embedding 就没有语义连线，别加随机连点。 */
let nebState = {
  dirty: true, force: false, built: false, data: null,
  rotY: -0.22, rotX: 0.16, zoom: 1.35,
  drag: null, moved: 0, sel: null, raf: 0,
  // 多指状态：pointerId → {x,y}。单指旋转、双指捏合缩放；
  // 没有这张表时第二根手指会直接覆盖 drag，移动端双指只会乱转。
  pointers: new Map(), pinch: null
};
const NEB_ZOOM_MIN = 0.55, NEB_ZOOM_MAX = 3.4;
const NEB_KIND = [
  {c: "rgba(233,229,216,1)", r: 1.7, a: 0.95},
  {c: "rgba(150,150,172,.9)", r: 1.0, a: 0.55},
  {c: "rgba(143,180,208,1)", r: 3.0, a: 1.0},
  {c: "rgba(92,107,122,.9)", r: 0.9, a: 0.5}
];
let nebSprites = {};

function nebulaRefresh() { nebState.force = true; nebState.dirty = true; load(); }

function nebSkeleton() {
  return '<div class="nebwrap"><div class="nebhd">' +
    '<span class="mono">MEMORY NEBULA</span><span class="mono" id="nebMeta">&mdash;</span>' +
    '<button class="btn" onclick="nebulaRefresh()"><span>刷新</span></button></div>' +
    '<div class="nebbody"><div class="nebcanvas">' +
    '<canvas id="nebCv"></canvas><canvas id="nebCv2"></canvas>' +
    '<div class="nebtip" id="nebTip"></div><div class="nebcard" id="nebCard"></div></div>' +
    // 详情外包一层可折叠外壳：桌面折叠条隐藏、aside 直接当第二列；
    // 窄屏默认收起，点一个点（或点折叠条）才展开
    '<div class="nebsheet" id="nebSheet">' +
    '<button type="button" class="nebsheet__bar" id="nebSheetBar" aria-expanded="false" onclick="nebToggleDetail()">' +
    '<span>详情</span><i class="nebsheet__hint" id="nebSheetHint">点一个点看详情</i></button>' +
    '<aside class="nebdetail" id="nebDetail"><div class="nebdph">点一个点看详情</div></aside></div></div>' +
    '<div class="neblegend mono"><span><i class="nebdot nebdot--fact"></i>长期事实</span>' +
    '<span><i class="nebdot nebdot--kb"></i>知识块（抽样）</span>' +
    '<span><i class="nebdot nebdot--session"></i>会话</span>' +
    '<span><i class="nebdot nebdot--orbit"></i>时间轨道</span></div>' +
    '<div class="nebgrid" id="nebPanel"></div></div>';
}

function nebSprite(i) {
  const k = NEB_KIND[i], rad = Math.max(3, Math.round(k.r * 2.4));
  const s = document.createElement("canvas");
  s.width = s.height = rad * 2;
  const g = s.getContext("2d");
  const gr = g.createRadialGradient(rad, rad, 0, rad, rad, rad);
  gr.addColorStop(0, k.c);
  gr.addColorStop(0.35, k.c);
  gr.addColorStop(1, "rgba(0,0,0,0)");
  g.fillStyle = gr;
  g.beginPath(); g.arc(rad, rad, rad, 0, 6.284); g.fill();
  return s;
}

/* 权重 = 簇的真实总量（该用户事实数 / 该源知识块数 / 该会话消息数）。
   取 log 是为了让 4000 条的大源压不住 5 条的小源——线性缩放会让小簇彻底消失。 */
function nebWeights(d) {
  let mx = 1;
  for (const c of (d.clusters || [])) if (c.size > mx) mx = c.size;
  nebState.maxSize = mx;
  nebState.logMax = Math.log10(1 + mx);
}
function nebW(size) {
  return Math.min(1, Math.log10(1 + Math.max(0, size)) / (nebState.logMax || 1));
}

function nebGeom(cv) {
  const r = cv.getBoundingClientRect();
  return {w: Math.max(280, Math.round(r.width || 280)), h: Math.max(240, Math.round(r.height || 240))};
}

/* 两级旋转（绕 X 倾斜 + 绕 Y 自转）+ 透视缩放。 */
function nebProject(p, w, h) {
  const rx = nebState.rotX, ry = nebState.rotY;
  const cx = Math.cos(rx), sx = Math.sin(rx);
  const y1 = p[1] * cx - p[2] * sx;
  const z1 = p[1] * sx + p[2] * cx;
  const cy = Math.cos(ry), sy = Math.sin(ry);
  const x2 = p[0] * cy - z1 * sy;
  const z2 = p[0] * sy + z1 * cy;
  const sc = nebState.zoom / (1.55 + z2 * 0.55);
  return {x: w / 2 + x2 * w * 0.46 * sc, y: h / 2 - y1 * h * 0.42 * sc, z: z2, sc: sc};
}

const NEB_LINK = [
  {c: "rgba(233,229,216,", a: 0.55},
  {c: "rgba(150,150,172,", a: 0.30},
  {c: "rgba(143,180,208,", a: 0.42},
  {c: "rgba(110,140,170,", a: 0.26}
];

function nebLinks(ctx, pts, clusters, g) {
  const buckets = {};
  for (const p of pts) (buckets[p[4]] = buckets[p[4]] || []).push(p);
  ctx.lineWidth = 1;
  for (const cid in buckets) {
    const c = clusters[cid];
    if (!c) continue;
    const arr = buckets[cid];
    // 每簇最多 6 条：全连上会把 1600 个知识块糊成实心团，子簇结构反而消失
    const step = Math.max(1, Math.ceil(arr.length / 6));
    const target = nebProject([c.x, c.y, c.z], g.w, g.h);
    const wt = nebW(c.size);
    for (let i = 0; i < arr.length; i += step) {
      const p = arr[i], spec = NEB_LINK[p[3]] || NEB_LINK[1];
      const q = nebProject(p, g.w, g.h);
      const alpha = Math.min(0.8, spec.a * (0.35 + wt));
      ctx.strokeStyle = spec.c + alpha.toFixed(3) + ")";
      ctx.beginPath();
      ctx.moveTo(q.x, q.y);
      ctx.lineTo(target.x, target.y);
      ctx.stroke();
    }
  }
}

function nebDraw() {
  const cv = document.getElementById("nebCv");
  if (!cv) return;
  const d = nebState.data || {};
  const pts = d.points || [];
  const clusters = d.clusters || [];
  const g = nebGeom(cv);
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  // 只在尺寸变化时重设宽度：拖动时每帧给 canvas.width 赋值会重新分配位图，
  // 900×600@2x 每帧 8MB，掉帧就是这么来的
  const cw = Math.round(g.w * dpr), ch = Math.round(g.h * dpr);
  if (cv.width !== cw || cv.height !== ch) { cv.width = cw; cv.height = ch; }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, g.w, g.h);
  for (let i = 0; i < 4; i++) if (!nebSprites[i]) nebSprites[i] = nebSprite(i);

  nebLinks(ctx, pts, clusters, g);

  const proj = pts.map((p) => nebProject(p, g.w, g.h));
  const order = proj.map((_q, i) => i).sort((a, b) => proj[a].z - proj[b].z);
  for (const i of order) {
    const p = pts[i], k = NEB_KIND[p[3]] || NEB_KIND[1];
    const cluster = clusters[p[4]];
    const wt = cluster ? nebW(cluster.size) : 0;
    const q = proj[i];
    const alpha = k.a * (0.40 + 0.60 * (1 - (q.z + 1) / 2)) * (0.45 + 0.55 * wt);
    const rad = k.r * q.sc * (0.75 + 1.15 * wt);
    ctx.globalAlpha = Math.max(0.07, alpha);
    ctx.drawImage(nebSprites[p[3]] || nebSprites[1],
      q.x - rad * 1.8, q.y - rad * 1.8, rad * 3.6, rad * 3.6);
  }

  // 簇核放在最上层：权重越高，核越大越亮（"这个源/这个人的记忆有多少"）
  for (const c of clusters) {
    const wt = nebW(c.size);
    const q = nebProject([c.x, c.y, c.z], g.w, g.h);
    const r = (5 + 17 * wt) * q.sc * 0.9;
    ctx.globalAlpha = Math.min(0.85, 0.16 + 0.5 * wt);
    ctx.drawImage(nebSprites[c.tier] || nebSprites[1], q.x - r, q.y - r, r * 2, r * 2);
  }

  if (nebState.sel) {
    const q = nebProject(nebState.sel, g.w, g.h);
    ctx.globalAlpha = 0.9;
    ctx.strokeStyle = "#f0ece0";
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(q.x, q.y, 10, 0, 6.284); ctx.stroke();
  }
  ctx.globalAlpha = 1;

  const tip = document.getElementById("nebTip");
  if (tip) {
    tip.innerHTML = "POINTS " + num(pts.length) +
      "<br>拖动旋转 · 滚轮/双指缩放<br>点击看点详情";
  }
  nebBind(cv);
}

/* 拖拽只走 rAF 节流：pointermove 一帧能来好几个，直接重绘 2500 点会掉帧。
   这不是常驻动画——没有拖动就没有任何重绘。 */
function nebRedraw() {
  if (nebState.raf) return;
  nebState.raf = requestAnimationFrame(() => { nebState.raf = 0; nebDraw(); });
}

function nebClampZoom(z) {
  return Math.max(NEB_ZOOM_MIN, Math.min(NEB_ZOOM_MAX, z));
}
/* 捏合缩放的比例：以按下时的两指距离为基准，按当前距离等比缩放。
   距离为 0（两指重合/单指）时保持原值，避免除零把 zoom 变成 NaN。 */
function nebPinchZoom(startZoom, startDist, curDist) {
  if (!(startDist > 0) || !(curDist > 0)) return startZoom;
  return nebClampZoom(startZoom * (curDist / startDist));
}
function nebDist(a, b) {
  const dx = a.x - b.x, dy = a.y - b.y;
  return Math.hypot(dx, dy);
}
/* 双指时把剩余的那根手指重新锚定为拖拽起点：否则松开一指后旋转会从旧起点跳一下 */
function nebReanchor() {
  if (nebState.pointers.size !== 1) { nebState.drag = null; return; }
  const p = [...nebState.pointers.values()][0];
  nebState.drag = {x: p.x, y: p.y, ry: nebState.rotY, rx: nebState.rotX};
}
function nebBind(cv) {
  if (cv.dataset.bound) return;
  cv.dataset.bound = "1";
  cv.addEventListener("pointerdown", (e) => {
    nebState.pointers.set(e.pointerId, {x: e.clientX, y: e.clientY});
    try { cv.setPointerCapture(e.pointerId); } catch (_) { /* 老浏览器忽略 */ }
    if (nebState.pointers.size === 1) {
      nebState.drag = {x: e.clientX, y: e.clientY, ry: nebState.rotY, rx: nebState.rotX};
      nebState.moved = 0;
      nebState.pinch = null;
    } else if (nebState.pointers.size === 2) {
      const [a, b] = [...nebState.pointers.values()];
      nebState.pinch = {dist: Math.max(1, nebDist(a, b)), zoom: nebState.zoom};
      nebState.drag = null;
      nebState.moved = 999;  // 双指手势不算点击
    }
  });
  cv.addEventListener("pointermove", (e) => {
    if (nebState.pointers.has(e.pointerId)) {
      nebState.pointers.set(e.pointerId, {x: e.clientX, y: e.clientY});
    }
    if (nebState.pinch && nebState.pointers.size >= 2) {
      const [a, b] = [...nebState.pointers.values()];
      nebState.zoom = nebPinchZoom(nebState.pinch.zoom, nebState.pinch.dist, nebDist(a, b));
      nebState.moved = 999;
      nebRedraw();
      return;
    }
    if (nebState.drag && nebState.pointers.size === 1) {
      const dx = e.clientX - nebState.drag.x, dy = e.clientY - nebState.drag.y;
      nebState.moved = Math.max(nebState.moved, Math.abs(dx) + Math.abs(dy));
      nebState.rotY = nebState.drag.ry + dx * 0.008;
      nebState.rotX = Math.max(-1.25, Math.min(1.25, nebState.drag.rx + dy * 0.006));
      nebRedraw();
      return;
    }
    if (!nebState.pointers.size) nebHover(e);  // 悬停只属于鼠标
  });
  const end = (e) => {
    const had = nebState.pointers.delete(e.pointerId);
    if (nebState.pinch) {
      if (nebState.pointers.size < 2) nebState.pinch = null;
      nebReanchor();
      if (!nebState.pointers.size) nebState.drag = null;
      return;
    }
    const dragged = nebState.moved > 6;
    nebState.drag = null;
    if (had && !dragged && nebState.pointers.size === 0) nebClick(e);
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", (e) => {
    nebState.pointers.delete(e.pointerId);
    if (nebState.pointers.size < 2) nebState.pinch = null;
    nebReanchor();
  });
  cv.addEventListener("pointerleave", () => { if (!nebState.pointers.size) nebLeave(); });
  cv.addEventListener("wheel", (e) => {
    e.preventDefault();
    const k = e.deltaY > 0 ? 0.9 : 1.1;
    nebState.zoom = nebClampZoom(nebState.zoom * k);
    nebRedraw();
  }, {passive: false});
}

/* 命中测试：阈值按像素面积给，滚轮放大后点变远也不会"点不中" */
function nebPick(e, limit) {
  const cv = document.getElementById("nebCv");
  const g = nebGeom(cv);
  const r = cv.getBoundingClientRect();
  const mx = e.clientX - r.left, my = e.clientY - r.top;
  const d = nebState.data || {};
  let best = null, bd = 1e9;
  for (const p of (d.points || [])) {
    const q = nebProject(p, g.w, g.h);
    const dd = (q.x - mx) * (q.x - mx) + (q.y - my) * (q.y - my);
    if (dd < bd) { bd = dd; best = {q: q, p: p, cluster: (d.clusters || [])[p[4]] || null}; }
  }
  return bd <= (limit || 520) ? best : null;
}

function nebLeave() {
  const ov = document.getElementById("nebCv2");
  if (ov) {
    const c = ov.getContext("2d");
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.clearRect(0, 0, ov.width, ov.height);
  }
  const card = document.getElementById("nebCard");
  if (card) card.innerHTML = "";
}

function nebHover(e) {
  const d = nebState.data || {};
  if (!(d.points || []).length) return;
  const cv = document.getElementById("nebCv");
  const g = nebGeom(cv);
  const hit = nebPick(e, 640);
  const ov = document.getElementById("nebCv2");
  const card = document.getElementById("nebCard");
  if (!ov || !card) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cw = Math.round(g.w * dpr), ch = Math.round(g.h * dpr);
  if (ov.width !== cw || ov.height !== ch) { ov.width = cw; ov.height = ch; }
  const oc = ov.getContext("2d");
  oc.setTransform(dpr, 0, 0, dpr, 0, 0);
  oc.clearRect(0, 0, g.w, g.h);
  if (!hit) { card.innerHTML = ""; return; }
  const tier = hit.p[3];
  const cluster = hit.cluster;
  oc.strokeStyle = tier === 0 ? "#f0ece0" : (tier === 2 ? "#8fb4d0" : "#9a9aac");
  oc.lineWidth = 1;
  oc.beginPath(); oc.arc(hit.q.x, hit.q.y, 9, 0, 6.284); oc.stroke();
  const kind = tier === 0 ? "长期事实" : tier === 1 ? "知识块" : tier === 2 ? "会话" : "时间轨道";
  card.innerHTML = "<b>" + esc(kind) + (cluster ? " · " + esc(cluster.label) : "") + "</b><br>" +
    "<i>" + (cluster ? esc(cluster.size) + " 条 · 上屏 " + esc(cluster.shown) : "—") + "</i><br>" +
    "<i>点击看详情</i>";
}

function nebClick(e) {
  const hit = nebPick(e, 640);
  if (!hit) return;
  nebState.sel = hit.p;
  nebDraw();
  nebDetail(hit);
}

function nebCloseDetail() {
  nebState.sel = null;
  const el = document.getElementById("nebDetail");
  if (el) el.innerHTML = '<div class="nebdph">点一个点看详情</div>';
  nebToggleDetail(false);
  nebDraw();
}

/* 窄屏详情是可折叠底部区：默认收起，点一个点 / 点折叠条才展开。
   桌面端这层外壳只当容器（折叠条 display:none），开关状态不影响布局。 */
function nebToggleDetail(open) {
  const sheet = document.getElementById("nebSheet");
  if (!sheet) return;
  const want = open === undefined ? !sheet.classList.contains("nebsheet--open") : Boolean(open);
  sheet.classList.toggle("nebsheet--open", want);
  const bar = document.getElementById("nebSheetBar");
  if (bar) bar.setAttribute("aria-expanded", want ? "true" : "false");
}

function nebDetailHtml(kind, d) {
  const when = d.created_at ? new Date(d.created_at * 1000).toLocaleString() : "";
  if (kind === "fact") {
    return '<div class="nebdrow"><u>内容</u><div class="nebdtxt">' + esc(d.content || "") + "</div></div>" +
      '<div class="nebdmeta">' + esc(d.user_label || "") +
      (d.source ? " · " + esc(d.source) : "") + (when ? " · " + esc(when) : "") + "</div>";
  }
  if (kind === "kb") {
    return '<div class="nebdrow"><u>知识块</u><div class="nebdtxt">' + esc(d.chunk || "") + "</div></div>" +
      '<div class="nebdmeta">源 #' + esc(d.source_id || "") +
      (when ? " · " + esc(when) : "") + "</div>";
  }
  const rows = (d.recent || []).map((m) =>
    '<div class="nebdrow"><u>' + esc(m.role || "") +
    (m.created_at ? " · " + new Date(m.created_at * 1000).toLocaleTimeString() : "") +
    '</u><div class="nebdtxt">' + esc(m.text || "") + "</div></div>").join("");
  return (d.summary
      ? '<div class="nebdrow"><u>摘要</u><div class="nebdtxt">' + esc(d.summary) + "</div></div>"
      : "") +
    '<div class="nebdmeta">' + esc(d.scope === "group" ? "群聊" : "私聊") + " · " +
    num(d.messages) + " 条消息" +
    ((d.recent || []).length ? " · 最近 " + d.recent.length + " 条" : "") + "</div>" + rows;
}

async function nebDetail(hit) {
  const el = document.getElementById("nebDetail");
  if (!el) return;
  nebToggleDetail(true); // 窄屏详情默认收起，点到点才展开
  const cluster = hit.cluster || {};
  const kind = cluster.tier === 0 ? "fact" : cluster.tier === 1 ? "kb" : "session";
  const id = hit.p[5] || 0;
  const head = '<div class="nebdhd"><b>' + esc(cluster.label || "—") + "</b>" +
    '<button class="btn" onclick="nebCloseDetail()"><span>关闭</span></button></div>';
  if (!id) {
    el.innerHTML = head + '<div class="nebdph">这个点是时间轨道，不代表单条记录。</div>';
    return;
  }
  el.innerHTML = head + '<div class="nebdph">读取中…</div>';
  try {
    const r = await fetch("api/memory/nebula/item?kind=" + kind + "&id=" + id,
      {headers: {"Authorization": "Bearer " + tok()}});
    if (r.status === 401 || r.status === 403) {
      el.innerHTML = head + '<div class="nebdph">会话已过期，请重新登录。</div>';
      return;
    }
    if (!r.ok) throw new Error(r.status === 404 ? "该记录已不存在（可能刚被删除）" : "读取失败 " + r.status);
    el.innerHTML = head + nebDetailHtml(kind, await r.json());
  } catch (err) {
    el.innerHTML = head + '<div class="nebdph">' + esc(String(err.message || err)) + "</div>";
  }
}

function nebPanel(d) {
  const db = d.db || {}, sm = d.sampling || {};
  const meta = document.getElementById("nebMeta");
  if (meta) {
    const t = d.generated_at ? new Date(d.generated_at * 1000).toLocaleTimeString() : "—";
    meta.textContent = ((d.errors || []).length ? "降级 · " + d.errors[0] : "已加载") + " · " + t;
  }
  const cell = (label, value, sub) => '<div class="nebcell"><b>' + value + "</b><i>" +
    label + (sub ? " · " + sub : "") + "</i></div>";
  const panel = document.getElementById("nebPanel");
  if (!panel) return;
  panel.innerHTML =
    cell("知识块", num(db.kb_chunks), "抽样 " + num(sm.shown)) +
    cell("长期事实", num(db.facts), "全部上屏") +
    cell("消息 / 会话", num(db.messages) + " / " + num(db.sessions), "时间轨道") +
    cell("向量维度", db.dim ? db.dim + "d" : "—", "pgvector") +
    cell("知识源", num(db.kb_sources), "每源至少 1 点") +
    cell("用户状态", num(db.user_state), "群人格 " + num(db.group_persona));
}

function renderMemory(d) {
  const out = document.getElementById("nebOut");
  if (!out) return;
  if (!nebState.built) {
    out.innerHTML = nebSkeleton();
    nebState.built = true;
  }
  nebState.data = d;
  nebWeights(d);
  nebPanel(d);
  nebDraw();
}

"""
