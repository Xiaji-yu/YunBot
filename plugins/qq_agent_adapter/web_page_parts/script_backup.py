"""管理页面 JavaScript：备份、统计视图与启动逻辑。"""

_BACKUP = r"""function renderBackup(d) {
  const el = document.getElementById("backupView");
  if (!el) return;
  const items = d.items || [];
  const job = d.job || {};
  const latest = d.latest;
  const disk = d.disk;
  const mirror = d.mirror || {};
  const stale = latest && latest.age_h > 30;
  const state = job.running
    ? chip("备份中…", "chip--hatch")
    : job.last_error
      ? chip("上次失败", "chip--alert")
      : chip("就绪", "chip--ink");
  const kindText = {
    pg_dump: "pg_dump",
    jsonl: "jsonl",
    pg_dump_encrypted: "pg_dump（age 加密）",
  };
  const rows = items.map(it => {
    const isLatest = latest && it.name === latest.name;
    const nameArg = esc(it.name);
    return '<div class="wrow"><span class="wk">' +
      '<b class="mono">' + nameArg + "</b> " +
      (isLatest ? chip("最新", "chip--ink") : "") +
      '<span style="color:var(--muted);font-size:11px">' +
        fmtTime(it.mtime) + " · " +
        esc(kindText[it.kind] || it.kind) + " · " + fmtBytes(it.bytes) +
        (it.has_sha256 ? " · sha256 ✓" : " · 无 sha256") +
      "</span></span>" +
      rowActsMenu(
        '<button type="button" class="btn" data-backup-action="verify" data-name="' + nameArg + '"><span>校验</span></button>' +
        '<button type="button" class="btn" data-backup-action="download" data-name="' + nameArg + '"><span>下载</span></button>' +
        (d.write_enabled && !isLatest
          ? '<button type="button" class="btn btn--danger" data-backup-action="delete" data-name="' + nameArg + '"><span>删除</span></button>'
          : "")) +
      "</div>";
  }).join("");
  const mirrorText = mirror.configured
    ? '<span class="mono">' + esc(mirror.dir) + "</span>" +
      (mirror.readable ? "（可读）" : '<span style="color:var(--warn)">（不可读/未挂载）</span>')
    : "未配置";
  el.innerHTML =
    '<section class="sec">' + secHead("B1", "备份状态", "STATUS") +
      '<div class="sec__grid">' + panel("当前策略", d.enabled ? "自动备份已开启" : "自动备份已关闭",
        row("目录", '<span class="mono">' + esc(d.dir) + "</span>") +
        row("保留份数", num(d.keep)) +
        row("异地镜像", mirrorText) +
        row("最新备份", latest
          ? '<span class="mono">' + esc(latest.name) + "</span> · " + fmtTime(latest.mtime) +
            " · " + (stale
              ? '<span style="color:var(--warn)">' + latest.age_h + " 小时前</span>"
              : latest.age_h + " 小时前")
          : "—") +
        row("合计", items.length + " 份 · " + fmtBytes(d.totals ? d.totals.bytes : 0)) +
        row("磁盘剩余", disk ? fmtBytes(disk.free) + " / " + fmtBytes(disk.total) : "—") +
        '<div class="wrow" style="border-bottom:none"><span class="wk">' + state +
          (job.last_error
            ? '<span style="color:var(--muted);font-size:11px">' + esc(job.last_error) + "</span>"
            : "") +
        "</span>" +
        (d.write_enabled
          ? '<button class="btn btn--solid" onclick="backupRun()"' +
            (job.running ? " disabled" : "") + "><span>" +
            (job.running ? "备份中…" : "立即备份") + "</span></button>"
          : '<span class="row__v--muted" style="font-size:11px">写入未开启（AGENT_WEB_WRITE=1 + CIDR）</span>') +
        "</div>") + "</div></section>" +
    '<section class="sec">' + secHead("B2", "历史备份", "HISTORY") +
      '<div class="sec__grid">' + panel("本地备份文件", items.length + " 份",
        rows || '<div class="row row__v--muted">暂无备份</div>') +
      "</div></section>";
}
(function () {
  const view = document.getElementById("backupView");
  if (!view) return;
  view.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-backup-action]");
    if (!btn || !view.contains(btn)) return;
    const name = btn.getAttribute("data-name") || "";
    const actions = { verify: backupVerify, download: backupDownload, delete: backupDelete };
    const run = actions[btn.getAttribute("data-backup-action")];
    if (run) run(name);
  });
})();
async function backupRun() {
  const r1 = await doPost("api/backup/run", {});
  if (r1.status !== 200) {
    toast("失败：" + (r1.data.detail || JSON.stringify(r1.data)), "err");
    return;
  }
  if (!r1.data.need_confirm) { toast("已开始备份"); load(); return; }
  const ok = await confirmDialog("确认：立即备份",
    '<div class="mfield"><span class="mfield__label">目标目录</span>' +
      '<div class="mfield__hint mono">' + esc(r1.data.dir) +
      " · 保留 " + esc(String(r1.data.keep)) + " 份</div></div>",
    "开始备份");
  if (!ok) return;
  const r2 = await doPost("api/backup/run", {
    confirm_token: r1.data.confirm_token,
    confirm_nonce: r1.data.confirm_nonce,
  });
  if (r2.status === 200 && r2.data.ok) { toast("备份任务已启动"); load(); }
  else toast("失败：" + (r2.data.detail || JSON.stringify(r2.data)), "err");
}
async function backupVerify(name) {
  toast("校验中：" + name);
  const r = await doPost("api/backup/verify", { name: name });
  if (r.status !== 200) {
    toast("失败：" + (r.data.detail || r.data.error || JSON.stringify(r.data)), "err");
    return;
  }
  if (r.data.ok) {
    toast("校验通过：" + name +
      (r.data.checksum === "verified" ? "（SHA256 一致）" : "（无可比对 sidecar）"));
  } else {
    toast("校验失败：" + (r.data.error || "未知原因"), "err");
  }
}
async function backupDelete(name) {
  const r1 = await doPost("api/backup/delete", { name: name });
  if (r1.status !== 200) {
    toast("失败：" + (r1.data.detail || JSON.stringify(r1.data)), "err");
    return;
  }
  const ok = await confirmDialog("确认：删除备份",
    '<div class="mfield"><span class="mfield__label mono">' + esc(name) + "</span>" +
      '<div class="mfield__hint">' + fmtBytes(r1.data.bytes) + " · " + fmtTime(r1.data.mtime) +
      "<br>删除后不可恢复（最新一份受保护，不能在这里删）</div></div>",
    "删除");
  if (!ok) return;
  const r2 = await doPost("api/backup/delete", {
    name: name,
    confirm_token: r1.data.confirm_token,
    confirm_nonce: r1.data.confirm_nonce,
  });
  if (r2.status === 200 && r2.data.ok) { toast("已删除：" + name); load(); }
  else toast("失败：" + (r2.data.detail || JSON.stringify(r2.data)), "err");
}
async function backupDownload(name) {
  const r1 = await doPost("api/backup/download", { name: name });
  if (r1.status !== 200) {
    toast("失败：" + (r1.data.detail || JSON.stringify(r1.data)), "err");
    return;
  }
  if (!r1.data.need_confirm) { toast("该文件不需要确认？", "err"); return; }
  const ok = await confirmDialog("确认：下载备份",
    '<div class="mfield"><span class="mfield__label mono">' + esc(name) + "</span>" +
      '<div class="mfield__hint">' + fmtBytes(r1.data.bytes) + " · " + fmtTime(r1.data.mtime) +
      "<br>该文件包含聊天记录、知识库与人格数据，请妥善保管。</div></div>",
    "下载");
  if (!ok) return;
  // 第二段只回 JSON（一次性票据），文件由浏览器原生 GET 流式下载：
  // 旧实现 fetch→Blob→a.click() 会把整个备份读进内存，183MB 在手机/内嵌
  // 浏览器上会静默失败（2026-10-25 线上：200 后没有任何下载拉起）。
  let resp;
  try {
    resp = await fetch("api/backup/download", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + tok() },
      body: JSON.stringify({
        name: name,
        confirm_token: r1.data.confirm_token,
        confirm_nonce: r1.data.confirm_nonce,
      }),
    });
  } catch (e) {
    toast("下载失败：" + e, "err");
    return;
  }
  let data = {};
  try { data = await resp.json(); } catch (e) { data = {}; }
  if (!resp.ok || !data.ok) {
    toast("失败：" + (data.detail || resp.status), "err");
    return;
  }
  const a = document.createElement("a");
  a.href = data.download_url;
  a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  toast("已开始下载：" + name);
}
function renderStats(d) {
  const out = document.getElementById("statsOut");
  if (!d || !d.enabled) {
    out.innerHTML = '<div class="sec">' + secHead("05", "群聊发言统计", "GROUP STATS") +
      '<div class="panel"><div class="panel__bd">' +
      row("状态", "未开启（AGENT_GROUP_STATS=0）") + "</div></div></div>";
    return;
  }
  const wins = (d.windows && d.windows.length) ? d.windows : [
    { key: "last", label: "上周", start: (d.window || {}).start, end: (d.window || {}).end, groups: d.groups || [] },
  ];
  const lastW = wins.find(x => x.key === "last") || wins[0] || {};
  const curW = wins.find(x => x.key === "current") || wins[1] || {};
  // 两周边并集：某群只在其中一周出现也要显示（另一侧标"无记录"）
  const byGroup = new Map();
  wins.forEach(w => (w.groups || []).forEach(g => {
    if (!byGroup.has(g.group_id)) byGroup.set(g.group_id, {});
    byGroup.get(g.group_id)[w.key] = g;
  }));
  let html = '<div class="sec">' + secHead("05", "群聊发言统计", "GROUP STATS") +
    '<div class="logmeta mono">上周 ' + esc(statsRange(lastW)) +
    " · 本周（进行中）" + esc(statsRange(curW)) +
    " · 数据每 flush 周期聚合（见 AGENT_GROUP_STATS_FLUSH_SECONDS）</div>";
  if (d.error) {
    html += '<div class="logmeta mono">部分数据读取失败：' + esc(d.error) + "</div>";
  }
  if (!byGroup.size) {
    html += '<div class="panel"><div class="panel__bd">' +
      row("数据", "上周与本周都没有任何群的发言记录") + "</div></div>";
  }
  for (const [gid, pair] of byGroup) {
    html += '<div class="sec__grid" style="margin-top:12px">' +
      panel("群 " + esc(gid) + " · 上周", esc(statsRange(lastW)),
        statsWindowBody(pair.last)) +
      panel("群 " + esc(gid) + " · 本周（进行中）", esc(statsRange(curW)),
        statsWindowBody(pair.current)) +
      "</div>";
  }
  html += "</div>";
  out.innerHTML = html;
}
// 支持 ?view=settings 深链（tab 名不是机密，放 query 无妨；token 仍只走 #fragment）
const _initialView = new URLSearchParams(location.search).get("view");
setView(["overview", "settings", "model", "tts", "mcp", "persona", "memory", "backup", "stats", "nudge", "cron", "logs"].includes(_initialView) ? _initialView : "overview");
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.getElementById("modalMask")) {
    // 有未保存修改的编辑框不随 ESC 关闭（同点蒙层禁用的一致口径：modal 只
    // 经按钮关闭；ESC 对纯确认框仍是快捷取消——那没有可丢的内容）
    if (_modalDirty()) toast("有未保存的修改：请先保存，或点「取消」丢弃", "warn");
    else closeModal();
  }
});
gateInput(); // 浏览器自动填充不保证触发 input 事件：启动时对齐一次提交按钮的可用态
bindSettingRowActions();
bindProviderPanelActions();
bindRowActsMenus();
// 窄屏导航横滑的渐隐提示：滚到头/缩放后都要重算
const _tabsBar = document.querySelector(".tabs");
if (_tabsBar) _tabsBar.addEventListener("scroll", syncTabsHint, { passive: true });
window.addEventListener("resize", syncTabsHint);
load();
setInterval(load, 5000);
"""
