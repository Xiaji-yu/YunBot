// 记忆星云第一人称手势/飞行断言：node tests/nebula_dom_test.js <提取后的页面 JS>
// 由 tests/test_web_layout.py::TestNebulaJs 调用（无 node 的环境 skip）。
// 覆盖：单指转向（yaw/pitch）/ 双指按距离比缩放 / 捏合不算点击 /
// 松开一指后重新锚定 / pointercancel 清理 / WASD 推进与输入框保护。
const fs = require("fs");
const page = fs.readFileSync(process.argv[2], "utf8");

function extractFn(name) {
  const i = page.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing function " + name);
  const b = page.indexOf("{", i);
  let depth = 0;
  for (let j = b; j < page.length; j++) {
    const c = page[j];
    if (c === "{") depth++;
    else if (c === "}") { depth--; if (depth === 0) return page.slice(i, j + 1); }
  }
  throw new Error("unbalanced " + name);
}

const constMatch = page.match(/const NEB_ZOOM_MIN = ([0-9.]+), NEB_ZOOM_MAX = ([0-9.]+);/);
if (!constMatch) { console.error("zoom constants not found"); process.exit(2); }
const maxZoom = Number(constMatch[2]);

let fails = 0, passes = 0;
function check(name, cond, extra) {
  if (cond) { passes++; console.log("ok   " + name); }
  else { fails++; console.log("FAIL " + name + (extra ? " :: " + extra : "")); }
}

let view = "memory";
const document = { activeElement: { tagName: "BODY", isContentEditable: false } };
const window = {
  matchMedia() { return { matches: false }; },
  addEventListener() {},
};
let nebState = {
  cam: {x: 0, y: 0, z: 56}, vel: {x: 0, y: 0, z: 0},
  yaw: 0, pitch: 0, zoom: 1, zoomTarget: 1,
  keys: new Set(), drag: null, moved: 0, pointers: new Map(), pinch: null
};
let clicks = 0, redraws = 0, hovers = 0;
function nebRedraw() { redraws++; }
function nebHover() { hovers++; }
function nebClick() { clicks++; }
function nebLeave() {}
function nebStartAnim() {}

const handlers = {};
const cv = {
  dataset: {},
  addEventListener(t, fn) { (handlers[t] = handlers[t] || []).push(fn); },
  setPointerCapture() {},
};
const src = [
  "const NEB_ZOOM_MIN = " + constMatch[1] + ", NEB_ZOOM_MAX = " + constMatch[2] + ";",
  "const NEB_MOVE_SPEED = 30, NEB_DAMP = 7, NEB_EDGE = 140;",
  "const NEB_LOOK_SENS = 0.0042, NEB_PITCH_MAX = 1.32;",
  "const NEB_WORLD = 26, NEB_CAM_Z = 56, NEB_ZOOM_DEFAULT = 1.1;",
  "const NEB_TIER_KB = 1, NEB_TIER_USER = 3;",
  extractFn("nebReduced"),
  extractFn("nebClampZoom"),
  extractFn("nebPinchZoom"),
  extractFn("nebDist"),
  extractFn("nebReanchor"),
  extractFn("nebLookVectors"),
  extractFn("nebProject"),
  extractFn("nebVisible"),
  extractFn("nebMoveDir"),
  extractFn("nebStep"),
  extractFn("nebZoomBy"),
  extractFn("nebTypingTarget"),
  extractFn("nebKeyAllowed"),
  extractFn("nebKeyDown"),
  extractFn("nebKeyUp"),
  extractFn("nebBind"),
].join("\n");
eval(src + "\nnebBind(cv);");

function fire(type, ev) { (handlers[type] || []).forEach((fn) => fn(ev)); }
function ev(id, x, y) {
  return { pointerId: id, clientX: x, clientY: y, pointerType: "touch" };
}
function reset() {
  nebState.cam = {x: 0, y: 0, z: 56};
  nebState.vel = {x: 0, y: 0, z: 0};
  nebState.yaw = 0; nebState.pitch = 0; nebState.zoom = 1; nebState.zoomTarget = 1;
  nebState.keys = new Set();
  nebState.drag = null; nebState.moved = 0; nebState.pinch = null;
  nebState.pointers.clear();
  clicks = 0; redraws = 0;
}

// 1. 单指拖动：拖动背景（反向于视角）——横拖右移画面、纵拖下移画面
reset();
fire("pointerdown", ev(1, 100, 100));
fire("pointermove", ev(1, 200, 100));
check("单指横拖背景跟随", nebState.yaw > 0.3, "yaw=" + nebState.yaw);
fire("pointermove", ev(1, 200, 180));
check("单指纵拖背景跟随", nebState.pitch > 0.15, "pitch=" + nebState.pitch);
fire("pointerup", ev(1, 200, 180));

// 2. 双指按距离比缩放，且不转向、不算点击
reset();
fire("pointerdown", ev(2, 100, 100));
fire("pointerdown", ev(3, 200, 100));
fire("pointermove", ev(3, 300, 100));
check("双指捏合放大一倍", Math.abs(nebState.zoom - 2) < 1e-6, "zoom=" + nebState.zoom);
check("捏合不转向", nebState.yaw === 0 && nebState.pitch === 0,
  "yaw=" + nebState.yaw + " pitch=" + nebState.pitch);
fire("pointerup", ev(3, 300, 100));
fire("pointerup", ev(2, 100, 100));
check("捏合不算点击", clicks === 0, "clicks=" + clicks);

// 3. 缩放有上下限
reset();
fire("pointerdown", ev(4, 0, 0));
fire("pointerdown", ev(5, 10, 0));
fire("pointermove", ev(5, 2000, 0));
check("放大触顶", Math.abs(nebState.zoom - maxZoom) < 1e-6, "zoom=" + nebState.zoom);
fire("pointerup", ev(5, 2000, 0));
fire("pointerup", ev(4, 0, 0));

// 4. 轻点仍然可点击，拖动不触发点击
reset();
fire("pointerdown", ev(6, 0, 0));
fire("pointerup", ev(6, 0, 0));
check("轻点可点击", clicks === 1, "clicks=" + clicks);
reset();
fire("pointerdown", ev(7, 0, 0));
fire("pointermove", ev(7, 40, 0));
fire("pointerup", ev(7, 40, 0));
check("拖动不触发点击", clicks === 0, "clicks=" + clicks);

// 5. 双指中途 cancel：回到单指拖拽状态，不留 pinch
reset();
fire("pointerdown", ev(8, 0, 0));
fire("pointerdown", ev(9, 100, 0));
fire("pointercancel", ev(9, 100, 0));
check("cancel 后回到单指", nebState.pointers.size === 1 && nebState.pinch === null);
fire("pointerup", ev(8, 0, 0));

// 6. WASD：W 沿视线推进、D 右移；输入框/非记忆页不抢键盘
reset();
nebKeyDown({ key: "w", target: { tagName: "BODY" }, preventDefault() {} });
for (let i = 0; i < 10; i++) nebStep(0.05);
check("W 沿视线前进", nebState.cam.z < 54, "z=" + nebState.cam.z);
reset();
nebKeyDown({ key: "d", target: { tagName: "BODY" }, preventDefault() {} });
for (let i = 0; i < 10; i++) nebStep(0.05);
check("D 向右平移", nebState.cam.x > 1, "x=" + nebState.cam.x);
reset();
nebKeyDown({ key: "w", target: { tagName: "INPUT" }, preventDefault() {} });
check("输入框内不捕获 WASD", !nebState.keys.has("w"));
check("输入框不通过按键校验", !nebKeyAllowed({ key: "w", target: { tagName: "INPUT" } }));
view = "overview";
check("非记忆页不通过按键校验", !nebKeyAllowed({ key: "w", target: { tagName: "BODY" } }));
view = "memory";
nebState.keys.add("w");
nebKeyUp({ key: "w" });
check("松开按键清除", !nebState.keys.has("w"));

// 7. 滚轮缩放走目标值（平滑），有上下限
reset();
nebZoomBy(1.2);
check("滚轮放大目标值", Math.abs(nebState.zoomTarget - 1.2) < 1e-6, "target=" + nebState.zoomTarget);
nebZoomBy(100);
check("滚轮上限", Math.abs(nebState.zoomTarget - maxZoom) < 1e-6, "target=" + nebState.zoomTarget);
nebZoomBy(0.001);
check("滚轮下限", Math.abs(nebState.zoomTarget - 0.55) < 1e-6, "target=" + nebState.zoomTarget);

// 8. 知识库层不参与渲染/拾取
reset();
const d = {
  points: [[0, 0, 0, 0, 0, 1], [0, 0, 0, 1, 1, 2]],
  clusters: [{tier: 0, size: 1}, {tier: 1, size: 2}],
};
const vis = nebVisible(d);
check("知识库层从可见点过滤", vis.points.length === 1 && vis.points[0][3] === 0);
check("知识库层簇不参与渲染", vis.clusters.length === 1 && vis.clusters[0] === 0);

// 9. 第一人称投影：原点在中心、相机后方返回 null
const q = nebProject([0, 0, 0], 600, 400);
check("原点投影到视野中心", q && Math.abs(q.x - 300) < 1e-6 && Math.abs(q.y - 200) < 1e-6);
check("相机后方的点不投影", nebProject([0, 0, 3], 600, 400) === null);

console.log(passes + " passed, " + fails + " failed");
process.exit(fails ? 1 : 0);
