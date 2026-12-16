"""管理页面 JavaScript：日志查看与群统计共用逻辑。"""

_LOGS = r"""function logUrl() { return "api/logs?" + logParams(); }
function logReset() { logState.after = 0; logState.dirty = true; load(); }
async function logDownload() {
  // fetch + Blob：location.href 导航带不上 Authorization 头，Bearer 门禁下
  // 必然 401（REVIEW M7 复现实锤——旧实现页面里点了只会拿到 401）
  const f = document.getElementById("logFile").value || "agent.log";
  let r;
  try {
    r = await fetch("api/logs/download?file=" + encodeURIComponent(f),
      { headers: { "Authorization": "Bearer " + tok() } });
  } catch (e) { alert("下载失败：" + e); return; }
  if (!r.ok) { alert("下载失败：HTTP " + r.status); return; }
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = f;
  a.click();
  URL.revokeObjectURL(a.href);
}
function logCls(level) {
  if (level === "ERROR" || level === "CRITICAL") return "lv--err";
  if (level === "WARNING") return "lv--warn";
  return "";
}
async function renderLogs(d) {
  // 文件清单：随每次加载刷新（目录最多十几个文件，开销可忽略）
  let files = [];
  try {
    const fr = await fetch("api/logs/files", { headers: { "Authorization": "Bearer " + tok() } });
    files = (await fr.json()).files || [];
  } catch (e) { /* 清单失败不挡日志正文 */ }
  const sel = document.getElementById("logFile");
  const want = files.map(f => f.name).join("\u0000");
  if (sel.dataset.sig !== want) {
    sel.dataset.sig = want;
    sel.innerHTML = files.map(f =>
      "<option value=\"" + esc(f.name) + "\">" + esc(f.name) +
      (f.current ? "（当前）" : "") + " · " + num(f.size) + "B</option>").join("");
    if (!files.some(f => f.name === sel.value) && files.length) sel.value = files[0].name;
  }
  // incremental：入口处的 logState.after 是上一轮游标——>0 说明本次请求带了
  // after（自动刷新的增量轮询）。增量必须**追加**而非整体替换：否则勾了自动
  // 刷新后每 5s 只剩最近 5 秒的 0–2 行，历史窗口被冲掉（线上实测反馈）。
  // 服务端 reset=true（游标越过文件尺寸 = 轮转/截断）时必须整体替换：增量
  // 追加会把**新文件**的尾窗接在**旧文件**遗留行后面，两文件无缝混排
  // （REVIEW-3ce6e0a..de09478 L1）。
  const incremental = logState.after > 0 && !d.reset;
  logState.after = d.end_offset || 0;
  const out = document.getElementById("logOut");
  if (incremental) {
    out.querySelectorAll(".logph").forEach(el => el.remove());  // 清掉空态占位
    for (const x of d.lines || []) out.appendChild(logLineDiv(x));
    while (out.childElementCount > LOG_DOM_CAP) out.removeChild(out.firstElementChild);
  } else if ((d.lines || []).length) {
    out.replaceChildren(...(d.lines || []).map(logLineDiv));
  } else {
    out.innerHTML = '<div class="logph">（窗口内没有匹配的行）</div>';
  }
  const meta = document.getElementById("logMeta");
  const bits = [];
  bits.push(d.file + " · " + num(d.size) + "B");
  if (incremental) {
    bits.push("新增 " + num(d.returned) + " · 累计 " + num(out.childElementCount) + " 行");
  } else {
    bits.push("显示 " + num(d.returned) + " 行（" + num(d.start_offset) + "–" + num(d.end_offset) + "）");
  }
  if (d.truncated) bits.push("仅尾部窗口");
  if (d.reset) bits.push("⚠ 游标失效（文件已轮转），已回到尾部");
  if ((d.errors || []).length) bits.push("错误: " + d.errors.join("; "));
  meta.textContent = bits.join(" · ");
}

// 日志行 DOM：textContent 而非 innerHTML 拼接——日志正文天然不可信，
// 拼接 HTML 等于把日志内容当标记解析（XSS 面）。
const LOG_DOM_CAP = 3000;  // 追加模式的行数上限，防长时间挂机时 DOM 无界增长
function logLineDiv(x) {
  const div = document.createElement("div");
  div.className = logCls(x.level);
  div.textContent = x.ts + " " + x.level + " " + x.logger + ": " + x.msg;
  return div;
}

// 群发言统计（只读聚合数据：条数/名片快照/词频/小时直方图，无消息正文）
function statsRange(w) {
  return (w && w.start) ? (w.start + " ~ " + w.end) : "";
}
function statsWindowBody(g) {
  if (!g) return '<div class="row row__v--muted">无记录</div>';
  let inner = row("群友条数", num(g.window_total) + " 条 · " + num(g.users) + " 人");
  if ((g.top || []).length) {
    inner += '<div class="logmeta mono" style="margin:10px 0 4px">TOP ' + g.top.length + "</div>";
    for (const r of g.top) {
      const name = r.nickname
        ? esc(r.nickname) + ' <span class="mono" style="color:var(--muted)">' + esc(r.user_id) + "</span>"
        : '<span class="mono">' + esc(r.user_id) + "</span>";
      inner += row(name, num(r.msgs) + " 条 · " + r.pct + "%");
    }
  }
  if ((g.words || []).length) {
    const ws = g.words
      .map(x => esc(x.word) + '<em style="color:var(--muted);font-style:normal"> ×' + num(x.count) + "</em>")
      .join(" &nbsp;");
    inner += '<div class="logmeta mono" style="margin:10px 0 4px">高频词 TOP ' + g.words.length + "</div>" +
      '<div style="font-size:13px;line-height:2">' + ws + "</div>";
  }
  return inner;
}
// 「备份」标签：只读状态 + 历史列表；立即备份/删除/下载都要 TOTP 两段确认。
// 列表刻意不做全量校验（单份 183MB），校验是显式按钮。
function fmtBytes(n) {
  n = Number(n || 0);
  if (n >= 1024 * 1024 * 1024) return (n / 1024 / 1024 / 1024).toFixed(1) + " GB";
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
  if (n >= 1024) return (n / 1024).toFixed(1) + " KB";
  return n + " B";
}
function fmtTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString() : "—";
}
"""
