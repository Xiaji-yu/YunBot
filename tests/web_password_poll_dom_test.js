// 强制改密弹窗与 5s 轮询交互回归（node tests/web_password_poll_dom_test.js < 页面 HTML）
// 由 tests/test_web_legacy_theme_password.py 调用；无 node 的环境 skip。
const fs = require("fs");
const vm = require("vm");

const page = fs.readFileSync(0, "utf8");
const scripts = Array.from(page.matchAll(/<script>([\s\S]*?)<\/script>/g));
const pageJs = scripts[scripts.length - 1][1];

function extractFn(name) {
  let start = pageJs.indexOf("function " + name + "(");
  if (start < 0) return "";
  if (pageJs.slice(Math.max(0, start - 6), start) === "async ") start -= 6;
  const rest = pageJs.slice(start + 1);
  const m = rest.match(/\n(?:async )?function /);
  const end = m ? start + 1 + m.index : pageJs.length;
  return pageJs.slice(start, end);
}

function makeEl(id) {
  return {
    id,
    hidden: false,
    textContent: "",
    value: "",
    disabled: false,
    innerHTML: "",
    focus() {
      elements.active = this;
    },
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    style: { setProperty() {}, removeProperty() {} },
    getAttribute() { return null; },
    setAttribute() {},
    removeAttribute() {},
  };
}

let elements;
function makeEnv(opts = {}) {
  elements = { active: null, playEnter: 0 };
  for (const id of [
    "pwdModal", "pwdCancel", "pwdModalTitle", "pwdModalMode", "pwdModalWelcome",
    "pwdModalSub", "pwdSubmit", "pwdErr", "pwdForm", "pwdCur", "pwdNew", "pwdConfirm",
    "login", "app", "betaLink", "logoutBtn", "pwdBtn", "lerr",
  ]) {
    elements[id] = makeEl(id);
  }
  elements.pwdModal.hidden = opts.modalHidden !== false;
  let token = opts.token || "s1";
  const storage = {};
  const ctx = {
    console,
    document: {
      getElementById(id) {
        if (!elements[id]) elements[id] = makeEl(id);
        return elements[id];
      },
    },
    sessionStorage: {
      getItem(k) { return Object.prototype.hasOwnProperty.call(storage, k) ? storage[k] : null; },
      setItem(k, v) { storage[k] = String(v); },
      removeItem(k) { delete storage[k]; },
    },
    fetch: opts.fetchImpl || (async () => ({ status: 403, json: async () => ({ detail: "not_allowed" }) })),
    tok: () => token,
    __setToken(t) { token = t; },
    gateErr(m) { elements.lerr.textContent = m || ""; },
    playViewEnter() { elements.playEnter++; },
    clearViewEnter() {},
    rowActsOpen: () => false,
    decorateTables() {},
    flushViewEnter() {},
    logState: { dirty: false },
    nebState: { dirty: false, force: false },
    statsState: { at: 0 },
    logUrl: () => "api/logs",
    toast: () => {},
    PWD_ERRORS: { current_password_invalid: "当前密码不正确。" },
  };
  const prelude = `
    const KEY = "agent_web_token";
    let pwdForced = false;
    let pwdBusy = false;
    let view = "overview";
    let logInFlight = false;
    let loadSeq = 0;
    function __setView(v) { view = v; }
    function __setPwdForced(v) { pwdForced = Boolean(v); }
    function __getPwdForced() { return pwdForced; }
  `;
  const skip = opts.skip || [];
  const code = prelude + [
    "pwdErr", "pwdReset", "passwordFormActive", "showPwdModal",
    "load", "doLoad", "savePassword",
  ].filter(n => !skip.includes(n)).map(extractFn).filter(Boolean).join("\n");
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  if (opts.loadStub) ctx.load = opts.loadStub;
  return { ctx, elements };
}

function deferred() {
  let resolve;
  const promise = new Promise(res => { resolve = res; });
  return { promise, resolve };
}

const results = [];
function check(name, cond, detail) {
  results.push({ name, ok: !!cond, detail });
  console.log((cond ? "  ok  " : "FAIL  ") + name + (cond ? "" : "：" + (detail || "")));
}

(async () => {
  // A. 密码弹窗打开期间轮询不取数；关闭后恢复
  let fetchedA = 0;
  const envA = makeEnv({
    modalHidden: false,
    token: "s1",
    fetchImpl: async () => {
      fetchedA++;
      return { status: 403, json: async () => ({ detail: "not_allowed" }) };
    },
  });
  await envA.ctx.load();
  check("A1 改密弹窗打开时 load 不发请求", fetchedA === 0, "fetched=" + fetchedA);
  envA.elements.pwdModal.hidden = true;
  await envA.ctx.load();
  check("A2 弹窗关闭后 load 恢复取数", fetchedA === 1, "fetched=" + fetchedA);

  // B. showPwdModal 重复调用不清空输入/错误提示/焦点/动画
  const envB = makeEnv();
  envB.ctx.showPwdModal(true);
  envB.elements.pwdCur.value = "cur-secret-123";
  envB.elements.pwdNew.value = "new-secret-123";
  envB.elements.pwdConfirm.value = "new-secret-123";
  envB.ctx.pwdErr("新密码至少需要 12 个字符。");
  envB.elements.pwdConfirm.focus();
  const playsBefore = envB.elements.playEnter;
  envB.ctx.showPwdModal(true);
  check("B1 重复强制改密保留三个输入框",
    envB.elements.pwdCur.value === "cur-secret-123" &&
    envB.elements.pwdNew.value === "new-secret-123" &&
    envB.elements.pwdConfirm.value === "new-secret-123",
    "values=" + [envB.elements.pwdCur.value, envB.elements.pwdNew.value, envB.elements.pwdConfirm.value].join("|"));
  check("B2 重复强制改密保留错误提示", envB.elements.pwdErr.textContent === "新密码至少需要 12 个字符。",
    "err=" + envB.elements.pwdErr.textContent);
  check("B3 重复强制改密保持输入焦点", envB.elements.active === envB.elements.pwdConfirm);
  check("B4 重复强制改密不重播入场动画", envB.elements.playEnter === playsBefore,
    "playEnter=" + envB.elements.playEnter);

  const envB2 = makeEnv();
  envB2.ctx.showPwdModal(false);
  envB2.elements.pwdCur.value = "cur-secret-123";
  envB2.elements.pwdConfirm.focus();
  envB2.ctx.showPwdModal(false);
  check("B5 普通改密弹窗重复打开同样保留输入",
    envB2.elements.pwdCur.value === "cur-secret-123" && envB2.elements.active === envB2.elements.pwdConfirm);

  const envB3 = makeEnv();
  envB3.ctx.showPwdModal(false);
  envB3.elements.pwdCur.value = "cur-secret-123";
  envB3.elements.pwdErr.textContent = "提示";
  envB3.elements.pwdConfirm.focus();
  envB3.ctx.showPwdModal(true);
  check("B6 已打开普通弹窗升级为强制态不清空输入",
    envB3.elements.pwdModal.hidden === false &&
    envB3.elements.pwdCancel.hidden === true &&
    envB3.elements.pwdCur.value === "cur-secret-123" &&
    envB3.elements.pwdErr.textContent === "提示" &&
    envB3.elements.active === envB3.elements.pwdConfirm);

  // C. 弹窗已打开后才返回的延迟 403 不得重置表单/切换页面状态
  const dC = deferred();
  const envC = makeEnv({ modalHidden: true, token: "s1", fetchImpl: () => dC.promise });
  envC.ctx.showPwdModal(true);
  envC.elements.pwdCur.value = "cur-secret-123";
  envC.elements.pwdNew.value = "new-secret-123";
  envC.elements.pwdConfirm.value = "new-secret-123";
  envC.ctx.pwdErr("新密码至少需要 12 个字符。");
  envC.elements.pwdConfirm.focus();
  envC.elements.login.hidden = false;
  envC.elements.app.hidden = false;
  const playsC = envC.elements.playEnter;
  const pendingC = envC.ctx.doLoad();
  dC.resolve({ status: 403, json: async () => ({ detail: "password_change_required" }) });
  await pendingC;
  check("C1 延迟 403 不清空正在编辑的表单",
    envC.elements.pwdCur.value === "cur-secret-123" &&
    envC.elements.pwdNew.value === "new-secret-123" &&
    envC.elements.pwdConfirm.value === "new-secret-123");
  check("C2 延迟 403 保留错误提示",
    envC.elements.pwdErr.textContent === "新密码至少需要 12 个字符。");
  check("C3 延迟 403 保持焦点且不重播动画",
    envC.elements.active === envC.elements.pwdConfirm &&
    envC.elements.playEnter === playsC);
  check("C4 延迟 403 不反复改写登录/控制台显隐",
    envC.elements.login.hidden === false && envC.elements.app.hidden === false);

  // D. 旧会话的延迟响应不得覆盖新会话状态
  const dD = deferred();
  const envD = makeEnv({ modalHidden: true, token: "old-session", fetchImpl: () => dD.promise });
  envD.elements.login.hidden = false;
  envD.elements.app.hidden = true;
  const pendingD = envD.ctx.doLoad();
  envD.ctx.__setToken("new-session");
  dD.resolve({ status: 403, json: async () => ({ detail: "password_change_required" }) });
  await pendingD;
  check("D1 旧会话 403 不弹强制改密框",
    envD.elements.pwdModal.hidden === true && envD.elements.playEnter === 0);
  check("D2 旧会话 403 不改写当前登录/控制台显隐",
    envD.elements.login.hidden === false && envD.elements.app.hidden === true);

  // E. 切换视图前发出的延迟响应不得作用到新视图
  const dE = deferred();
  const envE = makeEnv({ modalHidden: true, token: "s1", fetchImpl: () => dE.promise });
  envE.ctx.__setView("settings");
  envE.elements.login.hidden = false;
  const pendingE = envE.ctx.doLoad();
  envE.ctx.__setView("overview");
  dE.resolve({ status: 403, json: async () => ({ detail: "password_change_required" }) });
  await pendingE;
  check("E1 已切换视图的延迟响应被忽略",
    envE.elements.pwdModal.hidden === true && envE.elements.playEnter === 0 &&
    envE.elements.login.hidden === false);

  // F. 改密失败保留输入；成功后清空输入、更新会话并恢复 load
  let mode = "fail";
  let loadCalls = 0;
  const envF = makeEnv({
    modalHidden: true, token: "old-session", skip: ["load"],
    fetchImpl: async (url) => {
      if (url !== "api/account/password") throw new Error("unexpected url " + url);
      if (mode === "fail") {
        return { ok: false, status: 400, json: async () => ({ detail: "current_password_invalid" }) };
      }
      return { ok: true, status: 200, json: async () => ({ session: "new-session" }) };
    },
  });
  envF.ctx.load = async () => { loadCalls++; };
  envF.ctx.showPwdModal(true);
  envF.elements.pwdCur.value = "wrong-password";
  envF.elements.pwdNew.value = "new-secret-123";
  envF.elements.pwdConfirm.value = "new-secret-123";
  envF.elements.pwdSubmit.textContent = "保存新密码并进入控制台";
  await envF.ctx.savePassword();
  check("F1 校验失败保留输入与弹窗",
    envF.elements.pwdModal.hidden === false &&
    envF.elements.pwdCur.value === "wrong-password" &&
    envF.elements.pwdNew.value === "new-secret-123" &&
    envF.elements.pwdErr.textContent === "当前密码不正确。" &&
    loadCalls === 0 && envF.ctx.__getPwdForced() === true);

  mode = "success";
  await envF.ctx.savePassword();
  check("F2 改密成功清空输入并关闭弹窗",
    envF.elements.pwdModal.hidden === true &&
    envF.elements.pwdCur.value === "" &&
    envF.elements.pwdNew.value === "" &&
    envF.elements.pwdConfirm.value === "" &&
    envF.ctx.__getPwdForced() === false);
  check("F3 改密成功更新会话并恢复 load",
    envF.ctx.sessionStorage.getItem("agent_web_token") === "new-session" &&
    loadCalls === 1 && envF.elements.pwdSubmit.disabled === false);

  const failed = results.filter(r => !r.ok);
  console.log(results.length - failed.length + " passed, " + failed.length + " failed");
  if (failed.length) process.exit(1);
})().catch((e) => {
  console.error(e && e.stack ? e.stack : e);
  process.exit(1);
});
