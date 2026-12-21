"""管理页面 JavaScript：记忆星云视图（第一人称宇宙 / HUD）。"""

_MEMORY = r"""/* ---- 记忆星云 ----------------------------------------------------------
   宇宙飞船第一视角：摄像机就是飞船，不画船体、不画航迹。每份可见记忆是一颗
   星体，鼠标拖动转向、滚轮缩放、WASD 推进。悬停锁定目标，单击在星体旁打开
   HUD 详情；窄屏回退到底部可折叠详情区。知识库层仍留在后端 payload 里，但
   记忆页不渲染它。不画成员连线：每个簇是一个行星系，由中心恒星和轨道卫星组成。 */
let nebState = {
  dirty: true, force: false, built: false, data: null,
  cam: {x: 1.5, y: 0, z: 52}, vel: {x: 0, y: 0, z: 0},
  yaw: -0.04, pitch: 0, zoom: 1.08, zoomTarget: 1.08,
  keys: new Set(), reduced: false,
  drag: null, moved: 0, sel: null, detailOpen: false, hover: null,
  raf: 0, anim: 0, lastTs: 0, keysBound: false,
  // L4：详情请求竞态。序号校验 + AbortController，旧响应/关闭后的响应不得写 DOM。
  detailSeq: 0, detailController: null,
  // 多指状态：pointerId → {x,y}。单指转向、双指捏合缩放。
  pointers: new Map(), pinch: null
};
const NEB_ZOOM_MIN = 0.55, NEB_ZOOM_MAX = 8;
const NEB_WORLD = 26, NEB_CAM_X = 1.5, NEB_CAM_Y = 0, NEB_CAM_Z = 52;
const NEB_YAW_DEFAULT = -0.04, NEB_PITCH_DEFAULT = 0, NEB_ZOOM_DEFAULT = 1.08;
const NEB_LOOK_SENS = 0.0042, NEB_PITCH_MAX = 1.32;
const NEB_MOVE_SPEED = 30, NEB_DAMP = 7, NEB_EDGE = 140;
const NEB_SKY_R = 150;
const NEB_TIER_KB = 1, NEB_TIER_USER = 3;

/* tier 0 长期事实 / 1 知识库(隐藏) / 2 会话 / 3 用户记忆核心 / 4 时间轨道 */
const NEB_KIND = [
  {c: "rgba(244,236,214,1)", r: 1.9, a: 0.95},
  {c: "rgba(150,150,172,.9)", r: 1.0, a: 0.35},
  {c: "rgba(125,196,232,1)", r: 3.1, a: 1.0},
  {c: "rgba(255,211,132,1)", r: 4.4, a: 1.0},
  {c: "rgba(94,132,168,.9)", r: 1.0, a: 0.58}
];
let nebSprites = {};
let nebField = null;

function nebulaRefresh() { nebState.force = true; nebState.dirty = true; load(); }

function nebSkeleton() {
  return '<div class="nebwrap"><div class="nebhd">' +
    '<span class="mono">MEMORY NEBULA</span><span class="mono" id="nebMeta">&mdash;</span>' +
    '<button class="btn" onclick="nebResetView()"><span>重置视角</span></button>' +
    '<button class="btn" onclick="nebZoomBy(0.8)"><span>缩小</span></button>' +
    '<button class="btn" onclick="nebZoomBy(1.25)"><span>放大</span></button>' +
    '<button class="btn" onclick="nebulaRefresh()"><span>刷新</span></button></div>' +
    '<div class="nebbody"><div class="nebcanvas" id="nebStage">' +
    '<canvas id="nebCv"></canvas><canvas id="nebCv2"></canvas>' +
    '<div class="nebhud" aria-hidden="true">' +
    '<i class="nebcorner nebcorner--tl"></i><i class="nebcorner nebcorner--tr"></i>' +
    '<i class="nebcorner nebcorner--bl"></i><i class="nebcorner nebcorner--br"></i>' +
    '<div class="nebcrosshair"></div>' +
    '<div class="nebhud__aim mono" id="nebHudAim">AIM 000° / +00°</div>' +
    '<div class="nebhud__pos mono" id="nebHudPos">X +0.0 · Y +0.0 · Z +56.0</div>' +
    '<div class="nebhud__zoom mono" id="nebHudZoom">ZOOM ×1.10</div>' +
    '</div>' +
    '<div class="nebtip" id="nebTip"></div><div class="nebcard" id="nebCard"></div>' +
    '<aside class="nebhud__detail" id="nebHudDetail"></aside>' +
    '</div>' +
    // 窄屏详情是可折叠底部区：默认收起，点一个点或点折叠条才展开。
    '<div class="nebsheet" id="nebSheet">' +
    '<button type="button" class="nebsheet__bar" id="nebSheetBar" aria-expanded="false" onclick="nebToggleDetail()">' +
    '<span>详情</span><i class="nebsheet__hint" id="nebSheetHint">点一个星体看详情</i></button>' +
    '<aside class="nebdetail" id="nebDetail"><div class="nebdph">点一个星体看详情</div></aside></div></div>' +
    '<div class="neblegend mono"><span><i class="nebdot nebdot--fact"></i>长期事实</span>' +
    '<span><i class="nebdot nebdot--user"></i>用户记忆核心</span>' +
    '<span><i class="nebdot nebdot--session"></i>会话</span>' +
    '<span><i class="nebdot nebdot--orbit"></i>时间轨道</span></div>' +
    '<div class="nebgrid" id="nebPanel"></div></div>';
}

function nebSprite(i) {
  const k = NEB_KIND[i], rad = Math.max(16, Math.round(k.r * 5));
  const s = document.createElement("canvas");
  s.width = s.height = rad * 2;
  const g = s.getContext("2d");
  const gr = g.createRadialGradient(rad, rad, 0, rad, rad, rad);
  // 星体主体保持实心，只在最外层约 10% 做边缘羽化，避免聚成一团柔光。
  gr.addColorStop(0, "#ffffff");
  gr.addColorStop(0.18, k.c);
  gr.addColorStop(0.9, k.c);
  gr.addColorStop(1, "rgba(0,0,0,0)");
  g.fillStyle = gr;
  g.beginPath(); g.arc(rad, rad, rad, 0, 6.284); g.fill();
  return s;
}

/* 权重 = 簇的真实总量（事实数 / 会话消息数 / 用户记忆权重）。
   取 log 是为了让大簇压不住小簇；知识库层在页面上隐藏，也不参与权重刻度。 */
function nebWeights(d) {
  let mx = 1;
  for (const c of (d.clusters || [])) {
    if (c.tier === NEB_TIER_KB) continue;
    if (c.size > mx) mx = c.size;
  }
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

function nebReduced() {
  try {
    return !!(typeof window !== "undefined" && window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  } catch (_) { return false; }
}

/* 当前相机朝向的正交基：forward / right / up。yaw=0 看向 -Z。 */
function nebLookVectors() {
  const y = nebState.yaw || 0, p = nebState.pitch || 0;
  const cy = Math.cos(y), sy = Math.sin(y), cp = Math.cos(p), sp = Math.sin(p);
  return {
    fx: -sy * cp, fy: sp, fz: -cy * cp,
    rx: cy, ry: 0, rz: -sy,
    ux: sy * sp, uy: cp, uz: cy * sp
  };
}

/* 世界坐标 → 第一人称透视投影。相机后方（depth<=0.6）不绘制。 */
function nebProject(p, w, h) {
  const cam = nebState.cam, V = nebLookVectors();
  const dx = p[0] * NEB_WORLD - cam.x;
  const dy = p[1] * NEB_WORLD - cam.y;
  const dz = p[2] * NEB_WORLD - cam.z;
  const depth = dx * V.fx + dy * V.fy + dz * V.fz;
  if (depth <= 0.6) return null;
  const side = dx * V.rx + dy * V.ry + dz * V.rz;
  const up = dx * V.ux + dy * V.uy + dz * V.uz;
  const focal = Math.min(w, h) * 0.95 * (nebState.zoom || 1);
  const persp = focal / depth;
  return {x: w / 2 + side * persp, y: h / 2 - up * persp, z: depth, sc: persp * 0.055};
}

/* 缓存可见点/簇：知识库层不渲染、不参与拾取和连线。 */
function nebVisible(d) {
  if (nebState._visData !== d) {
    nebState._visData = d;
    nebState._vPoints = (d.points || []).filter((p) => p[3] !== NEB_TIER_KB);
    nebState._vClusters = [];
    (d.clusters || []).forEach((c, i) => {
      if (c.tier !== NEB_TIER_KB) nebState._vClusters.push(i);
    });
  }
  return {points: nebState._vPoints || [], clusters: nebState._vClusters || []};
}

function nebFieldStars() {
  if (nebField) return nebField;
  let seed = 20261219;
  const rnd = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  const out = [];
  for (let i = 0; i < 420; i++) {
    const u = rnd() * 2 - 1, th = rnd() * Math.PI * 2;
    const rr = Math.sqrt(Math.max(0, 1 - u * u));
    out.push({
      x: rr * Math.cos(th), y: u, z: rr * Math.sin(th),
      s: 0.35 + rnd() * 1.15, a: 0.18 + rnd() * 0.52, warm: rnd() < 0.18
    });
  }
  nebField = out;
  return out;
}

/* 深空背景：淡星云 + 随视角转动的稀疏星点（没有船体、没有尾焰/航迹）。 */
function nebBackdrop(ctx, g) {
  const w = g.w, h = g.h;
  const bg = ctx.createLinearGradient(0, 0, w, h);
  bg.addColorStop(0, "#04060c");
  bg.addColorStop(0.55, "#070a14");
  bg.addColorStop(1, "#0b0712");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);
  const n1 = ctx.createRadialGradient(w * 0.28, h * 0.34, 4, w * 0.28, h * 0.34, w * 0.62);
  n1.addColorStop(0, "rgba(44,108,138,.16)");
  n1.addColorStop(0.45, "rgba(30,56,104,.08)");
  n1.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = n1;
  ctx.fillRect(0, 0, w, h);
  const n2 = ctx.createRadialGradient(w * 0.78, h * 0.7, 8, w * 0.78, h * 0.7, w * 0.55);
  n2.addColorStop(0, "rgba(112,54,130,.12)");
  n2.addColorStop(0.5, "rgba(54,32,86,.06)");
  n2.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = n2;
  ctx.fillRect(0, 0, w, h);
  const V = nebLookVectors(), focal = Math.min(w, h) * 0.95;
  const cam = nebState.cam;
  ctx.save();
  for (const s of nebFieldStars()) {
    // 远景星点放在相机周围的球壳上：位置随相机平移产生视差，穿行时才有流动感。
    const dx = s.x * NEB_SKY_R - cam.x;
    const dy = s.y * NEB_SKY_R - cam.y;
    const dz = s.z * NEB_SKY_R - cam.z;
    const depth = dx * V.fx + dy * V.fy + dz * V.fz;
    if (depth <= 0.2) continue;
    const side = dx * V.rx + dy * V.ry + dz * V.rz;
    const up = dx * V.ux + dy * V.uy + dz * V.uz;
    const x = w / 2 + (side / depth) * focal;
    const y = h / 2 - (up / depth) * focal;
    if (x < -4 || x > w + 4 || y < -4 || y > h + 4) continue;
    ctx.globalAlpha = s.a;
    ctx.fillStyle = s.warm ? "#efe2c4" : "#cfe7ff";
    ctx.beginPath(); ctx.arc(x, y, s.s, 0, 6.284); ctx.fill();
  }
  ctx.restore();
}

function nebHud(g) {
  const pos = document.getElementById("nebHudPos");
  if (pos) {
    const cam = nebState.cam, f = (v) => (v >= 0 ? "+" : "") + v.toFixed(1);
    pos.textContent = "X " + f(cam.x) + " · Y " + f(cam.y) + " · Z " + f(cam.z);
  }
  const aim = document.getElementById("nebHudAim");
  if (aim) {
    const deg = ((nebState.yaw * 180 / Math.PI) % 360 + 360) % 360;
    const pitch = nebState.pitch * 180 / Math.PI;
    aim.textContent = "AIM " + String(Math.round(deg)).padStart(3, "0") + "° / " +
      (pitch >= 0 ? "+" : "") + pitch.toFixed(0) + "°";
  }
  const zm = document.getElementById("nebHudZoom");
  if (zm) zm.textContent = "ZOOM ×" + (nebState.zoom || 1).toFixed(2);
}

function nebDraw() {
  const cv = document.getElementById("nebCv");
  if (!cv) return;
  nebState.reduced = nebReduced();
  const d = nebState.data || {};
  const clusters = d.clusters || [];
  const vis = nebVisible(d);
  const pts = vis.points;
  const g = nebGeom(cv);
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  // 只在尺寸变化时重设宽度：移动时每帧给 canvas.width 赋值会重新分配位图。
  const cw = Math.round(g.w * dpr), ch = Math.round(g.h * dpr);
  if (cv.width !== cw || cv.height !== ch) { cv.width = cw; cv.height = ch; }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, g.w, g.h);
  for (let i = 0; i < NEB_KIND.length; i++) if (!nebSprites[i]) nebSprites[i] = nebSprite(i);

  nebBackdrop(ctx, g);

  const proj = new Array(pts.length);
  const drawable = [];
  for (let i = 0; i < pts.length; i++) {
    proj[i] = nebProject(pts[i], g.w, g.h);
    if (proj[i]) drawable.push(i);
  }
  // 远的先画、近的后画（相机深度越大越远）。
  drawable.sort((a, b) => proj[b].z - proj[a].z);
  for (const i of drawable) {
    const p = pts[i], k = NEB_KIND[p[3]] || NEB_KIND[0];
    const cluster = clusters[p[4]];
    // 用户恒星/会话恒星的拾取点由最上层的恒星绘制代表，这里只画卫星。
    if (cluster && (p[3] === NEB_TIER_USER || p[3] === 2) &&
        Math.abs(p[0] - cluster.x) < 1e-4 &&
        Math.abs(p[1] - cluster.y) < 1e-4 &&
        Math.abs(p[2] - cluster.z) < 1e-4) continue;
    const wt = cluster ? nebW(cluster.size) : 0;
    const q = proj[i];
    const fade = Math.max(0.32, Math.min(1, 1.18 - q.z / (NEB_WORLD * 3.4)));
    const alpha = k.a * fade * (0.45 + 0.55 * wt);
    const rad = k.r * q.sc * (0.75 + 1.15 * wt) * (p[3] === NEB_TIER_USER ? 1.25 : 1);
    const d = rad * 2.2;
    ctx.globalAlpha = Math.max(0.08, Math.min(1, alpha));
    ctx.drawImage(nebSprites[p[3]] || nebSprites[0],
      q.x - d / 2, q.y - d / 2, d, d);
  }

  // 按共位坐标而非标签配对：短哈希仍可能碰撞，标签相同不能吞掉别人的恒星。
  const userStars = new Set();
  for (const ci of vis.clusters) {
    const c = clusters[ci];
    if (c && c.tier === NEB_TIER_USER) userStars.add(c.x + "," + c.y + "," + c.z);
  }
  // 恒星放在最上层：权重越高，恒星越大越亮（"这个用户/这个会话的记忆有多少"）。
  // 长期事实簇与用户恒星共位时只画用户恒星，避免两个中心星体叠在一起。
  for (const ci of vis.clusters) {
    const c = clusters[ci];
    if (!c) continue;
    if (c.tier === 0 && userStars.has(c.x + "," + c.y + "," + c.z)) continue;
    const q = nebProject([c.x, c.y, c.z], g.w, g.h);
    if (!q) continue;
    const wt = nebW(c.size);
    const r = (5 + 17 * wt) * q.sc * 0.55;
    ctx.globalAlpha = Math.min(0.9, 0.2 + 0.55 * wt);
    ctx.drawImage(nebSprites[c.tier] || nebSprites[0], q.x - r, q.y - r, r * 2, r * 2);
    if (c.tier === NEB_TIER_USER) {
      ctx.globalAlpha = 0.68;
      ctx.strokeStyle = "rgba(255,211,132,.85)";
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(q.x, q.y, r + 5, 0, 6.284); ctx.stroke();
    }
  }

  const sq = nebState.sel ? nebProject(nebState.sel, g.w, g.h) : null;
  if (sq) {
    ctx.globalAlpha = 0.9;
    ctx.strokeStyle = "#f4ecd6";
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(sq.x, sq.y, 11, 0, 6.284); ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(sq.x - 16, sq.y); ctx.lineTo(sq.x - 11, sq.y);
    ctx.moveTo(sq.x + 11, sq.y); ctx.lineTo(sq.x + 16, sq.y);
    ctx.moveTo(sq.x, sq.y - 16); ctx.lineTo(sq.x, sq.y - 11);
    ctx.moveTo(sq.x, sq.y + 11); ctx.lineTo(sq.x, sq.y + 16);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  if (nebState.detailOpen && nebState.sel) nebPositionDetail(sq, g);
  nebHud(g);
  const tip = document.getElementById("nebTip");
  if (tip) {
    tip.innerHTML = "SIGNALS " + num(pts.length) +
      "<br>拖动转向 · W/A/S/D 穿梭 · 滚轮/双指缩放<br>单击星体读取详情";
  }
  nebBind(cv);
}

/* 拖拽/推进只走 rAF 节流；没有输入就不重绘（无常驻动画循环）。 */
function nebRedraw() {
  if (nebState.raf) return;
  nebState.raf = requestAnimationFrame(() => { nebState.raf = 0; nebDraw(); });
}

function nebClampZoom(z) {
  return Math.max(NEB_ZOOM_MIN, Math.min(NEB_ZOOM_MAX, z));
}
/* 捏合缩放的比例：以按下时的两指距离为基准，按当前距离等比缩放。 */
function nebPinchZoom(startZoom, startDist, curDist) {
  if (!(startDist > 0) || !(curDist > 0)) return startZoom;
  return nebClampZoom(startZoom * (curDist / startDist));
}
function nebDist(a, b) {
  const dx = a.x - b.x, dy = a.y - b.y;
  return Math.hypot(dx, dy);
}
/* 双指松开一根后把剩余手指重新锚定，避免转向从旧起点跳一下。 */
function nebReanchor() {
  if (nebState.pointers.size !== 1) { nebState.drag = null; return; }
  const p = [...nebState.pointers.values()][0];
  nebState.drag = {x: p.x, y: p.y, yaw: nebState.yaw, pitch: nebState.pitch};
}

function nebZoomBy(factor) {
  const base = nebState.zoomTarget == null ? nebState.zoom : nebState.zoomTarget;
  nebState.zoomTarget = nebClampZoom(base * factor);
  if (nebReduced()) nebState.zoom = nebState.zoomTarget;
  else nebStartAnim();
  nebRedraw();
}

function nebMoveDir() {
  const V = nebLookVectors(), ks = nebState.keys;
  let x = 0, y = 0, z = 0;
  if (ks.has("w")) { x += V.fx; y += V.fy; z += V.fz; }
  if (ks.has("s")) { x -= V.fx; y -= V.fy; z -= V.fz; }
  if (ks.has("d")) { x += V.rx; y += V.ry; z += V.rz; }
  if (ks.has("a")) { x -= V.rx; y -= V.ry; z -= V.rz; }
  const mag = Math.hypot(x, y, z);
  if (mag > 1e-6) { x /= mag; y /= mag; z /= mag; }
  return {x: x, y: y, z: z};
}

function nebStep(dt) {
  const reduced = nebReduced();
  const dtc = Math.max(0.001, Math.min(0.05, dt || 0.016));
  const dir = nebMoveDir();
  const tx = dir.x * NEB_MOVE_SPEED, ty = dir.y * NEB_MOVE_SPEED, tz = dir.z * NEB_MOVE_SPEED;
  if (reduced) {
    nebState.vel.x = tx; nebState.vel.y = ty; nebState.vel.z = tz;
  } else {
    const k = 1 - Math.exp(-NEB_DAMP * dtc);
    nebState.vel.x += (tx - nebState.vel.x) * k;
    nebState.vel.y += (ty - nebState.vel.y) * k;
    nebState.vel.z += (tz - nebState.vel.z) * k;
  }
  const cam = nebState.cam;
  cam.x = Math.max(-NEB_EDGE, Math.min(NEB_EDGE, cam.x + nebState.vel.x * dtc));
  cam.y = Math.max(-NEB_EDGE, Math.min(NEB_EDGE, cam.y + nebState.vel.y * dtc));
  cam.z = Math.max(-NEB_EDGE, Math.min(NEB_EDGE, cam.z + nebState.vel.z * dtc));
  const zt = nebState.zoomTarget == null ? nebState.zoom : nebState.zoomTarget;
  if (reduced || Math.abs(zt - nebState.zoom) < 0.0005) {
    nebState.zoom = zt;
  } else {
    nebState.zoom += (zt - nebState.zoom) * (1 - Math.exp(-12 * dtc));
  }
}

function nebNeedsAnim() {
  const v = nebState.vel, zt = nebState.zoomTarget == null ? nebState.zoom : nebState.zoomTarget;
  return nebState.keys.size > 0 || Math.hypot(v.x, v.y, v.z) > 0.02 ||
    Math.abs(zt - nebState.zoom) > 0.001;
}

function nebAnim(ts) {
  nebState.anim = 0;
  if (typeof view !== "undefined" && view !== "memory") return;
  const dt = nebState.lastTs ? (ts - nebState.lastTs) / 1000 : 0.016;
  nebState.lastTs = ts;
  nebStep(dt);
  nebDraw();
  if (nebNeedsAnim()) nebState.anim = requestAnimationFrame(nebAnim);
  else nebState.lastTs = 0;
}

function nebStartAnim() {
  if (nebState.anim) return;
  if (typeof requestAnimationFrame === "undefined") return;
  nebState.anim = requestAnimationFrame(nebAnim);
}

function nebResetView() {
  nebState.cam.x = NEB_CAM_X; nebState.cam.y = NEB_CAM_Y; nebState.cam.z = NEB_CAM_Z;
  nebState.vel.x = 0; nebState.vel.y = 0; nebState.vel.z = 0;
  nebState.yaw = NEB_YAW_DEFAULT; nebState.pitch = NEB_PITCH_DEFAULT;
  nebState.zoom = NEB_ZOOM_DEFAULT; nebState.zoomTarget = NEB_ZOOM_DEFAULT;
  nebState.keys.clear();
  nebRedraw();
}

/* WASD 只作用于记忆页；输入控件获得焦点时不抢键盘。 */
function nebTypingTarget(el) {
  if (!el) return false;
  const tag = String(el.tagName || "").toLowerCase();
  return tag === "input" || tag === "textarea" || tag === "select" || !!el.isContentEditable;
}
function nebKeyAllowed(e) {
  if (!e || e.ctrlKey || e.metaKey || e.altKey) return false;
  if (typeof view !== "undefined" && view !== "memory") return false;
  const key = String(e.key || "").toLowerCase();
  if (key !== "w" && key !== "a" && key !== "s" && key !== "d") return false;
  if (nebTypingTarget(e.target)) return false;
  if (typeof document !== "undefined" && nebTypingTarget(document.activeElement)) return false;
  return true;
}
function nebKeyDown(e) {
  if (!nebKeyAllowed(e)) return;
  if (e.preventDefault) e.preventDefault();
  nebState.keys.add(String(e.key).toLowerCase());
  nebStartAnim();
}
function nebKeyUp(e) {
  const key = String((e && e.key) || "").toLowerCase();
  if (!key) return;
  if (nebState.keys.delete(key)) {
    if (nebReduced()) nebStep(0.001);
    nebStartAnim();
    nebRedraw();
  }
}
function nebBlur() {
  nebState.keys.clear();
  nebState.vel.x = 0; nebState.vel.y = 0; nebState.vel.z = 0;
  nebState.pointers.clear(); nebState.drag = null; nebState.pinch = null;
}
function nebBindKeys() {
  if (nebState.keysBound || typeof window === "undefined" || !window.addEventListener) return;
  nebState.keysBound = true;
  window.addEventListener("keydown", nebKeyDown);
  window.addEventListener("keyup", nebKeyUp);
  window.addEventListener("blur", nebBlur);
  window.addEventListener("resize", nebRedraw);
}

function nebBind(cv) {
  if (cv.dataset.bound) return;
  cv.dataset.bound = "1";
  cv.addEventListener("pointerdown", (e) => {
    nebState.pointers.set(e.pointerId, {x: e.clientX, y: e.clientY});
    try { cv.setPointerCapture(e.pointerId); } catch (_) { /* 老浏览器忽略 */ }
    if (nebState.pointers.size === 1) {
      nebState.drag = {x: e.clientX, y: e.clientY, yaw: nebState.yaw, pitch: nebState.pitch};
      nebState.moved = 0;
      nebState.pinch = null;
      nebLeave();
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
      const z = nebPinchZoom(nebState.pinch.zoom, nebState.pinch.dist, nebDist(a, b));
      nebState.zoom = z;
      nebState.zoomTarget = z;
      nebState.moved = 999;
      nebRedraw();
      return;
    }
    if (nebState.drag && nebState.pointers.size === 1) {
      const dx = e.clientX - nebState.drag.x, dy = e.clientY - nebState.drag.y;
      nebState.moved = Math.max(nebState.moved, Math.abs(dx) + Math.abs(dy));
      // 拖动背景（而非第一人称视角）：鼠标往哪拖，星图就往哪移动。
      nebState.yaw = nebState.drag.yaw + dx * NEB_LOOK_SENS;
      nebState.pitch = Math.max(-NEB_PITCH_MAX,
        Math.min(NEB_PITCH_MAX, nebState.drag.pitch + dy * NEB_LOOK_SENS * 0.8));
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
    const dy = Math.max(-180, Math.min(180, Number(e.deltaY) || 0));
    nebZoomBy(Math.exp(-dy * 0.0024));
  }, {passive: false});
}

/* 命中测试：阈值按屏幕像素给，缩放后星体仍好点中；知识库层不参与。 */
function nebPick(e, limit) {
  const cv = document.getElementById("nebCv");
  if (!cv) return null;
  const g = nebGeom(cv);
  const r = cv.getBoundingClientRect();
  const mx = e.clientX - r.left, my = e.clientY - r.top;
  const d = nebState.data || {};
  const pts = nebVisible(d).points;
  let best = null, bd = 1e9;
  for (const p of pts) {
    const q = nebProject(p, g.w, g.h);
    if (!q) continue;
    const dd = (q.x - mx) * (q.x - mx) + (q.y - my) * (q.y - my);
    if (dd < bd) { bd = dd; best = {q: q, p: p, cluster: (d.clusters || [])[p[4]] || null}; }
  }
  return bd <= (limit || 720) ? best : null;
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
  nebState.hover = null;
}

function nebReticleColor(tier) {
  return tier === 0 ? "#f4ecd6" : tier === 2 ? "#7dc4e8" : tier === NEB_TIER_USER ? "#ffd384" : "#8fa7bd";
}

function nebHover(e) {
  const d = nebState.data || {};
  if (!(nebVisible(d).points || []).length) return;
  const cv = document.getElementById("nebCv");
  if (!cv) return;
  const g = nebGeom(cv);
  const hit = nebPick(e, 720);
  const ov = document.getElementById("nebCv2");
  const card = document.getElementById("nebCard");
  if (!ov || !card) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cw = Math.round(g.w * dpr), ch = Math.round(g.h * dpr);
  if (ov.width !== cw || ov.height !== ch) { ov.width = cw; ov.height = ch; }
  const oc = ov.getContext("2d");
  oc.setTransform(dpr, 0, 0, dpr, 0, 0);
  oc.clearRect(0, 0, g.w, g.h);
  if (!hit) { card.innerHTML = ""; card.style.left = ""; card.style.top = ""; nebState.hover = null; return; }
  nebState.hover = hit.p;
  const tier = hit.p[3], cluster = hit.cluster;
  const col = nebReticleColor(tier);
  oc.strokeStyle = col;
  oc.lineWidth = 1;
  oc.globalAlpha = 0.9;
  oc.beginPath(); oc.arc(hit.q.x, hit.q.y, 12, 0, 6.284); oc.stroke();
  oc.beginPath();
  oc.moveTo(hit.q.x - 18, hit.q.y); oc.lineTo(hit.q.x - 12, hit.q.y);
  oc.moveTo(hit.q.x + 12, hit.q.y); oc.lineTo(hit.q.x + 18, hit.q.y);
  oc.moveTo(hit.q.x, hit.q.y - 18); oc.lineTo(hit.q.x, hit.q.y - 12);
  oc.moveTo(hit.q.x, hit.q.y + 12); oc.lineTo(hit.q.x, hit.q.y + 18);
  oc.stroke();
  oc.globalAlpha = 1;
  const kind = tier === 0 ? "长期事实" : tier === 2 ? "会话" :
    tier === NEB_TIER_USER ? "用户记忆核心" : "时间轨道";
  if (tier === NEB_TIER_USER) {
    card.innerHTML = "<b>" + esc(kind) + (cluster ? " · " + esc(cluster.label) : "") + "</b><br>" +
      "<i>人格 · 关系成长 · 记忆聚合</i><br><i>单击读取详情</i>";
  } else if (tier === 4) {
    card.innerHTML = "<b>" + esc(kind) + (cluster ? " · " + esc(cluster.label) : "") + "</b><br>" +
      "<i>会话时间轨道</i><br><i>单击读取详情</i>";
  } else {
    card.innerHTML = "<b>" + esc(kind) + (cluster ? " · " + esc(cluster.label) : "") + "</b><br>" +
      "<i>" + (cluster ? esc(cluster.size) + " 条 · 上屏 " + esc(cluster.shown) : "—") + "</i><br>" +
      "<i>单击读取详情</i>";
  }
  const cw2 = card.offsetWidth || 182, ch2 = card.offsetHeight || 66;
  let left = hit.q.x + 18;
  if (left + cw2 > g.w - 8) left = hit.q.x - cw2 - 18;
  left = Math.max(8, Math.min(g.w - cw2 - 8, left));
  const top = Math.max(8, Math.min(g.h - ch2 - 8, hit.q.y - ch2 / 2));
  card.style.left = left + "px";
  card.style.top = top + "px";
}

function nebClick(e) {
  const hit = nebPick(e, 720);
  if (!hit) return;
  nebState.sel = hit.p;
  nebDraw();
  nebDetail(hit);
}

function nebCloseDetail() {
  nebState.detailSeq++;
  if (nebState.detailController) {
    nebState.detailController.abort();
    nebState.detailController = null;
  }
  nebState.sel = null;
  nebState.detailOpen = false;
  const hud = document.getElementById("nebHudDetail");
  if (hud) {
    hud.innerHTML = "";
    hud.classList.remove("nebhud__detail--open");
  }
  const el = document.getElementById("nebDetail");
  if (el) el.innerHTML = '<div class="nebdph">点一个星体看详情</div>';
  nebToggleDetail(false);
  nebRedraw();
}

/* 窄屏详情是可折叠底部区：默认收起，点一个点 / 点折叠条才展开。
   桌面端这层外壳隐藏，详情浮在星体旁的 HUD 面板里。 */
function nebToggleDetail(open) {
  const sheet = document.getElementById("nebSheet");
  if (!sheet) return;
  const want = open === undefined ? !sheet.classList.contains("nebsheet--open") : Boolean(open);
  sheet.classList.toggle("nebsheet--open", want);
  const bar = document.getElementById("nebSheetBar");
  if (bar) bar.setAttribute("aria-expanded", want ? "true" : "false");
}

function nebPositionDetail(q, g) {
  const el = document.getElementById("nebHudDetail");
  if (!el || !g) return;
  if (!q) {
    el.classList.remove("nebhud__detail--open");
    return;
  }
  el.classList.add("nebhud__detail--open");
  const pw = el.offsetWidth || 286, ph = el.offsetHeight || 220;
  let left = q.x + 24;
  if (left + pw > g.w - 10) left = q.x - pw - 24;
  left = Math.max(10, Math.min(g.w - pw - 10, left));
  const top = Math.max(10, Math.min(g.h - ph - 10, q.y - 18));
  el.style.left = left + "px";
  el.style.top = top + "px";
}

function nebRepositionDetail() {
  if (!nebState.detailOpen || !nebState.sel) return;
  const cv = document.getElementById("nebCv");
  if (!cv) return;
  const g = nebGeom(cv);
  nebPositionDetail(nebProject(nebState.sel, g.w, g.h), g);
}

function nebDetailHtml(kind, d) {
  const when = d.created_at ? new Date(d.created_at * 1000).toLocaleString() : "";
  if (kind === "fact") {
    return '<div class="nebdrow"><u>内容</u><div class="nebdtxt">' + esc(d.content || "") + "</div></div>" +
      '<div class="nebdmeta">' + esc(d.user_label || "") +
      (d.source ? " · " + esc(d.source) : "") + (when ? " · " + esc(when) : "") + "</div>";
  }
  if (kind === "user") {
    const stats = '<div class="nebdmeta">长期事实 ' + num(d.facts || 0) +
      " · 会话 " + num(d.sessions || 0) + " · 消息 " + num(d.messages || 0) +
      " · 聊天 " + num(d.chat_count || 0) + "</div>";
    const persona = d.persona
      ? '<div class="nebdrow"><u>人格</u><div class="nebdtxt">' + esc(d.persona) + "</div></div>"
      : '<div class="nebdrow"><u>人格</u><div class="nebdph">未设置人格</div></div>';
    const growth = d.persona_growth
      ? '<div class="nebdrow"><u>关系成长</u><div class="nebdtxt">' + esc(d.persona_growth) + "</div></div>"
      : '<div class="nebdrow"><u>关系成长</u><div class="nebdph">暂无成长记录</div></div>';
    return stats + persona + growth;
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

function nebSetDetailHtml(html) {
  const hud = document.getElementById("nebHudDetail");
  if (hud) hud.innerHTML = html;
  const el = document.getElementById("nebDetail");
  if (el) el.innerHTML = html;
}

async function nebDetail(hit) {
  const cluster = hit.cluster || {};
  const kind = cluster.tier === 0 ? "fact" : cluster.tier === NEB_TIER_USER ? "user" : "session";
  const id = hit.p[5] || 0;
  const seq = ++nebState.detailSeq;
  const current = () => nebState.detailOpen && nebState.detailSeq === seq;
  if (nebState.detailController) nebState.detailController.abort();
  const controller = new AbortController();
  nebState.detailController = controller;
  nebState.detailOpen = true;
  nebToggleDetail(true);
  const head = '<div class="nebdhd"><b>' + esc(cluster.label || "—") + "</b>" +
    '<button class="btn" onclick="nebCloseDetail()"><span>关闭</span></button></div>';
  if (hit.q) nebPositionDetail(hit.q, nebGeom(document.getElementById("nebCv")));
  if (!id) {
    nebSetDetailHtml(head + '<div class="nebdph">这个点是时间轨道，不代表单条记录。</div>');
    nebRepositionDetail();
    return;
  }
  nebSetDetailHtml(head + '<div class="nebdph">读取中…</div>');
  try {
    const r = await fetch("api/memory/nebula/item?kind=" + kind + "&id=" + encodeURIComponent(id),
      {headers: {"Authorization": "Bearer " + tok()}, signal: controller.signal});
    if (!current()) return;
    if (r.status === 401 || r.status === 403) {
      nebSetDetailHtml(head + '<div class="nebdph">会话已过期，请重新登录。</div>');
      nebRepositionDetail();
      return;
    }
    if (!r.ok) throw new Error(r.status === 404 ? "该记录已不存在（可能刚被删除）" : "读取失败 " + r.status);
    const data = await r.json();
    if (!current()) return;
    if (nebState.detailController === controller) nebState.detailController = null;
    nebSetDetailHtml(head + nebDetailHtml(kind, data));
    nebRepositionDetail();
  } catch (err) {
    if (err && err.name === "AbortError") return;
    if (!current()) return;
    if (nebState.detailController === controller) nebState.detailController = null;
    nebSetDetailHtml(head + '<div class="nebdph">' + esc(String(err.message || err)) + "</div>");
    nebRepositionDetail();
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
  const factsShown = sm.facts_shown != null ? num(sm.facts_shown) : "—";
  const users = db.users != null ? num(db.users) : "—";
  const coreShown = sm.user_core_shown != null ? num(sm.user_core_shown) : "—";
  panel.innerHTML =
    cell("用户记忆", users, "核心星上屏 " + coreShown) +
    cell("长期事实", num(db.facts), "上屏 " + factsShown) +
    cell("消息 / 会话", num(db.messages) + " / " + num(db.sessions), "时间轨道") +
    cell("用户状态", num(db.user_state), "群人格 " + num(db.group_persona));
}

function renderMemory(d) {
  const out = document.getElementById("nebOut");
  if (!out) return;
  if (!nebState.built) {
    out.innerHTML = nebSkeleton();
    nebState.built = true;
  }
  nebState.reduced = nebReduced();
  nebState.data = d;
  nebWeights(d);
  nebPanel(d);
  nebBindKeys();
  nebDraw();
}

"""
