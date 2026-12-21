// L4：星云详情快速点击/关闭竞态。node tests/nebula_detail_dom_test.js <页面 JS>
const fs = require("fs");
const page = fs.readFileSync(process.argv[2], "utf8");
function extractFn(name) {
  let i = page.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing function " + name);
  if (i >= 6 && page.slice(i - 6, i) === "async ") i -= 6;
  const b = page.indexOf("{", i);
  let depth = 0;
  for (let j = b; j < page.length; j++) {
    const c = page[j];
    if (c === "{") depth++;
    else if (c === "}") { depth--; if (depth === 0) return page.slice(i, j + 1); }
  }
  throw new Error("unbalanced " + name);
}
let fails = 0, passes = 0;
function check(name, cond, extra) {
  if (cond) { passes++; console.log("ok   " + name); }
  else { fails++; console.log("FAIL " + name + (extra ? " :: " + extra : "")); }
}
const nodes = {};
const document = { getElementById(id) { return nodes[id] || (nodes[id] = {innerHTML: "", classList: {add() {}, remove() {}, toggle() {}}, style: {}, setAttribute() {}}); } };
let nebState = {detailOpen: false, sel: null, detailSeq: 0, detailController: null};
const NEB_TIER_USER = 3;
const esc = (s) => String(s == null ? "" : s);
const num = (n) => String(n);
const tok = () => "test";
function nebToggleDetail() {}
function nebRedraw() {}
const nebSheet = {classList: {contains() { return false; }, toggle() {}}};
function nebPositionDetail() {}
function nebRepositionDetail() {}
const pending = [];
const aborted = [];
const fetch = (url, opts) => new Promise((resolve, reject) => {
  if (opts && opts.signal) {
    opts.signal.addEventListener("abort", () => {
      aborted.push(url);
      const err = new Error("aborted"); err.name = "AbortError"; reject(err);
    });
  }
  pending.push({url, resolve, opts});
});
function response(text) {
  return {status: 200, ok: true, json: async () => ({summary: text})};
}
const hit = (id) => ({p: [0, 0, 0, 2, 0, id], cluster: {tier: 2, label: "L"}});
const src = [
  "const NEB_TIER_USER = 3;",
  extractFn("nebDetailHtml"), extractFn("nebSetDetailHtml"),
  extractFn("nebDetail"), extractFn("nebCloseDetail"), extractFn("nebToggleDetail"),
].join("\n");
const api = new Function(
  "document", "nebState", "NEB_TIER_USER", "esc", "num", "tok",
  "nebToggleDetail", "nebRedraw", "nebPositionDetail", "nebRepositionDetail", "fetch",
  "return async () => {\n" + src + "\nreturn {nebDetail, nebCloseDetail};\n}"
)(document, nebState, NEB_TIER_USER, esc, num, tok,
  nebToggleDetail, nebRedraw, nebPositionDetail, nebRepositionDetail, fetch);

(async () => {
  const keepAlive = setInterval(() => {}, 1000);
  try {
  const {nebDetail, nebCloseDetail} = await api();
  const first = nebDetail(hit(1));
  await new Promise((r) => setImmediate(r));
  const second = nebDetail(hit(2));
  await new Promise((r) => setImmediate(r));
  check("old request aborted", aborted.some((u) => u.includes("id=1")), JSON.stringify(aborted));
  pending[1].resolve(response("NEW"));
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  check("latest response wins", nodes.nebHudDetail.innerHTML.includes("NEW"), nodes.nebHudDetail.innerHTML);
  pending[0].resolve(response("STALE-FIRST"));
  await new Promise((r) => setImmediate(r));
  check("stale response ignored", !nodes.nebHudDetail.innerHTML.includes("STALE-FIRST"), nodes.nebHudDetail.innerHTML);
  const third = nebDetail(hit(3));
  await new Promise((r) => setImmediate(r));
  nebCloseDetail();
  pending[2].resolve(response("AFTER-CLOSE"));
  await new Promise((r) => setImmediate(r));
  check("closed request does not write DOM", !nodes.nebHudDetail.innerHTML.includes("AFTER-CLOSE"), nodes.nebHudDetail.innerHTML);
  await Promise.allSettled([first, second, third]);
  console.log(passes + " passed, " + fails + " failed");
  process.exitCode = fails ? 1 : 0;
  } finally {
    clearInterval(keepAlive);
  }
})().catch((err) => { console.error(err); process.exit(2); });
