"""管理页面 JavaScript：主动联系与定时任务视图。"""

_AUTOMATION = r"""// ---------- 主动联系（nudge） ----------
const NUDGE_FIELDS = [
  ["enabled", "总开关", "bool"],
  ["targets", "目标（private:QQ，每行一个）", "lines"],
  ["quiet_start", "静默开始", "text"],
  ["quiet_end", "静默结束", "text"],
  ["late_night_after", "晚睡判定时刻", "text"],
  ["late_night_extra_seconds", "晚睡保护（秒）", "int"],
  ["min_idle_seconds", "活跃保护（秒）", "int"],
  ["first_min_seconds", "首条最小间隔（秒）", "int"],
  ["first_max_seconds", "首条最大间隔（秒）", "int"],
  ["second_delay_seconds", "第二条间隔（秒）", "int"],
  ["goodbye_after_days", "第几天告别", "int"],
  ["max_unanswered", "未回复上限", "int"],
  ["busy_pause_seconds", "「在忙」暂停（秒）", "int"],
  ["daily_cap_normal", "每日普通条数", "int"],
  ["max_daily_total", "每日总上限", "int"],
  ["max_chars", "正文字数上限", "int"],
  ["nickname", "称呼（留空=从长期事实取）", "text"],
  ["tick_seconds", "检查间隔（秒）", "int"],
  ["hot_topics", "热点监测", "bool"],
  ["hot_poll_hours", "热点轮询间隔（小时）", "int"],
  ["hot_tech_queries", "科技关键词（每行一个）", "lines"],
  ["hot_general_queries", "综合关键词（每行一个）", "lines"],
  ["hot_domain_terms", "领域词（每行一个）", "lines"],
  ["hot_major_terms", "重大词（每行一个）", "lines"],
  ["hot_banned_terms", "禁区词（每行一个）", "lines"],
  ["hot_source_blacklist", "来源黑名单（每行一个）", "lines"],
  ["hot_break_score", "爆点分数线", "int"],
  ["hot_candidate_score", "候选分数线", "int"],
  ["hot_override_score", "破例分数线", "int"],
  ["breaking_override_cap", "破例后总上限", "int"],
  ["hot_candidate_ttl_hours", "候选留存（小时）", "int"],
  ["hot_dedupe_days", "话题去重（天）", "int"],
  ["hot_break_dedupe_hours", "爆点去重（小时）", "int"],
  ["hot_max_results", "单次检索条数", "int"],
  ["hot_max_polls_per_day", "每日轮询上限", "int"],
  ["hot_tech_weight", "科技周权重", "text"],
  ["hot_general_weight", "综合周权重", "text"],
  ["memory_events", "记忆事件", "bool"],
  ["event_lookahead_days", "事件前瞻（天）", "int"],
  ["event_max_pending", "事件池上限", "int"],
  ["event_followup_hours", "事件追问间隔（小时）", "int"],
  ["event_words", "事件词（每行一个）", "lines"]
];

function nudgeField(key, label, kind, value) {
  const v = value === undefined || value === null ? "" : value;
  let input;
  if (kind === "bool") {
    input = '<select id="ng_' + key + '" class="sel"><option value="1"' + (v ? " selected" : "") +
      '>开</option><option value="0"' + (v ? "" : " selected") + '>关</option></select>';
  } else if (kind === "lines") {
    input = '<textarea id="ng_' + key + '" class="ta" rows="3">' + esc((Array.isArray(v) ? v : []).join("\n")) + "</textarea>";
  } else {
    input = '<input id="ng_' + key + '" class="fld" type="text" value="' + esc(v) + '">';
  }
  return '<div class="mfield"><span class="mfield__label">' + esc(label) + '</span>' + input + "</div>";
}

function nudgeCollect() {
  const cfg = {};
  for (const [key, , kind] of NUDGE_FIELDS) {
    const el = document.getElementById("ng_" + key);
    if (!el) continue;
    if (kind === "bool") cfg[key] = el.value === "1";
    else if (kind === "lines") cfg[key] = el.value.split("\n").map(x => x.trim()).filter(Boolean);
    else if (kind === "int") cfg[key] = Number(el.value) || 0;
    else cfg[key] = el.value.trim();
  }
  return cfg;
}

function nudgeFmtTs(ts) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

// ---------- 定时 ----------
let lastCron = null;
let cronCurrentId = "";
let cronOriginal = null, cronRequest = 0;
let cronCurrentDelete = false;

const CRON_FREQS = [
  ["once", "一次"], ["daily", "每天"], ["weekly", "每周指定星期"],
  ["weekdays", "工作日（周一至周五）"], ["weekends", "周末（周六日）"],
  ["odd", "单日（日期奇数）"], ["even", "双日（日期偶数）"],
  ["monthly", "每月指定日期"],
];
const CRON_WEEK = ["一", "二", "三", "四", "五", "六", "日"];

function renderCron(d) {
  lastCron = d;
  const jobs = d.jobs || [], rems = d.reminders || [];
  let h = '<div class="cnav">' +
    '<button class="btn btn--solid" onclick="openCronForm(null)"><span>+ 新建任务</span></button>' +
    '<span class="mono" style="color:var(--muted);font-size:11px">保存走两段确认 · 改前自动备份 · 审计留痕</span></div>';
  if ((d.errors || []).length) {
    h += panel("配置告警", null, d.errors.map(e =>
      '<div class="row row__v--muted">' + esc(e) + "</div>").join(""));
  }
  h += panel("自主任务", jobs.length + " 条", jobs.length
    ? jobs.map(cronJobRow).join("")
    : '<div class="row row__v--muted">暂无自主任务；新建后到点跑一轮对话并投递结果</div>');
  h += panel("提醒", rems.length + " 条", rems.length
    ? rems.map(cronRemRow).join("")
    : '<div class="row row__v--muted">暂无提醒</div>');
  document.getElementById("cronOut").innerHTML = h;
}

function cronJobRow(j) {
  const next = j.next_run_at_ms ? new Date(j.next_run_at_ms).toLocaleString() : "—";
  const targets = (j.targets && j.targets.length ? j.targets : [j.to]).join("、");
  const last = j.last_status ? " · 上次 " + esc(j.last_status) : "";
  return '<div class="row"><span class="row__k">' + esc(j.name) +
    ' <span class="mono" style="color:var(--muted)">' + esc(j.id) + "</span></span>" +
    '<span class="row__v">' + (j.enabled ? chip("启用", "chip--ink") : chip("停用", "chip--hatch")) +
    ' · <span class="mono">' + esc(j.cron) + "</span> · " + esc(targets) +
    " · 下次 " + esc(next) + last + "</span></div>" +
    '<div class="cnav" style="margin:-6px 0 12px">' +
    '<button class="btn" data-id="' + esc(j.id) + '" onclick="cronToggle(this.dataset.id,' +
      (j.enabled ? "false" : "true") + ')"><span>' + (j.enabled ? "停用" : "启用") + "</span></button>" +
    '<button class="btn" data-id="' + esc(j.id) + '" onclick="cronRun(this.dataset.id)"' +
      ((j.last_status === "partial" || j.last_status === "uncertain" || j.last_status === "running") ? " disabled" : "") +
      '><span>试跑</span></button>' +
    '<button class="btn" data-kind="agent_turn" data-id="' + esc(j.id) + '" onclick="openCronForm(this.dataset.id,this.dataset.kind)"><span>编辑</span></button>' +
    '<button class="btn" data-id="' + esc(j.id) + '" onclick="cronDelete(\'agent_turn\',this.dataset.id)"><span>删除</span></button>' +
    "</div>";
}

function cronRemRow(r) {
  let next = "—";
  if (r.next_run) {
    try {
      next = new Date(r.next_run * 1000).toLocaleString("zh-CN", r.tz ? { timeZone: r.tz } : undefined);
    } catch (_) {
      next = new Date(r.next_run * 1000).toLocaleString();
    }
  }
  return '<div class="row"><span class="row__k">' + esc(r.message || "提醒") + "</span>" +
    '<span class="row__v"><span class="mono">' + esc(r.kind === "cron" ? r.cron : "一次性") +
    "</span> · " + esc(r.target) + " · 下次 " + esc(next) + "</span></div>" +
    '<div class="cnav" style="margin:-6px 0 12px">' +
    '<button class="btn" data-kind="reminder" data-id="' + esc(r.id) + '" onclick="openCronForm(this.dataset.id,this.dataset.kind)"><span>编辑</span></button>' +
    '<button class="btn" data-id="' + esc(r.id) + '" onclick="cronDelete(\'reminder\',this.dataset.id)"><span>取消</span></button>' +
    "</div>";
}

function cronFreqChanged() {
  const v = document.getElementById("crFreq").value;
  const show = (id, on) => {
    const el = document.getElementById(id);
    if (el) el.style.display = on ? "" : "none";
  };
  show("crOnce", v === "once");
  show("crWeekly", v === "weekly");
  show("crMonthly", v === "monthly");
  show("crCustom", v === "custom");
  const time = document.getElementById("crTime");
  if (time) time.parentElement.style.display = v === "custom" ? "none" : "";
  cronTrustedChanged();
}

function cronTrustedChanged(user) {
  const t = document.getElementById("crTrusted");
  const w = document.getElementById("crOwnerWrap");
  if (w) w.style.display = t && t.checked ? "" : "none";
  // M3（REVIEW-e079b8d..3a3ce4a）：trusted 任务必须「先停用落盘，保存后手动
  // 启用」。cronCollect 恒回传 enabled 布尔（永不为 null），后端
  // `enabled is None → not trusted` 的默认分支在前端流程下永不触发——
  // 必须由前端真的把开关取消并禁用。仅用户勾选时联动（user=true）；
  // 表单初始化调用不带参：编辑既有 trusted+enabled 任务时如实显示其状态。
  const e = document.getElementById("crEnabled");
  if (user && e && t) {
    // 勾选 trusted 必须取消启用；取消 trusted 只恢复可编辑，不能把原先
    // 停用的任务悄悄激活。
    if (t.checked) e.checked = false;
    e.disabled = t.checked;
  }
}

function cronKindChanged() {
  const kind = document.getElementById("crKind");
  const reminder = kind && kind.value === "reminder";
  const t = document.getElementById("crTrusted");
  const e = document.getElementById("crEnabled");
  if (t) {
    t.disabled = !!reminder;
    if (reminder) t.checked = false;
  }
  if (e) {
    e.disabled = !!reminder;
    if (reminder) e.checked = true;
  }
  cronTrustedChanged();
}

function cronFormBody(f) {
  const sel = (v, cur) => (String(v) === String(cur) ? " selected" : "");
  const kindOpts = '<option value="agent_turn"' + sel("agent_turn", f.kind) +
    ">自主任务（到点跑一轮对话，可调工具）</option>" +
    '<option value="reminder"' + sel("reminder", f.kind) +
    ">提醒（固定文本，不走 LLM）</option>";
  const freqOpts = CRON_FREQS.map(x =>
    '<option value="' + x[0] + '"' + sel(x[0], f.freq) + ">" + x[1] + "</option>").join("");
  const week = CRON_WEEK.map((n, d) =>
    '<label style="margin-right:8px"><input type="checkbox" name="crWeek" value="' + d + '"' +
    ((f.weekdays || []).includes(d) ? " checked" : "") + "> " + n + "</label>").join("");
  const targets = (f.targets && f.targets.length ? f.targets : [f.target || ""]).filter(Boolean).join("\n");
  return field("任务类型", '<select id="crKind" class="mfield__sel" onchange="cronKindChanged()">' + kindOpts + "</select>") +
    field("任务名称", '<input id="crName" class="mfield__input" maxlength="40" value="' +
      esc(f.name || "") + '">') +
    field("频率", '<select id="crFreq" class="mfield__sel" onchange="cronFreqChanged()">' +
      freqOpts + "</select>") +
    '<div id="crOnce" style="display:none">' +
      field("日期", '<input id="crDate" class="mfield__input" type="date" value="' +
        esc(f.date || "") + '">') + "</div>" +
    '<div id="crTimeWrap">' +
      field("时间", '<input id="crTime" class="mfield__input" type="time" value="' +
        esc(f.time || "09:00") + '">') + "</div>" +
    '<div id="crWeekly" style="display:none">' +
      field("星期", "<div>" + week + "</div>") + "</div>" +
    '<div id="crMonthly" style="display:none">' +
      field("每月几号", '<input id="crDay" class="mfield__input" type="number" min="1" max="31" value="' +
        esc(f.day || 1) + '">') + "</div>" +
    '<div id="crCustom" style="display:none">' +
      field("cron 表达式", '<input id="crCron" class="mfield__input mono" value="' +
        esc(f.cron || "") + '" placeholder="30 14 * * *">',
        "分 时 日 月 周；星期按 0=周一 … 6=周日（APScheduler 口径）") + "</div>" +
    field("任务内容", '<textarea id="crMessage" class="mfield__input" rows="4" maxlength="2000">' +
      esc(f.message || "") + "</textarea>",
      "自主任务写自然语言指令；提醒写固定文本（≤200 字）") +
    field("推送路由", '<textarea id="crTargets" class="mfield__input mono" rows="3">' +
      esc(targets) + "</textarea>",
      "每行一个目标：private:<QQ号> 或 group:<群号>；自主任务最多 8 个，提醒只能 1 个") +
    field("执行权限", '<label><input type="checkbox" id="crTrusted" onchange="cronTrustedChanged(true)"' +
      (f.trusted ? " checked" : "") + '> trusted（超管权限执行）</label>',
      "trusted 可调 run_shell/db_query 等；新建时默认停用，需保存后手动启用") +
    '<div id="crOwnerWrap" style="display:none">' +
      field("执行身份 QQ", '<input id="crOwner" class="mfield__input mono" value="' +
        esc(f.owner || "") + '" placeholder="SUPERUSERS 里的 QQ">',
        "必须是 SUPERUSERS 成员；作为 cron 轮次的权限身份") + "</div>" +
    field("保存状态", '<label><input type="checkbox" id="crEnabled"' +
      (f.enabled ? " checked" : "") + "> 保存后立即启用</label>");
}

async function openCronForm(id, kind) {
  const request = ++cronRequest;
  const d = lastCron || {};
  const owner = d.default_owner || "";
  let f = {
    id: "", kind: "agent_turn", name: "", freq: "daily", time: "09:00",
    date: "", weekdays: [0, 1, 2, 3, 4], day: 1, cron: "", message: "",
    target: "private:" + owner, targets: ["private:" + owner], trusted: false, owner: owner,
    enabled: true, delete_after_run: false,
  };
  if (id) {
    const session = tok();
    try {
      const res = await fetch('api/cron/detail/' + kind + '/' + encodeURIComponent(id), {
        headers: {Authorization: 'Bearer ' + session}, cache: 'no-store',
      });
      const hit = await res.json();
      if (request !== cronRequest || view !== 'cron' || tok() !== session) return;
      if (!res.ok || hit.kind !== kind || String(hit.id) !== String(id) || !hit.revision || !hit.tz) {
        throw new Error('invalid detail');
      }
      f = {
        ...f, ...hit, id: String(hit.id), name: hit.name || '提醒', freq: 'custom',
        targets: hit.targets?.length ? hit.targets : [hit.target || hit.to],
      };
      if (kind === 'reminder' && hit.schedule_kind === 'once') {
        f.freq = 'once';
        f.delete_after_run = true;
        const parts = new Intl.DateTimeFormat('en-GB', {
          timeZone: hit.tz, year:'numeric', month:'2-digit', day:'2-digit',
          hour:'2-digit', minute:'2-digit', hourCycle:'h23',
        }).formatToParts(new Date(hit.once_at_ms));
        const p = Object.fromEntries(parts.map(x => [x.type,x.value]));
        f.date = p.year + '-' + p.month + '-' + p.day;
        f.time = p.hour + ':' + p.minute;
      }
    } catch (_) {
      if (request === cronRequest && view === 'cron' && tok() === session) toast('读取任务详情失败，请刷新重试', 'err');
      return;
    }
  }
  cronOriginal = id ? f : null;
  cronCurrentId = f.id;
  cronCurrentDelete = !!f.delete_after_run;
  openModal(id ? "编辑定时任务" : "新建定时任务", cronFormBody(f), cronSubmit);
  cronKindChanged();
  cronFreqChanged();
  // 回填 trusted + 启用：cronFreqChanged 会按 trusted 收起 owner，这里恢复
  // 编辑态的启用勾选，避免「本来是启用任务，打开编辑框就被偷偷改成停用」。
  if (f.trusted) {
    const t = document.getElementById("crTrusted");
    if (t) t.checked = true;
    cronTrustedChanged();
    const e = document.getElementById("crEnabled");
    if (e) e.checked = !!f.enabled;
  }
}

function cronCollect() {
  const val = id => {
    const el = document.getElementById(id);
    return el ? el.value : "";
  };
  const checked = id => {
    const el = document.getElementById(id);
    return !!(el && el.checked);
  };
  const name = val("crName").trim();
  if (!name) throw new Error("任务名称不能为空");
  const msg = val("crMessage").trim();
  if (!msg) throw new Error("任务内容不能为空");
  const targets = val("crTargets").split(/\n/).map(x => x.trim()).filter(Boolean);
  if (!targets.length) throw new Error("至少需要一个推送目标");
  if (targets.length > 8) throw new Error("自主任务最多 8 个推送目标");
  for (const target of targets) {
    if (!/^(private|group):[0-9]{5,12}$/.test(target)) {
      throw new Error("推送目标格式应为 private:<QQ号> 或 group:<群号>");
    }
  }
  if (val("crKind") === "reminder" && targets.length > 1) {
    throw new Error("提醒只支持一个推送目标");
  }
  const freq = val("crFreq");
  const kind = val("crKind");
  const cronUnchanged = !!cronOriginal && val("crCron").trim() === String(cronOriginal.cron || "").trim();
  const keepInstant = !!cronOriginal?.once_at_ms && (
    (freq === 'custom' && cronUnchanged) ||
    (freq === 'once' && val('crDate') === cronOriginal.date && val('crTime') === cronOriginal.time)
  );
  return {
    id: cronCurrentId || "",
    ...(cronOriginal ? {revision: cronOriginal.revision, tz: cronOriginal.tz} : {}),
    ...(keepInstant ? {once_at_ms: cronOriginal.once_at_ms} : {}),
    kind: kind,
    name: name,
    freq: freq,
    time: val("crTime"),
    date: val("crDate"),
    weekdays: Array.from(document.querySelectorAll("input[name=crWeek]:checked")).map(x => Number(x.value)),
    day: Number(val("crDay") || 0),
    cron: val("crCron"),
    message: msg,
    target: targets[0],
    targets: targets,
    trusted: checked("crTrusted"),
    owner: val("crOwner").trim(),
    enabled: checked("crEnabled"),
    delete_after_run: kind === "reminder" && freq === "once" ? true : freq === "custom" ? cronCurrentDelete : false,
  };
}

async function cronSubmit() {
  let payload;
  try {
    payload = cronCollect();
  } catch (e) {
    toast(String(e.message || e), "err");
    return;
  }
  const pv = await doPost("api/cron/preview", payload);
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const p = pv.data.preview || {};
  const body = '<div class="mfield"><span class="mfield__label">' + esc(p.name) + "</span>" +
    '<div class="mfield__hint">' + (p.kind === "reminder" ? "提醒" : "自主任务") +
      " · " + esc(p.summary) + "</div>" +
    '<div class="mfield__hint mono">cron: ' + esc(p.cron) + " · 下次 " + esc(p.next_run_text) + "</div>" +
    '<div class="mfield__hint">投递 → ' + esc(p.target) +
      (p.trusted ? " · trusted（超管权限）" : "") +
      (p.enabled ? "" : " · 保存为停用") + "</div>" +
    (p.delete_after_run ? '<div class="mfield__hint">一次性任务：跑完自动停用</div>' : "") +
    "</div>";
  const ok = await confirmDialog("确认保存定时任务", body, "确认保存");
  if (!ok) return;
  const res = await doPost("api/cron/save", {
    payload: payload,
    confirm_token: pv.data.confirm_token,
    confirm_nonce: pv.data.confirm_nonce,
  });
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return;
  }
  closeModal();
  toast("已保存：" + res.data.id);
  load();
}

async function cronToggle(id, enabled) {
  const ok = await confirmDialog(enabled ? "确认启用" : "确认停用",
    '<div class="mfield"><span class="mfield__label">' + esc(id) + "</span>" +
    '<div class="mfield__hint">' + (enabled ? "启用后到点自动执行。" : "停用后不再自动执行，可随时重新启用。") + "</div></div>",
    "确认");
  if (!ok) return;
  // M4：与 save 同机制——先 preview 拿 challenge，再带 challenge 写入
  const meta = cronJobMeta(id);
  const pv = await doPost("api/cron/preview",
    {
      action: "toggle", kind: "agent_turn", id: id, enabled: enabled,
      ...(meta && meta.revision ? { revision: meta.revision } : {}),
    });
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const r = await doPost("api/cron/toggle", {
    kind: "agent_turn", id: id, enabled: enabled,
    revision: pv.data.revision,
    confirm_token: pv.data.confirm_token, confirm_nonce: pv.data.confirm_nonce,
  });
  if (r.status !== 200) {
    toast("失败：" + (r.data.detail || JSON.stringify(r.data)), "err");
    return;
  }
  toast((enabled ? "已启用：" : "已停用：") + id);
  load();
}

function cronJobMeta(id) {
  return ((lastCron && lastCron.jobs) || []).find(j => String(j.id) === String(id)) || null;
}
function cronReminderMeta(id) {
  return ((lastCron && lastCron.reminders) || []).find(r => String(r.id) === String(id)) || null;
}

async function cronRun(id) {
  const meta = cronJobMeta(id);
  if (meta && (meta.last_status === "partial" || meta.last_status === "uncertain" || meta.last_status === "running")) {
    const why = meta.last_status === "partial"
      ? "上次仅部分目标投递成功，不能整轮重跑（会重复给已成功目标发内容）；请检查 lastRun 后重新配置或新建任务"
      : meta.last_status === "uncertain"
        ? "上次投递结果不确定，不能整轮重跑（可能重复投递）；请检查 lastRun 后重新配置或新建任务"
        : "任务正在运行，不能重复试跑；请等待当前轮次结束";
    toast(why, "err");
    return;
  }
  const ok = await confirmDialog("确认试跑",
    '<div class="mfield"><span class="mfield__label">' + esc(id) + "</span>" +
    '<div class="mfield__hint">试跑会真实执行引擎/工具并投递结果，once 任务成功后会被停用。</div></div>',
    "确认试跑");
  if (!ok) return;
  const pv = await doPost("api/cron/preview", {
    action: "run", kind: "agent_turn", id: id,
    ...(meta && meta.revision ? { revision: meta.revision } : {}),
  });
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const r = await doPost("api/cron/run", {
    id: id,
    revision: pv.data.revision,
    confirm_token: pv.data.confirm_token, confirm_nonce: pv.data.confirm_nonce,
  });
  if (r.status !== 200) {
    toast("失败：" + (r.data.detail || JSON.stringify(r.data)), "err");
    return;
  }
  toast(r.data.message || ("试跑已发起：" + id));
}

async function cronDelete(kind, id) {
  const ok = await confirmDialog("确认删除",
    '<div class="mfield"><span class="mfield__label">' + esc(id) + "</span>" +
    '<div class="mfield__hint">删除后不可恢复，正在运行的任务不受影响。</div></div>',
    "确认删除");
  if (!ok) return;
  // M4：删除同走两段确认（challenge 绑定 kind+id）
  const meta = kind === "reminder" ? cronReminderMeta(id) : cronJobMeta(id);
  const pv = await doPost("api/cron/preview", {
    action: "delete", kind: kind, id: id,
    ...(meta && meta.revision ? { revision: meta.revision } : {}),
  });
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const r = await doPost("api/cron/delete", {
    kind: kind, id: id,
    revision: pv.data.revision,
    confirm_token: pv.data.confirm_token, confirm_nonce: pv.data.confirm_nonce,
  });
  if (r.status !== 200) {
    toast("失败：" + (r.data.detail || JSON.stringify(r.data)), "err");
    return;
  }
  toast("已删除：" + id);
  load();
}

function renderNudge(d) {
  const el = document.getElementById("nudgeView");
  if (!el) return;
  const cfg = d.config || {};
  const hot = d.hotspot || {};
  const targets = d.targets || [];
  const events = d.events || [];
  // 注意：这里不能先 el.innerHTML=… 再在后面覆盖——旧实现那段提示其实从来没显示过
  const offlineNote = d.available
    ? ""
    : '<div class="hint">服务未注册（启动时 targets 为空）：填好目标 QQ 保存后' +
      "还需要重启一次 bot 才会注册；之后改参数即时生效。未启用时不会给你发任何消息。</div>";
  const statusRows = targets.length ? targets.map(t =>
    row("目标 " + esc(t.target) + (t.enabled ? "" : "（已停用）"),
      "下次 " + nudgeFmtTs(t.next_run) + " ｜ 未回复 " + (t.unanswered || 0) +
      " ｜ 上次 " + esc(t.last_kind || "-") + " " + nudgeFmtTs(t.last_sent_at) +
      (t.last_skip_reason ? " ｜ 跳过原因 " + esc(t.last_skip_reason) : "") +
      (t.pause_until ? " ｜ 暂停至 " + nudgeFmtTs(t.pause_until) : "") +
      (t.paused_until_user ? " ｜ 等你先开口" : "") +
      (t.disabled_reason ? " ｜ 停用原因 " + esc(t.disabled_reason) : ""))
  ).join("") : row("目标", "还没有配置");

  const hotRows = hot.enabled
    ? row("热点", "本周 " + esc(hot.week || "-") + " ｜ 候选池 " + (hot.pending || 0) +
        "（爆点 " + (hot.breaking || 0) + "）｜ 今日轮询 " + (hot.polls_today || 0) +
        " ｜ 上次 " + nudgeFmtTs(hot.last_poll))
    : row("热点", "未开启（hot_topics=false）");

  const eventRows = events.length
    ? events.map(e => row(esc(e.kind || "-"), nudgeFmtTs(e.next_trigger || e.at) +
        (e.asked ? " ｜ 已问 " + e.asked + " 次" : ""))).join("")
    : row("记忆事件", "没有待问的事件");

  el.innerHTML = offlineNote +
    panel("状态", "每 5 秒自动刷新", statusRows + hotRows + eventRows) +
    '<div class="hatch"></div>' +
    panel("参数", "保存后下一次 tick 生效，改前自动备份",
      '<div class="grid2">' + NUDGE_FIELDS.map(([k, label, kind]) =>
        nudgeField(k, label, kind, cfg[k])).join("") + "</div>" +
      '<div class="actions"><button class="btn btn--solid" onclick="nudgeSave()"><span>保存</span></button>' +
      '<button class="btn" onclick="nudgeRun(\'normal\')"><span>立即试发一条</span></button>' +
      '<button class="btn" onclick="nudgeRun(\'goodbye\')"><span>试发告别</span></button></div>');
}

async function nudgeSave() {
  const payload = { config: nudgeCollect() };
  let res = await doPost("api/nudge/save", payload);
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog("确认写入主动联系配置",
      '<div class="mfield"><span class="mfield__label">' + esc((pv.enabled ? "开启" : "关闭")) + "</span>" +
      '<div class="mfield__hint">目标 ' + esc((pv.targets || []).join(", ")) +
      " · 静默 " + esc(pv.quiet || "-") + " · 热点 " + (pv.hot_topics ? "开" : "关") +
      " · 事件 " + (pv.memory_events ? "开" : "关") + " · 上限 " + esc(pv.max_chars) + " 字</div></div>",
      "确认");
    if (!ok) return;
    res = await doPost("api/nudge/save", {
      ...payload,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  }
  await load();
  toast("已保存" + (res.data.backup ? "（旧配置已备份 " + esc(res.data.backup) + "）" : ""));
}

async function nudgeRun(kind) {
  const payload = { kind: kind };
  let res = await doPost("api/nudge/run", payload);
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  if (res.data.need_confirm) {
    const ok = await confirmDialog("确认：立即发一条",
      '<div class="mfield"><span class="mfield__label">' + esc(kind === "goodbye" ? "告别" : "普通搭话") + "</span>" +
      '<div class="mfield__hint">会立刻往你私聊发一条消息（忽略静默/晚睡/活跃保护）</div></div>', "发送");
    if (!ok) return;
    res = await doPost("api/nudge/run", {
      ...payload,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
    if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  }
  toast(String(res.data.result || "已触发"));
}

"""
