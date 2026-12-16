"""自包含的管理页面（HTML/CSS/JS）。

必须是 raw string：内容里的反斜杠要原样进浏览器（如 JS 的 join("\\n")）。
普通三引号会把 \\n 吃成真实换行，导致脚本语法错误、页面白屏。
"""

_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>YunBot 总览</title>
<style>
:root{
  --paper:#f5f4f1; --paper-2:#efeeea; --ink:#111111; --ink-soft:#3a3a3a;
  --muted:#8a8782; --line:#111111; --line-soft:#cbc9c3; --white:#fff;
  --alert:#b23c2a;
  --sans:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei','PingFang SC','Hiragino Sans GB',sans-serif;
  --mono:'JetBrains Mono',ui-monospace,SFMono-Regular,Consolas,'Liberation Mono',Menlo,monospace;
  --pad:clamp(18px,3.6vw,54px); --maxw:1440px; --ease:cubic-bezier(.2,.7,.2,1);
}
*,*::before,*::after{box-sizing:border-box}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);
  font-size:15px;line-height:1.6;-webkit-font-smoothing:antialiased}
::selection{background:var(--ink);color:var(--paper)}
:focus-visible{outline:1px solid var(--ink);outline-offset:3px}
h1,h2,h3,p{margin:0}
input,button{font:inherit;color:inherit}
.mono{font-family:var(--mono);font-size:11px;font-weight:400;letter-spacing:.14em;text-transform:uppercase}
.wrap{width:100%;max-width:var(--maxw);margin:0 auto;padding:0 var(--pad)}

/* 页眉 ------------------------------------------------------------------ */
.hdr{position:sticky;top:0;z-index:10;background:var(--paper);border-bottom:1px solid var(--line);
  padding-top:env(safe-area-inset-top,0px)}
.hdr__in{display:flex;align-items:center;gap:18px;height:56px}
.hdr__brand{display:flex;align-items:baseline;gap:12px;min-width:0}
.hdr__mark{font-size:13px;line-height:1}
.hdr__name{font-family:var(--mono);font-size:13px;font-weight:600;letter-spacing:.2em}
.hdr__sub{color:var(--muted)}
.hdr__right{margin-left:auto;color:var(--muted);white-space:nowrap}
.dot{display:inline-block;width:7px;height:7px;border:1px solid var(--line);
  border-radius:var(--radius-pill,999px);margin-right:7px;vertical-align:1px}
.dot--on{background:var(--ink)}
.dot--off{background:repeating-linear-gradient(45deg,var(--ink) 0 1px,transparent 1px 4px)}

/* 斜纹分隔条（点阵/工程图纸感） ---------------------------------------- */
.hatch{height:16px;border-top:1px solid var(--line);border-bottom:1px solid var(--line);
  background-image:repeating-linear-gradient(45deg,var(--ink) 0 1px,transparent 1px 5px);
  background-size:auto 100%;opacity:.55}
@media (prefers-reduced-motion:no-preference){
  .hatch{background-size:254.5585px 100%;animation:hatchFlow 32s linear infinite}
  @keyframes hatchFlow{to{background-position:-254.5585px 0}}
}

/* 视图切换 -------------------------------------------------------------- */
.tabs{display:flex;gap:8px;margin:22px 0 20px}
.btn.back-btn{display:none}
.tab{font-family:var(--mono);font-size:11px;letter-spacing:.14em;text-transform:uppercase;
  background:none;border:1px solid var(--line-soft);color:var(--muted);
  padding:8px 16px;cursor:pointer;transition:border-color var(--ease),color var(--ease)}
.tab:hover{border-color:var(--ink);color:var(--ink)}
.tab.is-on{border-color:var(--line);color:var(--ink);background:var(--paper-2)}

/* 日志查看 -------------------------------------------------------------- */
.logbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:18px 0 10px}

/* 受控写入 -------------------------------------------------------------- */
.wrow{display:flex;align-items:center;justify-content:space-between;gap:10px;
  padding:7px 0;border-bottom:1px solid var(--paper-2)}
.wk{display:flex;flex-direction:column;gap:2px;font-size:12px;color:var(--ink)}
/* 设置行右侧（chips / 值 / 按钮）：桌面一行排开；窄屏由 .wrow--set 改成网格重排 */
.wrow__side{display:flex;align-items:center;gap:6px;flex-shrink:0}
.wrow__chips{display:flex;align-items:center;gap:6px}
.wrow__val{max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wrow__act{display:flex;align-items:center}
.wrow__warn{display:block;margin-top:2px;color:var(--alert);font-size:11px;line-height:1.45}
/* 列表行操作收进右侧「⋯」菜单：按钮不再挤成一排撑破窄屏。
   按钮保留在 .rowacts__menu 内，事件委托与两段确认流程都不变。
   触发器是 40px 圆形图标钮（展开态反色）；菜单项是平铺整行——不要胶囊外形、
   也不要 .btn 那套 0.55s 横向填充（整行菜单里读起来像一排药丸），改瞬时反色；
   危险项用 --alert 单独标色。菜单展开期间轮询会停（见 doLoad），所以它必须
   撑得住「开着不动」：有 max-height + 自滚，不会被视口底边切掉够不着。 */
.rowacts{position:relative;display:flex;align-items:center;justify-content:flex-end;flex:0 0 auto}
.rowacts__toggle{width:40px;min-width:40px;height:40px;padding:0;font-size:18px;line-height:1;
  border:1px solid var(--line-soft);background:transparent;color:var(--ink);
  transition:border-color var(--ease),background-color var(--ease),color var(--ease)}
.rowacts__toggle::before{display:none}
.rowacts__toggle:hover,.rowacts__toggle:focus-visible{border-color:var(--ink);
  background:var(--paper-2);color:var(--ink)}
.rowacts--open .rowacts__toggle,.rowacts--open .rowacts__toggle:hover{border-color:var(--ink);
  background:var(--ink);color:var(--paper)}
.rowacts__menu{display:none;position:absolute;right:0;top:calc(100% + 8px);z-index:40;
  min-width:176px;max-width:calc(100vw - 40px);max-height:min(60vh,420px);overflow-y:auto;
  flex-direction:column;align-items:stretch;gap:0;padding:4px;background:var(--paper);
  border:1px solid var(--line);box-shadow:0 1px 0 var(--line-soft),0 18px 40px -14px rgba(17,17,17,.34)}
.rowacts--open .rowacts__menu{display:flex}
.rowacts__menu .btn{width:100%;height:38px;justify-content:flex-start;text-align:left;padding:0 12px;
  border:0;border-radius:0;background:transparent;font-size:13px;
  transition:background-color .16s var(--ease),color .16s var(--ease)}
.rowacts__menu .btn::before{display:none}
.rowacts__menu .btn:hover,.rowacts__menu .btn:focus-visible{background:var(--ink);color:var(--paper)}
.rowacts__menu .btn--danger{color:var(--alert)}
.rowacts__menu .btn--danger:hover,.rowacts__menu .btn--danger:focus-visible{background:var(--alert);
  color:var(--paper)}
.rowacts__menu .chip{margin:4px 8px}
@media (prefers-reduced-motion:no-preference){
  .rowacts--open .rowacts__menu{animation:rowactsIn .18s var(--ease)}
  @keyframes rowactsIn{from{opacity:0;transform:translateY(-5px)}to{opacity:1;transform:none}}
}
.sel,.inp{font-family:var(--mono);font-size:11px;letter-spacing:.06em;background:var(--white);
  border:1px solid var(--line-soft);color:var(--ink);padding:7px 10px}
.sel:focus,.inp:focus{border-color:var(--line);outline:none}
.inp{width:min(240px,44vw)}
.logauto{display:flex;align-items:center;gap:6px;color:var(--ink-soft);cursor:pointer}
.logmeta{color:var(--muted);margin:0 0 8px}
.logpre{background:var(--white);border:1px solid var(--line-soft);padding:12px 14px;
  max-height:70vh;overflow:auto;font-size:11px;line-height:1.7;letter-spacing:0;
  white-space:pre-wrap;word-break:break-all;text-transform:none}
.logpre div{padding:1px 0;border-bottom:1px solid var(--paper-2)}
.logph{color:var(--muted)}
.lv--err{color:var(--alert)}
.lv--warn{color:#8a6d1a}

/* 记忆星云 -------------------------------------------------------------- */
.nebwrap{display:flex;flex-direction:column;gap:10px}
.nebhd{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.nebhd .mono{color:var(--muted)}
.nebhd .btn{margin-left:auto}
.nebbody{display:grid;grid-template-columns:minmax(0,1fr) 272px;gap:12px;align-items:start}
.nebcanvas{position:relative;height:min(64vh,520px);min-height:320px;border:1px solid var(--line);
  background:#0a0a0d;overflow:hidden;touch-action:none;cursor:grab}
.nebcanvas:active{cursor:grabbing}
.nebcanvas canvas{position:absolute;left:0;top:0;width:100%;height:100%;display:block}
/* 覆盖层只用来画 hover 高亮：不设 pointer-events:none 它会吃掉所有
   pointerdown/pointermove，主画布上的拖动/滚轮/点击全部失效（实测踩过） */
.nebcanvas canvas#nebCv2{pointer-events:none}
.nebtip{position:absolute;left:10px;top:9px;color:#7d7a72;font-size:10px;letter-spacing:.12em;
  line-height:1.7;pointer-events:none}
.nebcard{position:absolute;right:10px;bottom:10px;border:1px solid #2b2b33;
  background:rgba(12,12,16,.86);color:#cfccc2;padding:7px 10px;font-size:10px;line-height:1.7;
  min-width:172px;min-height:18px;pointer-events:none}
.nebcard b{color:#f0ece0}
.nebcard i{color:#7d7a72;font-style:normal}
.nebdetail{border:1px solid var(--line);background:var(--white);padding:11px 12px;
  height:min(64vh,520px);min-height:320px;overflow:auto;font-size:12px;line-height:1.65}
/* 详情区外壳：桌面只是 aside 的容器（折叠条隐藏）；窄屏变可折叠底部区（默认收起） */
.nebsheet{display:flex;flex-direction:column;min-width:0}
.nebsheet__bar{display:none}
.nebsheet__hint{font-style:normal;color:var(--muted)}
.nebdhd{display:flex;align-items:center;gap:8px;margin:0 0 9px;padding-bottom:7px;
  border-bottom:1px solid var(--line-soft)}
.nebdhd b{font-size:12px;font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis}
.nebdhd .btn{margin-left:auto;padding:3px 8px;font-size:10px}
.nebdrow{padding:7px 0;border-bottom:1px solid var(--paper-2)}
.nebdrow:last-child{border-bottom:0}
.nebdrow u{display:block;text-decoration:none;color:var(--muted);font-size:10px;
  font-family:var(--mono);letter-spacing:.08em;margin:0 0 3px}
.nebdtxt{white-space:pre-wrap;word-break:break-word;color:var(--ink-soft)}
.nebdmeta{color:var(--muted);font-size:10px;margin:9px 0 0;letter-spacing:.04em}
.nebdph{color:var(--muted);font-size:11px}
.neblegend{display:flex;gap:16px;flex-wrap:wrap;color:var(--muted)}
.neblegend span{display:flex;align-items:center;gap:6px}
.nebdot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#8a8782}
.nebdot--fact{background:#e9e5d8;box-shadow:0 0 6px #e9e5d8}
.nebdot--kb{background:#575765}
.nebdot--session{background:#8fb4d0;box-shadow:0 0 5px #8fb4d0}
.nebdot--orbit{background:#4a5a6a}
.nebgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));
  border-top:1px solid var(--line)}
.nebcell{padding:9px 12px 9px 0;border-bottom:1px solid var(--line)}
.nebcell b{display:block;font-family:var(--mono);font-size:15px}
.nebcell i{display:block;font-style:normal;font-size:11px;color:var(--muted)}
@media (max-width:900px){
  .nebbody{grid-template-columns:1fr}
  .nebdetail{height:auto;max-height:340px}
}

/* 登录门：全屏点阵纸底 + 四角准星 + 侧刻度尺 + 卡片边框延伸线 ----------------
   （版式参照 xiaji-home 内容后台：排版打样的对位标记语言）
   卡片四条边线各自向屏幕四边延伸（「裁切标记」）：线画在卡片层之下，
   穿过卡片的部分被实心卡片底盖住，看起来就是「从边距长进来、消失在卡片后面」。 */
.gate{position:fixed;inset:0;z-index:60;display:flex;align-items:center;justify-content:center;
  overflow:hidden;padding:24px;background-color:var(--paper);color:var(--ink);
  background-image:radial-gradient(circle,rgba(17,17,17,0.075) 1px,transparent 1.1px);
  background-size:17px 17px}
.gate__tag{position:absolute;top:26px;left:clamp(24px,5vw,72px);font-size:11px;letter-spacing:.18em;color:var(--ink-soft)}
.gate__tag--r{left:auto;right:clamp(24px,5vw,72px);color:var(--muted)}
.gate__foot{position:absolute;left:clamp(24px,5vw,72px);bottom:26px;font-size:11px;letter-spacing:.12em;color:var(--muted)}
.gate__foot--r{left:auto;right:clamp(24px,5vw,72px);text-align:right}
/* 四角十字准星 */
.gate__mark{position:absolute;width:15px;height:15px}
.gate__mark::before,.gate__mark::after{content:'';position:absolute;background:var(--ink-soft)}
.gate__mark::before{left:0;right:0;top:50%;height:1px}
.gate__mark::after{top:0;bottom:0;left:50%;width:1px}
.gate__mark--tl{top:14px;left:14px}
.gate__mark--tr{top:14px;right:14px}
.gate__mark--bl{bottom:14px;left:14px}
.gate__mark--br{bottom:14px;right:14px}
/* 屏幕两侧的刻度尺（仪器面板语言） */
.gate__ticks{position:absolute;top:50%;transform:translateY(-50%);width:9px;height:34vh;
  background:repeating-linear-gradient(to bottom,var(--line-soft) 0 1px,transparent 1px 11px)}
.gate__ticks--l{left:22px}
.gate__ticks--r{right:22px}
/* 面板与四条延伸线 */
.gate__panel{position:relative;width:min(460px,100%)}
/* 卡片两侧的纵向标注线：贴着卡片边框各两条（一实一点），上下贯穿全屏 */
.gate__vrules{position:absolute;top:0;bottom:0;width:56px;pointer-events:none}
.gate__vrules--l{right:100%}
.gate__vrules--r{left:100%}
.gate__vrules::before{content:'';position:absolute;top:0;bottom:0;width:1px;
  background:linear-gradient(to bottom,transparent,var(--line-soft) 40px,var(--line-soft) calc(100% - 40px),transparent)}
.gate__vrules::after{content:'';position:absolute;top:0;bottom:0;width:1px;opacity:.55;
  background:repeating-linear-gradient(to bottom,var(--line-soft) 0 5px,transparent 5px 12px)}
.gate__vrules--l::before{right:22px}
.gate__vrules--l::after{right:46px}
.gate__vrules--r::before{left:22px}
.gate__vrules--r::after{left:46px}
.gate__rule{position:absolute;background:var(--line);z-index:0}
/* 延伸线的远端各落一枚小方点节点（8 个，图纸的定位标记） */
.gate__rule::before,.gate__rule::after{content:'';position:absolute;width:5px;height:5px;background:var(--ink)}
.gate__rule--t::before{left:30px;top:50%;transform:translateY(-50%)}
.gate__rule--t::after{right:30px;top:50%;transform:translateY(-50%)}
.gate__rule--b::before{left:30px;bottom:50%;transform:translateY(50%)}
.gate__rule--b::after{right:30px;bottom:50%;transform:translateY(50%)}
.gate__rule--l::before{top:30px;left:50%;transform:translateX(-50%)}
.gate__rule--l::after{bottom:30px;left:50%;transform:translateX(-50%)}
.gate__rule--r::before{top:30px;right:50%;transform:translateX(50%)}
.gate__rule--r::after{bottom:30px;right:50%;transform:translateX(50%)}
.gate__rule--t{left:50%;top:0;width:100vw;height:1.5px;transform:translate(-50%,-50%)}
.gate__rule--b{left:50%;bottom:0;width:100vw;height:1.5px;transform:translate(-50%,50%)}
.gate__rule--l{top:50%;left:0;width:1.5px;height:100vh;transform:translate(-50%,-50%)}
.gate__rule--r{top:50%;right:0;width:1.5px;height:100vh;transform:translate(50%,-50%)}

/* 开场编排：主线四条沿各自方向推进进场，卡片先淡入，结构线与标注线随后 */
@keyframes gate-in-t{from{transform:translate(calc(-50% - 100vw),-50%)}to{transform:translate(-50%,-50%)}}
@keyframes gate-in-b{from{transform:translate(calc(-50% + 100vw),50%)}to{transform:translate(-50%,50%)}}
@keyframes gate-in-l{from{transform:translate(-50%,calc(-50% - 100vh))}to{transform:translate(-50%,-50%)}}
@keyframes gate-in-r{from{transform:translate(50%,calc(-50% + 100vh))}to{transform:translate(50%,-50%)}}
@keyframes gate-in-h-left{from{transform:translate(calc(-50% - 100vw),0)}to{transform:translate(-50%,0)}}
@keyframes gate-in-h-right{from{transform:translate(calc(-50% + 100vw),0)}to{transform:translate(-50%,0)}}
@keyframes gate-in-v-top{from{transform:translateY(-100vh)}to{transform:translateY(0)}}
@keyframes gate-in-v-bottom{from{transform:translateY(100vh)}to{transform:translateY(0)}}
@keyframes gate-card-in{from{opacity:0;transform:translateY(18px)}to{opacity:1;transform:translateY(0)}}
@keyframes gate-fade{from{opacity:0}to{opacity:1}}
.gate__rule--t{animation:gate-in-t .75s var(--ease) .3s both}
.gate__rule--l{animation:gate-in-l .75s var(--ease) .5s both}
.gate__rule--r{animation:gate-in-r .75s var(--ease) .65s both}
.gate__rule--b{animation:gate-in-b .75s var(--ease) .8s both}
.gate__vrules--l{animation:gate-in-v-top .9s var(--ease) .9s both}
.gate__vrules--r{animation:gate-in-v-bottom .9s var(--ease) 1.05s both}
.gate__card{animation:gate-card-in .6s var(--ease) .12s both}
.gate__bar::after{animation:gate-in-h-right .7s var(--ease) .95s both}
.gate__no::after{animation:gate-in-h-left .7s var(--ease) 1.05s both}
.gate__session::before{animation:gate-in-h-left .7s var(--ease) 1.15s both}
.gate__row::before{animation:gate-in-h-right .7s var(--ease) 1.25s both}
.gate__tag,.gate__foot{animation:gate-fade .6s var(--ease) 1.4s both}
.gate__ticks{animation:gate-fade .6s var(--ease) 1.2s both}
.gate__mark{animation:gate-fade .6s var(--ease) 1.3s both}
/* 进场编排带 1s+ 延迟：reduced-motion 下必须把延迟一并清零，否则元素停在
   opacity:0 的首帧（下面的全局 reduced-motion 只清了 duration，不管 delay） */
@media (prefers-reduced-motion:reduce){
  .gate,.gate *,.gate *::before,.gate *::after{animation-duration:.01ms!important;animation-delay:0s!important}
}

/* 卡片（实心纸底，盖住穿过自己的线） */
.gate__card{position:relative;z-index:1;background:var(--paper);border:1.5px solid var(--line);
  box-shadow:8px 8px 0 rgba(17,17,17,0.08)}
.gate__bar,.gate__no,.gate__row,.gate__session{position:relative}
/* 卡片内的结构分隔线延伸贯穿全屏：伪元素以分隔线为中心横贯 100vw，
   卡片内的部分与 border 重合（同色同宽看不出），卡片外露出「从边距长进来」 */
.gate__bar::after,.gate__no::after,.gate__row::before,.gate__session::before{
  content:'';position:absolute;left:50%;width:100vw;height:1px;background:var(--line-soft);
  transform:translateX(-50%);pointer-events:none;z-index:-1}
.gate__bar::after{bottom:-1px}
.gate__no::after{bottom:-1px}
.gate__row::before{top:-1px}
.gate__session::before{top:-1px}

.gate__bar{display:flex;align-items:center;justify-content:space-between;padding:13px 32px;
  border-bottom:1px solid var(--line);font-size:10.5px;letter-spacing:.18em;color:var(--ink-soft)}
.gate__bar span:last-child{color:var(--muted)}
.gate__form{display:flex;flex-direction:column;padding:34px 32px 28px}
/* 章节编号行：站点里「01 / 02 / 03」的板式语言 */
.gate__no{display:flex;align-items:baseline;justify-content:space-between;font-size:10.5px;
  letter-spacing:.14em;color:var(--muted);border-bottom:1px solid var(--line-soft);
  padding-bottom:12px;margin-bottom:30px}
.gate__welcome{margin:0 0 8px;font-size:30px;font-weight:800;letter-spacing:.02em}
.gate__sub{margin:0 0 40px;font-size:13px;color:var(--muted)}
.gate__labelrow{display:flex;align-items:baseline;justify-content:space-between;
  /* 和输入条同一档内边距：标签、正文、右侧按钮站在同一条竖向基准线上 */
  padding:0 10px 0 14px}
.gate__label{font-size:11px;letter-spacing:.1em;color:var(--ink-soft);margin-bottom:6px}
.gate__labelen{font-size:10px;letter-spacing:.14em;color:var(--muted)}
/* 输入条：只留底部一条 1px 细线，像印刷表单上的填写栏。
   聚焦时不套方框 —— 而是「把这一格填进纸面」：
   极轻的纸色底 + 底线转墨 + 左侧定位块长出来 + 刻度尺淡出 */
.gate__field{position:relative;display:flex;align-items:center;padding:0 10px 0 14px;
  border-bottom:1px solid var(--line-soft);background:transparent;
  transition:border-bottom-color .2s var(--ease),background-color .2s var(--ease)}
/* 填写刻度尺：输入条下方一排细刻度（图纸的填写栏语言） */
.gate__field::before{content:'';position:absolute;left:0;right:0;bottom:-8px;height:5px;
  background:repeating-linear-gradient(to right,var(--line-soft) 0 1px,transparent 1px 13px);
  opacity:.55;pointer-events:none;transition:opacity .2s var(--ease)}
/* 左侧定位块：聚焦时从中间长出来，标出「正在填这一格」 */
.gate__field::after{content:'';position:absolute;left:0;top:50%;width:2px;height:0;background:var(--ink);
  transform:translateY(-50%);transition:height .22s var(--ease);pointer-events:none}
.gate__field:focus-within{border-bottom-color:var(--ink);background:var(--paper-2)}
.gate__field:focus-within::before{opacity:0}
.gate__field:focus-within::after{height:20px}
.gate__field,.gate__field:focus-within,.gate__input,.gate__input:focus,.gate__input:focus-visible{
  outline:none;box-shadow:none}
/* 墨色焦点线只在「token 不对」时用：出错才值得多一条线 */
.gate__caret{position:absolute;left:0;right:0;bottom:-1.5px;height:2px;background:var(--ink);
  transform:scaleX(0);transform-origin:left;transition:transform .35s var(--ease);pointer-events:none}
/* token 不对：底线变红 + 整条抖动（gate__field--error 由 JS 在验证失败时挂上） */
.gate__field--error{border-bottom-color:var(--alert);animation:gate-shake .4s var(--ease)}
.gate__field--error::after{background:var(--alert)}
.gate__field--error .gate__caret{background:var(--alert);transform:scaleX(1)}
@keyframes gate-shake{20%{transform:translateX(-7px)}40%{transform:translateX(7px)}
  60%{transform:translateX(-4px)}80%{transform:translateX(4px)}}
.gate__caps{margin:10px 0 0;font-size:11px;letter-spacing:.08em;color:var(--alert)}
.gate__input{flex:1;min-width:0;border:0;background:transparent;font:inherit;font-size:15px;
  /* 上下留够呼吸，左右交给输入条自己的内边距 —— 聚焦时底色块才不会撑出边缘 */
  padding:15px 0 14px;color:var(--ink);caret-color:var(--ink);outline:none;box-shadow:none;
  appearance:none;-webkit-appearance:none}
.gate__input::placeholder{color:var(--muted);opacity:.55;transition:opacity .2s var(--ease)}
.gate__field:focus-within .gate__input::placeholder{opacity:.38}
/* 浏览器自动填充会把输入框涂成淡黄/淡蓝，和纸面不搭：
   用等大面积的内阴影盖住它，文字与光标仍保持墨色 */
.gate__input:-webkit-autofill,.gate__input:-webkit-autofill:hover,.gate__input:-webkit-autofill:focus{
  -webkit-text-fill-color:var(--ink);-webkit-box-shadow:0 0 0 1000px var(--paper-2) inset;
  caret-color:var(--ink);transition:background-color 99999s ease-out 0s}
.gate__show{border:0;background:none;font-family:var(--mono);font-size:11px;letter-spacing:.06em;
  color:var(--muted);cursor:pointer;padding:6px 0 6px 12px;outline:none;transition:color .15s var(--ease)}
.gate__show:hover{color:var(--ink)}
/* 键盘走到这里时用下划线提示，而不是再画一个方框 */
.gate__show:focus-visible{color:var(--ink);text-decoration:underline;text-underline-offset:3px;outline:none}
.gate__submit{margin-top:40px;border:1px solid var(--line);background:var(--ink);color:var(--paper);
  font:inherit;font-size:14px;font-weight:600;letter-spacing:.28em;
  text-indent:.28em; /* 视觉居中补偿字距 */
  padding:14px 0;cursor:pointer;
  transition:opacity .15s var(--ease),background .15s var(--ease)}
.gate__submit:hover:not(:disabled){background:var(--ink-soft)}
.gate__submit:disabled{opacity:.4;cursor:not-allowed}
.gate__err{color:var(--alert);margin-top:12px;letter-spacing:.06em;text-transform:none;
  font-family:var(--sans);font-size:12.5px;white-space:pre-wrap}
.gate__err:empty{display:none}

/* 会话信息面板：左会话 · 右认证 —— 面板顶线横贯 100vw（结构线见上） */
.gate__session{display:grid;grid-template-columns:1fr 1.15fr;gap:26px;
  border-top:1px solid var(--line-soft);margin-top:34px;padding-top:16px}
.gate__sesscol{display:flex;flex-direction:column;gap:9px;min-width:0}
.gate__sesskey{font-size:10px;letter-spacing:.14em;color:var(--muted)}
.gate__sessval{font-size:12.5px;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.gate__row{margin-top:48px;padding-top:16px;border-top:1px solid var(--line-soft);
  display:flex;justify-content:space-between;font-size:11.5px;color:var(--muted)}
.gate__row a{color:var(--ink-soft);text-decoration:none}
.gate__row a:hover{color:var(--ink);text-decoration:underline}

/* 矮窗口（笔记本半屏 / 横屏手机）：会话面板整块收起，卡片按「一屏放下」重排 */
@media (max-height:700px){
  .gate__session{display:none}
  .gate__sub{margin-bottom:24px}
  .gate__form{padding:24px 32px 20px}
  .gate__submit{margin-top:24px}
  .gate__row{margin-top:20px}
}

/* 窄屏：面板占满宽度，延伸线保留，装饰收紧 */
@media (max-width:1180px){
  .gate__vrules--l::after,.gate__vrules--r::after{display:none} /* 空间不够时先收掉外侧的点线 */
}
@media (max-width:900px){
  .gate__vrules{display:none} /* 面板贴边后标注线没有立足之地 */
  /* 平板/窄窗（iPad 纵向主区间）：卡片从桌面档 460px 放宽到 520px，
     触屏上输入与按钮的有效宽度更大；再窄由 92vw 兜底。
     手机档（≤560，声明在其后）仍覆盖回 320px */
  .gate__panel{width:min(520px,92vw)}
}
@media (max-width:560px){
  /* 手机：卡片升到屏高的 60%（svh = 扣掉浏览器工具栏的可见视口，老引擎退回 vh），
     由 .gate 的 flex 保持屏内居中。表单在卡内垂直居中：::before/::after 平分
     剩余空间，内容超高时 auto 边距归零、自然顶对齐 —— 不会像
     justify-content:center 那样把上沿裁成不可滚动的死区（横屏短机型会走到） */
  .gate{padding:12px 10px}
  .gate__tag--r,.gate__mark,.gate__ticks,.gate__foot{display:none}
  .gate__panel{width:min(320px,88vw)}
  .gate__card{min-height:60vh;min-height:60svh;display:flex;flex-direction:column}
  .gate__bar{padding:8px 14px;font-size:9.5px}
  .gate__form{flex:1 1 auto;padding:14px 14px 12px}
  .gate__form::before{content:'';display:block;margin-top:auto}
  .gate__form::after{content:'';display:block;margin-bottom:auto}
  .gate__no{margin-bottom:10px;padding-bottom:8px;font-size:9.5px}
  .gate__welcome{margin-bottom:3px;font-size:20px}
  .gate__sub{margin-bottom:16px;font-size:11.5px;line-height:1.45}
  .gate__label{font-size:10.5px}
  /* iOS 聚焦字号 <16px 的输入框会自动放大整页，字号保持 16px，
     靠上下内边距把输入条压矮 */
  .gate__input{padding:12px 0 11px;font-size:16px}
  .gate__show{font-size:10.5px}
  .gate__submit{margin-top:12px;padding:12px 0;font-size:12px}
  .gate__err{margin-top:8px;font-size:11.5px}
  /* 手机上会话面板整块收起：它只是补充信息，却占掉约 120px */
  .gate__session{display:none}
  .gate__row{margin-top:14px;padding-top:14px}
}
/* 触屏档（平板/手机统一 pointer:coarse），置于断点之后以覆盖手机档的紧凑值。
   宽度档位上平板已随桌面排版（xiaji-home 的平板处理同样只是收装饰线），
   真正要单独适配的是触屏三件事：
   ① 输入字号保 16px：iPad Safari 聚焦 <16px 的输入框同样会放大整页，不止手机
   ② 「显示」与「刷新页面」触达面积加到 ~44px（Apple HIG 最小触达目标）
   ③ touch-action:manipulation 去掉双击缩放判定，登录页点按零延迟 */
@media (pointer:coarse){
  .gate__form{touch-action:manipulation}
  .gate__input{font-size:16px}
  .gate__show{font-size:12px;padding:12px 4px 12px 14px}
  .gate__submit{padding:15px 0}
  .gate__row a{display:inline-block;padding:10px 0}
}

/* 按钮：悬停时黑色自左填满 --------------------------------------------- */
.btn{position:relative;display:inline-flex;align-items:center;justify-content:center;height:44px;
  padding:0 26px;border:1px solid var(--line);border-radius:999px;background:var(--paper);
  color:var(--ink);font-size:13.5px;white-space:nowrap;overflow:hidden;cursor:pointer;
  transition:color .45s var(--ease)}
.btn>span{position:relative;z-index:1}
.btn::before{content:'';position:absolute;inset:0;z-index:0;background:var(--ink);
  transform:translateX(-101%);transition:transform .55s var(--ease)}
.btn:hover::before,.btn:focus-visible::before{transform:translateX(0)}
.btn:hover,.btn:focus-visible{color:var(--paper)}
.btn--solid{background:var(--ink);color:var(--paper)}
.btn--solid::before{background:var(--paper)}
.btn--solid:hover,.btn--solid:focus-visible{color:var(--ink)}

/* 首屏数据带 ------------------------------------------------------------ */
.hero{padding:clamp(30px,4.4vw,64px) 0 clamp(24px,3vw,44px)}
.hero__lead{color:var(--muted);padding-bottom:16px;border-bottom:1px solid var(--line)}
.hero__grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(216px,1fr));
  gap:0 clamp(18px,2.4vw,44px);margin-top:clamp(18px,2.6vw,34px)}
.stat{padding:16px 0;border-bottom:1px solid var(--line-soft)}
.stat__k{color:var(--muted);margin-bottom:8px}
.stat__v{font-family:var(--mono);font-size:clamp(19px,2.5vw,29px);font-weight:500;
  letter-spacing:-.01em;line-height:1.15;word-break:break-all}
.stat__x{color:var(--muted);font-size:12px;margin-top:6px}

/* 章节标题 -------------------------------------------------------------- */
.sec{margin:clamp(34px,4.6vw,66px) 0 0}
.sec-head{display:flex;align-items:baseline;gap:16px;padding-bottom:14px;
  border-bottom:1px solid var(--line);margin-bottom:clamp(20px,2.6vw,34px)}
.sec-head__num{color:var(--muted)}
.sec-head__title{font-size:clamp(19px,2vw,26px);font-weight:600;letter-spacing:-.015em;line-height:1.1}
.sec-head__en{margin-left:auto;color:var(--muted);white-space:nowrap}
.sec__grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:clamp(14px,1.8vw,24px)}

/* 面板：1px 描边、无圆角、表头等宽大写 --------------------------------- */
.panel{border:1px solid var(--line);background:var(--paper);display:flex;flex-direction:column}
.panel__hd{display:flex;align-items:center;gap:10px;padding:11px 16px;color:var(--ink);
  border-bottom:1px solid var(--line);background:var(--paper-2)}
.panel__hd em{margin-left:auto;font-style:normal;color:var(--muted)}
.panel__bd{padding:6px 16px 14px}
.row{display:flex;align-items:baseline;justify-content:space-between;gap:16px;
  padding:9px 0;border-bottom:1px solid var(--line-soft)}
.row:last-child{border-bottom:0}
.row__k{color:var(--ink-soft);font-size:13.5px}
.row__v{font-family:var(--mono);font-size:13px;text-align:right;word-break:break-all}
.row__v--muted{color:var(--muted)}
.row--stack{display:block}
.row--stack .row__v{text-align:left;margin-top:4px;color:var(--muted);font-size:11.5px}

/* 状态标记：黑白两色表达，不用红绿 ------------------------------------- */
.chip{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:999px;
  padding:1px 9px;font-family:var(--mono);font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;
  white-space:nowrap}
.chip--ink{background:var(--ink);color:var(--paper)}
.chip--hatch{background-image:repeating-linear-gradient(45deg,var(--ink) 0 1px,transparent 1px 4px)}
.chip--alert{color:var(--alert);border-color:var(--alert)}
.chip--muted{color:var(--muted);border-color:var(--line-soft)}
.srow{font-size:12px}
.ctools{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:4px 0 8px}
.ctools__search{flex:1;min-width:220px}
.ctools__filter{flex:0 0 auto}
.reboot-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;
  flex-wrap:wrap;margin:0 0 14px;padding:10px 12px;border:1px solid var(--alert);
  background:var(--white)}
.reboot-bar__keys{font-size:11px;color:var(--ink);overflow-wrap:anywhere}
.cnav{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 12px}
.cbtn{font-family:var(--mono);font-size:10px;letter-spacing:.06em;cursor:pointer;
  background:var(--white);border:1px solid var(--line-soft);color:var(--muted);
  padding:6px 10px}
.cbtn:hover{color:var(--ink);border-color:var(--line)}
.cbtn.is-on{background:var(--ink);color:var(--paper);border-color:var(--ink)}
.cbtn__off{color:var(--alert);margin-left:5px;font-weight:700}
.cbtn__n{color:var(--muted);margin-left:5px;font-size:9px;letter-spacing:.02em}
.cbtn.is-on .cbtn__n{color:var(--paper-2)}
.sgrp-h{font-size:10px;letter-spacing:.1em;color:var(--muted);
  text-transform:uppercase;padding:8px 0 2px}
.is-locked{opacity:.42;filter:grayscale(1)}
.view--enter{animation:view-in .24s ease-out}
@keyframes view-in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.toast-wrap{position:fixed;right:18px;bottom:calc(16px + env(safe-area-inset-bottom,0px));
  display:flex;flex-direction:column;gap:8px;z-index:99;pointer-events:none}
.toast{font-family:var(--mono);font-size:11px;letter-spacing:.04em;background:var(--ink);
  color:var(--paper);padding:10px 14px;border:1px solid var(--ink);
  box-shadow:4px 4px 0 var(--line);max-width:min(460px,80vw);
  animation:toast-in .2s ease-out;transition:opacity .22s,transform .22s}
.toast--ok{background:var(--ink);color:var(--paper);border-color:var(--ink)}
.toast--err{background:var(--paper);color:var(--alert);border-color:var(--alert)}
.toast--out{opacity:0;transform:translateY(8px)}
.srow--flash{animation:row-flash 1.5s ease-out}
@keyframes row-flash{0%{background:var(--paper-2);box-shadow:inset 0 0 0 2px var(--ink)}
  65%{background:var(--paper-2);box-shadow:inset 0 0 0 2px var(--ink)}
  100%{background:transparent;box-shadow:none}}
.btn--busy{opacity:.5;pointer-events:none}
.modal-mask{position:fixed;inset:0;background:rgba(20,20,20,.38);display:flex;
  align-items:center;justify-content:center;z-index:100}
.modal{background:var(--paper);border:1px solid var(--ink);width:min(560px,92vw);
  max-height:86vh;max-height:86dvh;display:flex;flex-direction:column;box-shadow:8px 8px 0 var(--line)}
.modal__hd{padding:12px 16px;border-bottom:1px solid var(--line);font-size:11px;
  letter-spacing:.08em}
.modal__bd{padding:14px 16px;overflow:auto}
.modal__ft{display:flex;justify-content:flex-end;gap:8px;padding:12px 16px;
  border-top:1px solid var(--line)}
.mfield{margin-bottom:12px}
.mfield__label{display:block;font-size:10px;letter-spacing:.1em;color:var(--muted);
  margin-bottom:4px}
.mfield__input,.mfield__sel{width:100%;font-family:var(--mono);font-size:12px;
  padding:8px 10px;border:1px solid var(--line-soft);background:var(--white);
  color:var(--ink);box-sizing:border-box}
.mfield__hint{color:var(--muted);font-size:11px;margin-top:4px}
.mfield__hint--warn{color:var(--alert)}
.mfield__toggle{margin-top:6px;height:32px;padding:0 14px;font-size:11px}

/* 主动联系：两列参数网格 + 多行输入 ------------------------------------- */
.grid2{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));
  gap:0 18px;align-items:start}
.grid2 .mfield{margin-bottom:10px}
.grid2 .ta{width:100%;font-family:var(--mono);font-size:12px;padding:8px 10px;
  border:1px solid var(--line-soft);background:var(--white);color:var(--ink);
  box-sizing:border-box;resize:vertical}
.grid2 .fld{width:100%;font-family:var(--mono);font-size:12px;padding:8px 10px;
  border:1px solid var(--line-soft);background:var(--white);color:var(--ink);
  box-sizing:border-box}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.hint{color:var(--muted);font-size:12px;line-height:1.7}

/* 进度：8px 描边条 ------------------------------------------------------ */
.bar{position:relative;height:8px;border:1px solid var(--line);margin-top:10px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--ink);transition:width .9s var(--ease)}
.bar.is-over i{background-image:repeating-linear-gradient(45deg,var(--ink) 0 1px,transparent 1px 4px)}

/* 用量趋势折线图：自绘 SVG（不引外部图表库，局域网页面自包含） */
.usagecharts{margin:clamp(20px,2.6vw,32px) 0 0}
.usagecharts__hd{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0 0 10px}
.usagecharts__t{color:var(--muted);font-size:11px;letter-spacing:.12em}
.usagecharts__hd .chartbar{margin:0 0 0 auto}
.usagecharts__grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
  gap:clamp(14px,1.8vw,24px)}
.chartbar{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:0 0 10px}
.chartbar>span{color:var(--muted);font-size:11px}
.chartrange{height:32px;padding:0 12px;border:1px solid var(--line-soft);border-radius:999px;
  background:var(--paper);color:var(--muted);font-family:var(--mono);font-size:10px;
  letter-spacing:.08em;cursor:pointer}
.chartrange.is-on{border-color:var(--line);background:var(--ink);color:var(--paper)}
.spark{display:block;width:100%;height:auto;overflow:visible}
.chartlegend{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:11px;margin:2px 0 0}
.chartlegend span{display:flex;align-items:center;gap:5px}
.chartlegend i{display:inline-block;width:14px;height:2px;background:var(--ink)}

/* 表格：细线、行悬停 ---------------------------------------------------- */
.tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.tbl th{font-family:var(--mono);font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;
  color:var(--muted);font-weight:400;text-align:left;padding:8px 8px 8px 0;border-bottom:1px solid var(--line)}
.tbl td{padding:9px 8px 9px 0;border-bottom:1px solid var(--line-soft);
  font-family:var(--mono);font-size:12px;vertical-align:top}
.tbl tr:last-child td{border-bottom:0}
.tbl tbody tr{transition:background-color .35s var(--ease)}
.tbl tbody tr:hover{background:rgba(17,17,17,.028)}
.tbl .num{text-align:right;white-space:nowrap}
.tbl .kind{font-family:var(--sans);font-size:13px}
/* 表格外层滚动盒（decorateTables 动态包上）：桌面兜住超宽表；
   窄屏 ≤6 列改卡片模式（见 @media 640px），>6 列（.tbl--wide）继续靠它横滚 */
.tbl__wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}

/* 事件流 ---------------------------------------------------------------- */
.ev{color:var(--muted);font-size:11.5px;font-family:var(--mono);
  max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* 错误块 ---------------------------------------------------------------- */
.errs{color:var(--alert);font-family:var(--mono);font-size:11.5px;letter-spacing:.04em;white-space:pre-wrap}
.foot{padding:clamp(26px,3.4vw,48px) 0 clamp(34px,5vw,72px);color:var(--muted);
  border-top:1px solid var(--line);margin-top:clamp(34px,4.6vw,66px)}

@media (max-width:1024px){
  .tabs{flex-wrap:wrap}
  .sec__grid{grid-template-columns:repeat(auto-fit,minmax(280px,1fr))}
}
@media (max-width:640px){
  .hdr__sub{display:none}
  .btn.back-btn{display:inline-flex;margin:0 0 14px;text-decoration:none}
  /* 手机 header 三列要塞下品牌/状态/退出：字号随视口收，品牌名不换行
     （390px 下原来 "YunBot" 被挤成两行、状态与按钮互相顶着） */
  .hdr__in{gap:8px}
  .hdr__brand{gap:8px;flex:0 1 auto}
  .hdr__name{font-size:clamp(11px,3.2vw,12px);letter-spacing:.1em;white-space:nowrap}
  .hdr__right{font-size:clamp(10px,2.9vw,11px);letter-spacing:.02em}
  #logoutBtn{height:44px;padding:0 12px}
  .sec-head__en{display:none}
  .hero__grid{grid-template-columns:1fr 1fr}
  /* 手机：单列 + 堆叠 + 触摸友好 */
  .sec__grid{grid-template-columns:1fr}
  /* 导航：单行横向滚动 + 吸顶（12 个 tab 在 360px 下换行会占掉半屏，
     且换行后的 tab 高度不足 44px 触控目标） */
  .tabs{flex-wrap:nowrap;gap:6px;overflow-x:auto;scroll-snap-type:x proximity;
    -webkit-overflow-scrolling:touch;scrollbar-width:none;position:sticky;
    top:calc(56px + env(safe-area-inset-top,0px));z-index:9;margin:0 0 12px;
    padding:10px 0;background:var(--paper);border-bottom:1px solid var(--line-soft)}
  .tabs::-webkit-scrollbar{display:none}
  /* 右侧还有 tab 没滚到时边缘渐隐提示「可以横滑」；滚到底由 JS 摘掉 tabs--more */
  .tabs--more{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 28px),transparent);
    mask-image:linear-gradient(to right,#000 calc(100% - 28px),transparent)}
  .tab{flex:0 0 auto;min-height:44px;padding:12px 14px;scroll-snap-align:start;text-align:center}
  .row{flex-direction:column;align-items:flex-start;gap:3px}
  .row__v{text-align:left;word-break:break-word}
  .wrow{flex-direction:column;align-items:stretch;gap:10px}
  .srow{display:block}
  /* 设置行重排：标签 + chips 一行、值单独一行（可换行）、操作按钮全宽一行。
     .wrow__side 在这里 display:contents，让它的三个子节点直接落进网格 */
  .wrow--set{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px 10px;align-items:start}
  .wrow--set .wrow__side{display:contents}
  .wrow--set .wk{grid-column:1;min-width:0}
  .wrow--set .wrow__chips{grid-column:2;justify-content:flex-end;flex-wrap:wrap}
  .wrow--set .wrow__val{grid-column:1 / -1;max-width:100%;white-space:normal;overflow:visible;
    text-overflow:clip;overflow-wrap:anywhere}
  .wrow--set .wrow__act{grid-column:1 / -1;flex-direction:column;align-items:stretch;gap:6px}
  .wrow--set .wrow__act .btn{width:100%}
  .wk{width:100%}
  /* 行操作菜单在窄屏贴右展开，按钮全宽；菜单本身不参与行内挤压 */
  .rowacts{width:100%}
  .rowacts__menu{min-width:min(220px,calc(100vw - 40px))}
  /* 触控目标回到 ≥44px（桌面 40px 是给鼠标的密度） */
  .rowacts__toggle{width:44px;min-width:44px;height:44px}
  .rowacts__menu .btn{height:44px}
  .chartrange{min-height:44px;padding:0 14px}
  /* 两张用量图在窄屏改为上下堆叠，各自占满一行 */
  .usagecharts__grid{grid-template-columns:1fr}
  .usagecharts__hd .chartbar{margin-left:0}
  .panel__hd{flex-wrap:wrap;padding:10px 12px}
  /* 全屏弹窗：只有 .modal__bd 滚动，头尾作为 flex 项常驻（等价 sticky，且不与
     overflow 嵌套出兼容问题）；底部按钮全宽 + 安全区内边距 */
  .modal-mask{padding:0;align-items:stretch}
  .modal{width:100%;max-width:100%;height:100%;max-height:100%;border:0;box-shadow:none}
  .modal{height:100dvh;max-height:100dvh}
  .modal__hd{flex:0 0 auto;padding-top:calc(12px + env(safe-area-inset-top,0px))}
  .modal__bd{overflow-y:auto;-webkit-overflow-scrolling:touch;flex:1 1 auto}
  .modal__ft{flex:0 0 auto;flex-direction:column;gap:8px;
    padding-bottom:calc(12px + env(safe-area-inset-bottom,0px))}
  .modal__ft .btn{width:100%}
  /* 16px：iOS Safari 聚焦时会把 <16px 的输入框所在页面整体放大 */
  .inp,.sel,textarea,.mfield__input,.mfield__sel,.grid2 .ta,.grid2 .fld{font-size:16px}
  .mfield__input,.mfield__sel,.inp{width:100%;min-height:44px;box-sizing:border-box}
  /* 表格卡片化：≤6 列的表在窄屏改卡片（首列当标题、其余「标签 : 值」）；
     >6 列（.tbl--wide）不硬塞，继续由 .tbl__wrap 横滚兜底 */
  .tbl:not(.tbl--wide){display:block}
  .tbl:not(.tbl--wide) thead{display:none}
  .tbl:not(.tbl--wide) tbody{display:block}
  .tbl:not(.tbl--wide) tr{display:grid;grid-template-columns:minmax(0,1fr);
    border:1px solid var(--line);background:var(--white);padding:8px 12px;margin:0 0 10px}
  .tbl:not(.tbl--wide) td{display:flex;align-items:baseline;justify-content:space-between;gap:12px;
    padding:5px 0;border-bottom:1px solid var(--paper-2);text-align:right;
    white-space:normal;overflow-wrap:anywhere}
  .tbl:not(.tbl--wide) td:last-child{border-bottom:0}
  .tbl:not(.tbl--wide) td::before{content:attr(data-label);flex:0 0 auto;text-align:left;
    color:var(--muted);font-family:var(--mono);font-size:10px;letter-spacing:.1em;text-transform:uppercase}
  .tbl:not(.tbl--wide) td:first-child{display:block;text-align:left;font-weight:600;
    padding:0 0 6px;margin-bottom:4px;border-bottom:1px solid var(--line)}
  .tbl:not(.tbl--wide) td:first-child::before{content:none}
  .tbl:not(.tbl--wide) td.num{text-align:right;white-space:normal}
  .toast-wrap{left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom,0px));align-items:stretch}
  .toast{max-width:100%}
  .logbar{flex-direction:column;align-items:stretch}
  .logbar .inp,.logbar .sel{width:100%}
  .logbar .btn{width:100%}
  .logpre{font-size:12px}
  .ctools{flex-direction:column;align-items:stretch}
  .ctools__search{flex:none;width:100%;min-width:0}
  .ctools__filter{width:100%}
  .reboot-bar{flex-direction:column;align-items:stretch}
  .reboot-bar .btn{width:100%}
  /* 簇导航同样横滑：20 个簇换行会占满一屏 */
  .cnav{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;
    scroll-snap-type:x proximity}
  .cnav::-webkit-scrollbar{display:none}
  .cbtn{flex:0 0 auto;min-height:44px;scroll-snap-align:start}
  .nebcanvas{height:min(56dvh,480px)}
  /* 星云详情改可折叠底部区：默认收起（只留 44px 折叠条），点一个点或点条展开 */
  .nebsheet{position:sticky;bottom:0;z-index:5;background:var(--paper)}
  .nebsheet__bar{display:flex;align-items:center;justify-content:space-between;gap:10px;
    width:100%;min-height:44px;padding:8px 12px;background:var(--paper-2);
    border:1px solid var(--line);color:var(--ink);cursor:pointer;text-align:left}
  .nebsheet:not(.nebsheet--open) .nebdetail{display:none}
  .nebsheet--open .nebdetail{height:auto;max-height:46dvh;min-height:0;border-top:0}
}
@media (max-width:360px){
  /* 极窄屏（320px）三列仍会互相贴住：状态行让位，页面内「协议端」卡片仍可见在线状态 */
  .hdr__right{display:none}
  #logoutBtn{padding:0 10px}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.001ms!important;transition-duration:.001ms!important}
}
</style>
</head>
<body>

<header class="hdr">
  <div class="wrap hdr__in">
    <div class="hdr__brand">
      <span class="hdr__mark">&#9670;</span>
      <span class="hdr__name">YunBot</span>
      <span class="mono hdr__sub">CONTROL / OVERVIEW · SETTINGS</span>
    </div>
    <div class="hdr__right mono" id="hdrStatus">&mdash;</div>
    <button class="btn" id="logoutBtn" onclick="logout()" hidden><span>退出</span></button>
  </div>
</header>
<div class="hatch"></div>

<!-- 登录门：全屏面板 + 四角准星 + 侧刻度尺 + 延伸线（对位标记语言，版式参照 xiaji-home） -->
<div id="login" class="gate">
  <div class="gate__tag mono">&#9679; YunBot</div>
  <div class="gate__tag gate__tag--r mono">PRIVATE AREA &middot; 内部</div>
  <span class="gate__foot mono">QQ BOT AGENT &middot; CONTROL</span>
  <span class="gate__foot gate__foot--r mono">&#9679; SECURED &middot; TOKEN 认证</span>

  <!-- 四角十字准星 + 屏幕两侧刻度尺 -->
  <i class="gate__mark gate__mark--tl" aria-hidden="true"></i>
  <i class="gate__mark gate__mark--tr" aria-hidden="true"></i>
  <i class="gate__mark gate__mark--bl" aria-hidden="true"></i>
  <i class="gate__mark gate__mark--br" aria-hidden="true"></i>
  <i class="gate__ticks gate__ticks--l" aria-hidden="true"></i>
  <i class="gate__ticks gate__ticks--r" aria-hidden="true"></i>

  <!-- 面板：卡片边框向上下左右延伸至屏幕边缘（线条主题） -->
  <section class="gate__panel">
    <i class="gate__vrules gate__vrules--l" aria-hidden="true"></i>
    <i class="gate__vrules gate__vrules--r" aria-hidden="true"></i>
    <i class="gate__rule gate__rule--t" aria-hidden="true"></i>
    <i class="gate__rule gate__rule--b" aria-hidden="true"></i>
    <i class="gate__rule gate__rule--l" aria-hidden="true"></i>
    <i class="gate__rule gate__rule--r" aria-hidden="true"></i>

    <div class="gate__card">
      <form class="gate__form" onsubmit="return save(event)">
        <header class="gate__bar mono">
          <span>YunBot 总览</span>
          <span>CONTROL &middot; 只读</span>
        </header>

        <div class="gate__no mono">
          <span>01 &middot; AUTH</span>
          <span>TOKEN + 2FA 登录</span>
        </div>

        <h1 class="gate__welcome">欢迎回来</h1>
        <p class="gate__sub">输入访问 token 与 2FA 验证码，进入控制台。登录后本次会话内编辑无需再次验证。</p>

        <div class="gate__labelrow">
          <label class="gate__label mono" for="tok">访问令牌</label>
          <span class="gate__labelen mono">TOKEN</span>
        </div>
        <div class="gate__field" id="gateField" onanimationend="gateErrorEnd()">
          <input id="tok" class="gate__input" type="password" placeholder="输入访问 token"
            autocomplete="off" spellcheck="false" autofocus
            oninput="gateInput()" onkeydown="gateCaps(event)" onkeyup="gateCaps(event)" onblur="gateCapsOff()">
          <button type="button" class="gate__show mono" id="gateShow" onclick="toggleShow()">显示</button>
          <i class="gate__caret" aria-hidden="true"></i>
        </div>
        <p class="gate__caps mono" id="gateCapsWarn" role="status" hidden>&#9888; CAPS LOCK &middot; 大写锁定已开启</p>

        <div class="gate__labelrow" style="margin-top:18px">
          <label class="gate__label mono" for="totp">2FA 验证码</label>
          <span class="gate__labelen mono">2FA</span>
        </div>
        <div class="gate__field">
          <input id="totp" class="gate__input" type="text" inputmode="numeric" maxlength="6"
            placeholder="6 位滚动码" autocomplete="one-time-code" spellcheck="false"
            oninput="gateInput()">
        </div>
        <p class="gate__caps mono">开启写面（AGENT_WEB_WRITE=1）时必填 &middot; 私聊 bot 发「/2fa」获取 &middot; 只读部署可留空</p>
        <div id="lerr" class="gate__err" role="alert"></div>

        <button class="gate__submit" id="gateSubmit" type="submit" disabled>进入控制台</button>

        <!-- 会话信息面板：左会话 · 右认证 —— 纵向贯穿线锚定在面板顶线 -->
        <div class="gate__session">
          <div class="gate__sesscol">
            <span class="gate__sesskey mono">SESSION &middot; 本次会话</span>
            <span class="gate__sessval mono">标签页内存 &middot; 关闭即失效</span>
            <span class="gate__sesskey mono">上次校验</span>
            <span class="gate__sessval mono" id="gateLastCheck">&mdash;</span>
          </div>
          <div class="gate__sesscol">
            <span class="gate__sesskey mono">AUTH &middot; 认证方式</span>
            <span class="gate__sessval mono">登录签发会话 &middot; Bearer 头</span>
            <span class="gate__sesskey mono">2FA</span>
            <span class="gate__sessval mono">仅登录时一次 &middot; 编辑免重复验证</span>
          </div>
        </div>

        <div class="gate__row mono">
          <a href="#" onclick="location.reload();return false">刷新页面</a>
          <span>仅限管理员使用</span>
        </div>
      </form>
    </div>
  </section>
</div>

<main id="app" class="wrap" hidden>
  <div class="tabs mono" role="tablist">
    <button id="tabOverview" class="tab is-on" onclick="setView('overview')">总览</button>
    <button id="tabSettings" class="tab" onclick="setView('settings')">设置</button>
    <button id="tabModel" class="tab" onclick="setView('model')">模型</button>
    <button id="tabTts" class="tab" onclick="setView('tts')">语音</button>
    <button id="tabMcp" class="tab" onclick="setView('mcp')">MCP</button>
    <button id="tabPersona" class="tab" onclick="setView('persona')">人格</button>
    <button id="tabMemory" class="tab" onclick="setView('memory')">记忆</button>
    <button id="tabBackup" class="tab" onclick="setView('backup')">备份</button>
    <button id="tabStats" class="tab" onclick="setView('stats')">群统计</button>
    <button id="tabNudge" class="tab" onclick="setView('nudge')">主动</button>
    <button id="tabCron" class="tab" onclick="setView('cron')">定时</button>
    <button id="tabLogs" class="tab" onclick="setView('logs')">日志</button>
  </div>
  <a id="backBtn" href="#" onclick="setView('overview');return false" class="btn back-btn"><span>&larr; 返回主页</span></a>
  <div id="overviewView">
  <section class="hero">
    <div class="mono hero__lead">LIVE STATUS</div>
    <div class="hero__grid" id="hero"></div>
  </section>
  <div class="hatch"></div>
  <div id="usageCharts" class="usagecharts"></div>
  <div id="sections"></div>
  </div>
  <div id="settingsView" hidden></div>
  <div id="modelView" hidden></div>
  <div id="ttsView" hidden></div>
  <div id="mcpView" hidden></div>
  <div id="personaView" hidden></div>
  <div id="memoryView" hidden><div id="nebOut"></div></div>
  <div id="backupView" hidden></div>
  <div id="statsView" hidden><div id="statsOut"></div></div>
  <div id="nudgeView" hidden><div id="nudgeOut"></div></div>
  <div id="cronView" hidden><div id="cronOut"></div></div>
  <div id="logsView" hidden>
    <div class="logbar">
      <select id="logFile" class="sel" onchange="logReset()"></select>
      <select id="logLevel" class="sel" onchange="logReset()">
        <option value="">全部级别</option>
        <option value="WARNING">WARNING</option>
        <option value="ERROR">ERROR</option>
        <option value="CRITICAL">CRITICAL</option>
        <option value="INFO">INFO</option>
        <option value="DEBUG">DEBUG</option>
      </select>
      <input id="logModule" class="inp mono" placeholder="模块前缀（如 agentcore.llm）" spellcheck="false" onchange="logReset()">
      <input id="logGrep" class="inp mono" placeholder="关键字（原文子串）" spellcheck="false" onchange="logReset()">
      <label class="logauto mono"><input type="checkbox" id="logAuto"> 自动刷新</label>
      <button class="btn" onclick="logReset()"><span>刷新</span></button>
      <button class="btn" onclick="logDownload()"><span>下载</span></button>
    </div>
    <div class="logmeta mono" id="logMeta">&mdash;</div>
    <div id="logOut" class="logpre mono"></div>
  </div>
  <div class="foot mono">总览只读 &middot; 设置写入需显式开启 &middot; 每 5s 刷新 &middot; <span id="ts">&mdash;</span></div>
</main>

<script>
const KEY = "agent_web_token";
function tok() { return sessionStorage.getItem(KEY) || ""; }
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
  if (!t) { gateErr("请输入访问 token。"); gateShake(); return false; }
  gateBusy = true;
  const btn = document.getElementById("gateSubmit");
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "验证中…";
  sessionStorage.removeItem(KEY); // 清旧会话，避免半失效凭证残留
  try {
    // 登录 = token（头）+ 2FA（体）→ 服务端签发会话凭证；之后所有请求
    // 都带它。原始 token 不落 sessionStorage：登录后它就完成了使命。
    const r = await fetch("api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + t },
      body: JSON.stringify({ totp_code: document.getElementById("totp").value.trim() }),
    });
    if (r.status !== 200) {
      const d = await r.json().catch(() => ({ detail: "" }));
      const detail = String((d && d.detail) || "");
      if (r.status === 403) gateErr("来源 IP 不在允许列表内。");
      else if (detail === "invalid token") gateErr("token 不正确。");
      else gateErr(LOGIN_ERRORS[detail] || ("登录失败：" + (detail || r.status)));
      gateShake();
      const codeInp = document.getElementById("totp");
      if (detail === "totp_required" || detail === "totp_invalid") codeInp.focus();
      else document.getElementById("tok").focus();
      return false;
    }
    const d = await r.json();
    sessionStorage.setItem(KEY, d.session);
    await load();
  } finally {
    gateBusy = false;
    btn.disabled = false;
    btn.textContent = label;
    gateInput(); // 与输入框当前内容对齐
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
  setView("overview"); // 从任意标签退出都回到总览，避免再登录时 load 停在日志视图的「不取数」分支
  document.getElementById("login").hidden = false;
  document.getElementById("app").hidden = true;
  document.getElementById("logoutBtn").hidden = true;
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
function setView(v) {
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
  }
  // 当前 tab 滚进可视区（block:'nearest' 不动页面纵向位置，避免吸顶条把页面拽走）
  const hit = tabs.find(t => t[0] === v);
  const onTab = hit ? document.getElementById("tab" + hit[1]) : null;
  if (onTab && onTab.scrollIntoView) onTab.scrollIntoView({ inline: "center", block: "nearest" });
  syncTabsHint();
  if (target) {
    target.classList.remove("view--enter");
    void target.offsetWidth; // 重排以重启动画
    target.classList.add("view--enter");
    setTimeout(() => target.classList.remove("view--enter"), 300);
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
async function load() {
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
  let d;
  try {
    const url = view === "settings" || view === "model" || view === "tts" || view === "mcp" ? "api/settings" : view === "persona" ? "api/personas" : view === "backup" ? "api/backup" : view === "nudge" ? "api/nudge" : view === "cron" ? "api/cron" : view === "logs" ? logUrl() : view === "stats" ? "api/group-stats" : view === "memory" ? "api/memory/nebula" + (nebState.force ? "?refresh=1" : "") : "api/overview";
    nebState.force = false;
    const r = await fetch(url, { headers: { "Authorization": "Bearer " + tok() } });
    if (r.status === 401 || r.status === 403) {
      // 没输过 token 的首访保持安静（401 是常态而非错误）；带 token 被拒才提示
      const had = Boolean(tok());
      document.getElementById("login").hidden = false;
      document.getElementById("app").hidden = true;
      document.getElementById("logoutBtn").hidden = true;
      gateErr(r.status === 403 ? "来源 IP 不在允许列表内。" : (had ? "会话已过期或失效，请重新登录。" : ""));
      return;
    }
    d = await r.json();
  } catch (e) {
    gateErr("请求失败：" + e);
    return;
  }
  document.getElementById("login").hidden = true;
  document.getElementById("app").hidden = false;
  document.getElementById("logoutBtn").hidden = false;
  const when = new Date(d.generated_at * 1000);
  document.getElementById("ts").textContent = when.toLocaleString();
  // 登录页的「上次校验」：成功一次记一次，退出/过期后回到登录页能看到
  document.getElementById("gateLastCheck").textContent = when.toLocaleTimeString();
  if (view === "settings") { renderSettings(d); return; }
  if (view === "model") { renderModelView(d); return; }
  if (view === "tts") { renderTtsView(d); return; }
  if (view === "mcp") { renderMcpView(d); return; }
  if (view === "persona") { renderPersonaView(d); return; }
  if (view === "backup") { renderBackup(d); return; }
  if (view === "logs") { await renderLogs(d); return; }
  if (view === "stats") { statsState.at = Date.now(); renderStats(d); return; }
  if (view === "nudge") { renderNudge(d); return; }
  if (view === "cron") { renderCron(d); return; }
  if (view === "memory") { renderMemory(d); return; }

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
}
/* ---- 设置视图：只读展示当前生效配置；受控写入面板（D2-1）---- */
function mono(s) {
  return '<span class="mono">' + esc(s === null || s === undefined || s === "" ? "—" : s) + "</span>";
}
function boolRow(k, v) {
  if (v === null || v === undefined) return row(k, "—");
  return row(k, v ? chip("开启", "chip--ink") : "关闭");
}
let SETTINGS_INDEX = new Map();
function indexSettings(d) {
  const m = new Map();
  const put = items => (items || []).forEach(it => m.set(it.key, it));
  ((d.settings || {}).groups || []).forEach(g => put(g.items));
  ((d.config || {}).groups || []).forEach(g => put(g.items));
  SETTINGS_INDEX = m;
}
function fmtSetting(it) {
  // 凭据只回「是否已设置」：值永不出后端，页面不显示长度/末位等任何片段
  if (it.secret) return it.is_set ? "••••••" : "（未设置）";
  const v = it.value;
  if (v === null || v === undefined) return it.default ? "（未设置，默认 " + it.default + "）" : "（未设置）";
  if (Array.isArray(v)) return v.length ? v.join(",") : "（空）";
  if (String(v) === "") return it.default ? "（空，默认 " + it.default + "）" : "（空）";
  return String(v);
}
function settingRow(it, cluster) {
  const isGate = cluster && cluster.gate_key === it.key;
  const locked = cluster && !cluster.enabled && !isGate;
  // P4：行状态统一成 可写 / 待重启 / 危险 / 已迁移（一个键可以同时「待重启」+「危险」）。
  // 旧口径的「只读 / SSH」已随 P3 的全量可写取消，危险由 danger 徽标 + 影响说明承担。
  const eff = it.live ? chip("可写", "chip--ink") : chip("待重启", "chip--hatch");
  const danger = it.risk === "danger" ? chip("危险", "chip--alert") : "";
  const ro = it.legacy ? chip("已迁移", "chip--muted") : "";
  const legacyHint = it.legacy
    ? '<span class="row__v--muted" style="font-size:11px">已迁移 → Providers（此处等同改 .env）</span>'
    : "";
  const btn = locked
    ? '<span class="row__v--muted" style="font-size:11px">簇已关闭</span>'
    : '<button type="button" class="btn" data-setting-key="' + esc(it.key) + '"><span>编辑</span></button>';
  const hay = (it.key + " " + (it.label || "") + " " + (it.description || "")).toLowerCase();
  // 危险键的影响说明与确认弹窗同源（后端 _write_warning），行内先给一行，避免"点了才知道"
  const warn = it.warning
    ? '<span class="wrow__warn">' + esc(it.warning) + "</span>"
    : "";
  // wrow--set：窄屏下由 CSS 重排成「标签 + chips / 值 / 按钮」三段（见 @media 640px）
  const rowOpen = locked
    ? '<div class="wrow srow wrow--set is-locked" data-k="'
    : '<div class="wrow srow wrow--set" data-k="';
  return rowOpen + esc(hay) + '">' +
    '<span class="wk"><b>' + esc(it.label || it.key) + '</b> ' +
    '<span style="color:var(--muted)">' + esc(it.key) + '</span>' +
    '<span style="color:var(--muted);font-size:11px">' + esc(it.description || "") + "</span>" +
    warn + "</span>" +
    '<span class="wrow__side">' +
    '<span class="wrow__chips">' + eff + danger + ro + '</span>' +
    '<span class="mono wrow__val">' + esc(fmtSetting(it)) + '</span>' +
    '<span class="wrow__act">' + legacyHint + btn + '</span></span></div>';
}
// 动态键只进转义后的 data 属性，点击统一委托，避免 inline handler 拼接注入。
function bindSettingRowActions(id = "clusterPanel") {
  const box = document.getElementById(id);
  if (!box) return;
  box.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-setting-key]");
    if (!btn || !box.contains(btn)) return;
    editKey(btn.getAttribute("data-setting-key") || "");
  });
}
function toast(msg, kind) {
  let wrap = document.getElementById("toasts");
  if (!wrap) {
    document.body.insertAdjacentHTML("beforeend", '<div id="toasts" class="toast-wrap"></div>');
    wrap = document.getElementById("toasts");
  }
  const el = document.createElement("div");
  el.className = "toast " + (kind === "err" ? "toast--err" : "toast--ok");
  el.textContent = String(msg);
  wrap.appendChild(el);
  setTimeout(() => {
    el.classList.add("toast--out");
    setTimeout(() => el.remove(), 240);
  }, 2800);
}
function flashRow(pid) {
  const el = document.querySelector('[data-pid="' + pid + '"]');
  if (!el) return;
  el.classList.add("srow--flash");
  setTimeout(() => el.classList.remove("srow--flash"), 1600);
}
function setBusy(btn, text) {
  if (!btn) return () => {};
  const html = btn.innerHTML;
  btn.classList.add("btn--busy");
  btn.innerHTML = "<span>" + text + "</span>";
  return () => {
    btn.classList.remove("btn--busy");
    btn.innerHTML = html;
  };
}
async function doPost(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + tok() },
    body: JSON.stringify(body),
  });
  return { status: r.status, data: await r.json().catch(() => ({})) };
}
// 列表行操作收进右侧「⋯」菜单（折叠后不在行内排开）。按钮仍留在同一
// 容器里，data-* 委托与 inline onclick 都不受影响；开关由 bindRowActsMenus
// 统一处理（点外部 / 选中任一项 / ESC 收起）。
function rowActsMenu(buttons) {
  return '<span class="rowacts">' +
    '<button type="button" class="btn rowacts__toggle" data-rowacts-toggle ' +
      'aria-expanded="false" aria-label="更多操作" title="更多操作"><span>⋯</span></button>' +
    '<span class="rowacts__menu">' + buttons + '</span>' +
    "</span>";
}
function closeRowActs() {
  document.querySelectorAll(".rowacts--open").forEach((el) => {
    el.classList.remove("rowacts--open");
    const t = el.querySelector("[data-rowacts-toggle]");
    if (t) t.setAttribute("aria-expanded", "false");
  });
}
// 只认仍在文档里的展开菜单：节点被别处重写掉后 querySelector 自然落空，
// 不会让轮询永久停摆。
function rowActsOpen() {
  return Boolean(document.querySelector(".rowacts--open"));
}
function bindRowActsMenus() {
  document.addEventListener("click", (event) => {
    const toggle = event.target.closest("[data-rowacts-toggle]");
    if (toggle) {
      const acts = toggle.closest(".rowacts");
      if (!acts) return;
      const open = !acts.classList.contains("rowacts--open");
      closeRowActs();
      if (open) {
        acts.classList.add("rowacts--open");
        toggle.setAttribute("aria-expanded", "true");
      }
      return;
    }
    // 点菜单外的任意位置收起；菜单内动作执行后也收起（失败提示留在页面）
    if (!event.target.closest(".rowacts__menu")) closeRowActs();
    else if (event.target.closest(".rowacts__menu button")) closeRowActs();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeRowActs();
  });
}
function providerPanel(d) {
  const l = d.llm || {};
  const ps = l.providers || [];
  const activeId = l.active_id || "";
  const rows = ps.map((p, i) => {
    const cur = p.id === activeId;
    const pid = esc(p.id);
    const meta = esc(p.protocol) + " · " + esc(p.endpoint || "") + " · " + esc(p.model) +
      (p.key_set ? " · key 已设置" : " · 无 key") + (p.enabled ? "" : " · 已停用");
    return '<div class="wrow" data-pid="' + pid + '"><span class="wk"><b>' + esc(p.name) + '</b> ' +
      '<span style="color:var(--muted)">' + pid + '</span>' +
      '<span style="color:var(--muted);font-size:11px">' + meta + '</span></span>' +
      rowActsMenu(
        (cur ? chip("当前", "chip--ink")
          : (p.enabled
            ? '<button type="button" class="btn" data-provider-action="set_active" data-pid="' + pid + '"><span>设为主</span></button>'
            : chip("已停用", "chip--muted"))) +
        '<button type="button" class="btn" data-provider-action="test" data-pid="' + pid + '"><span>测试</span></button>' +
        '<button type="button" class="btn" data-provider-action="edit" data-pid="' + pid + '"><span>编辑</span></button>' +
        (i > 0 ? '<button type="button" class="btn" data-provider-action="move" data-pid="' + pid + '" data-dir="-1"><span>↑</span></button>' : '') +
        (i < ps.length - 1 ? '<button type="button" class="btn" data-provider-action="move" data-pid="' + pid + '" data-dir="1"><span>↓</span></button>' : '') +
        '<button type="button" class="btn btn--danger" data-provider-action="delete" data-pid="' + pid + '"><span>删除</span></button>') +
      "</div>";
  }).join("");
  return '<div class="sgrp-h">LLM Providers（' + ps.length + '）</div>' +
    (rows || '<div class="row row__v--muted">尚未配置 provider</div>') +
    '<div class="wrow"><span class="wk">新增 provider' +
    '<span style="color:var(--muted);font-size:11px">OpenAI / Anthropic；key 只写不回显</span></span>' +
    '<button type="button" class="btn btn--solid" data-provider-action="edit"><span>新增</span></button></div>';
}
// LLM/搜索源共用 modelView 委托；data-pid 已转义，浏览器读回原始 id。
function bindProviderPanelActions() {
  const view = document.getElementById("modelView");
  if (!view) return;
  view.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-provider-action],button[data-search-action]");
    if (!btn || !view.contains(btn)) return;
    const id = btn.getAttribute("data-pid") || "";
    const providerAction = btn.getAttribute("data-provider-action");
    if (providerAction) {
      if (providerAction === "test") providerTest(event, id);
      else if (providerAction === "edit") providerEdit(id);
      else if (providerAction === "move") providerMove(id, Number(btn.getAttribute("data-dir")));
      else if (providerAction === "set_active" || providerAction === "delete") providerAct(event, providerAction, id);
      return;
    }
    const searchAction = btn.getAttribute("data-search-action");
    if (searchAction === "test") searchProviderTest(event, id);
    else if (searchAction === "edit") searchProviderEdit(id);
    else if (searchAction === "move") searchProviderMove(id, Number(btn.getAttribute("data-dir")));
    else if (searchAction === "delete") searchProviderAct(event, searchAction, id);
  });
}
async function providerPost(body) {
  let res = await doPost("api/settings/llm/providers", body);
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return null;
  }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog(
      "确认 " + (res.data.action || "provider") + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(res.data.action || "provider") + "</span>" +
        '<div class="mfield__hint">' + esc(JSON.stringify(pv)) + "</div>" +
        '<div class="mfield__hint">key 不回显</div></div>',
      "确认");
    if (!ok) return null;
    res = await doPost("api/settings/llm/providers", {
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
async function providerTest(ev, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "测试中…");
  const res = await doPost("api/settings/llm/providers", { action: "test", id: id });
  done();
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  toast(res.data.ok ? "连接正常：" + id : res.data.detail, res.data.ok ? "ok" : "err");
}
async function providerAct(ev, action, id) {
  const ps = (lastSettings.llm || {}).providers || [];
  const p = ps.find(x => x.id === id);
  const label = p ? (p.name + " / " + p.model) : id;
  const verb = action === "set_active" ? "切换中…" : action === "delete" ? "删除中…" : "保存中…";
  const done = setBusy(ev && ev.target && ev.target.closest("button"), verb);
  const data = await providerPost({ action: action, id: id });
  done();
  if (!data || !data.ok) return;
  await load();
  if (action === "set_active") {
    toast("已切换主模型 → " + label);
    flashRow(id);
  } else if (action === "delete") {
    toast("已删除 provider：" + id);
  } else {
    toast("已更新 provider：" + id);
  }
}
async function providerMove(id, dir) {
  const ps = (lastSettings.llm || {}).providers || [];
  const ids = ps.map(p => p.id);
  const i = ids.indexOf(id), j = i + dir;
  if (i < 0 || j < 0 || j >= ids.length) return;
  const tmp = ids[i]; ids[i] = ids[j]; ids[j] = tmp;
  const data = await providerPost({ action: "reorder", ids: ids });
  if (data && data.ok) { await load(); toast("已更新 provider 顺序"); }
}
let modalOnSave = null;
let modalResolve = null;
// 被 confirmDialog 暂存的编辑框（DOM 节点摘下存内存，事件与已填值都在）。
// 确认取消/动作失败时原样恢复——「保存前弹确认，取消后表单还在」。
let _stashedModal = null;
// 打开编辑框时的输入快照 + 恢复后的强制脏标记（未保存内容回来了就是脏的）
let _modalSnapshot = "";
let _modalForceDirty = false;
function _removeModal() {
  const m = document.getElementById("modalMask");
  if (m) m.remove();
}
function _collectModalInputs() {
  const m = document.getElementById("modalMask");
  if (!m) return "";
  return JSON.stringify(
    [...m.querySelectorAll("input,select,textarea")].map(el =>
      el.type === "checkbox" || el.type === "radio" ? el.checked : el.value
    )
  );
}
function _snapshotModal() {
  _modalSnapshot = _collectModalInputs();
  _modalForceDirty = false;
}
function _modalDirty() {
  return _modalForceDirty || _collectModalInputs() !== _modalSnapshot;
}
function closeModal() {
  // 关闭当前 modal。若当前是**确认框**且有暂存的编辑框（confirmDialog 打开时
  // 摘下的），恢复它——取消确认 = 回到编辑现场，带着已填的值；若当前是
  // **编辑框**自身（用户取消/保存成功后的收尾），暂存一并丢弃。
  const isConfirm = modalResolve !== null;
  _removeModal();
  modalOnSave = null;
  const r = modalResolve;
  modalResolve = null;
  if (r) r(false);
  if (isConfirm) _restoreStashed();
  else { _stashedModal = null; _modalForceDirty = false; }
}
function _restoreStashed() {
  if (!_stashedModal) return;
  // DOM 节点从内存挂回：事件监听与用户已填的输入值原样保留
  document.body.appendChild(_stashedModal.node);
  modalOnSave = _stashedModal.onSave;
  _bindModalSave();
  _modalForceDirty = true; // 恢复回来的就是「填过还没保存」的内容
  _stashedModal = null;
}
function confirmDialog(title, body, label) {
  // 纯确认对话框（防手滑 + 展示 old/new）：2FA 已前移到登录，写操作本身的
  // 门禁是登录签发的会话凭证 + 后端 challenge 绑定值（防确认框与实际写入
  // 不一致），这里不再收验证码。
  // 若当前开着编辑框：摘下暂存而非销毁——确认取消（closeModal）或失败后
  // 编辑框都会原样回来；确认成功则先恢复、由调用方成功后 closeModal 收尾
  // （用户全程看着自己的编辑在场，不会「莫名消失」）。
  return new Promise(resolve => {
    const editing = document.getElementById("modalMask");
    if (editing && modalOnSave) {
      editing.remove();
      _stashedModal = { node: editing, onSave: modalOnSave };
      modalOnSave = null;
    } else {
      _removeModal();
    }
    modalResolve = resolve;
    document.body.insertAdjacentHTML("beforeend",
      '<div id="modalMask" class="modal-mask"><div class="modal">' +
        '<div class="modal__hd mono">' + esc(title) + "</div>" +
        '<div class="modal__bd">' + body + "</div>" +
        '<div class="modal__ft">' +
          '<button class="btn" onclick="closeModal()"><span>取消</span></button>' +
          '<button class="btn btn--solid" id="modalOk"><span>' + esc(label || "确认") + "</span></button>" +
        "</div></div></div>");
    // modal 语义：只能通过按钮操作。点蒙层不关闭——误触蒙层丢掉已填表单
    // 是实测踩过的坑（2026-10-31 管理员反馈）。
    document.getElementById("modalOk").onclick = () => {
      _removeModal();
      modalOnSave = null;
      const r = modalResolve;
      modalResolve = null;
      _restoreStashed();
      if (r) r(true);
    };
  });
}
function openModal(title, body, onSave) {
  closeModal();
  // 防御：切换编辑框时废弃任何未消费的暂存（正常路径到不了这里还带着
  // stash——mask 全屏遮挡下点不到页面按钮；留着会在恢复时出现双 modalMask）
  _stashedModal = null;
  document.body.insertAdjacentHTML("beforeend",
    '<div id="modalMask" class="modal-mask"><div class="modal">' +
      '<div class="modal__hd mono">' + esc(title) + "</div>" +
      '<div class="modal__bd">' + body + "</div>" +
      '<div class="modal__ft">' +
        // P2：取消单击即关。旧口径是脏状态要点两次「取消」，把误触成本转嫁给
        // 填了一半的用户；防误触改由「点蒙层不关 + ESC 脏检查」承担（确认框的
        // 取消本来就是 closeModal()，两处口径就此统一）。
        '<button class="btn" onclick="closeModal()"><span>取消</span></button>' +
        '<button class="btn btn--solid" id="modalSave"><span>保存</span></button>' +
      "</div></div></div>");
  // 同上：点蒙层不关闭（modal 必须经按钮关闭）
  modalOnSave = onSave;
  _snapshotModal();
  _bindModalSave();
}
function _bindModalSave() {
  const btn = document.getElementById("modalSave");
  if (btn) btn.onclick = async () => {
    if (modalOnSave) await modalOnSave();
  };
}
function field(label, html, hint) {
  return '<div class="mfield"><span class="mfield__label">' + esc(label) + "</span>" + html +
    (hint ? '<div class="mfield__hint">' + esc(hint) + "</div>" : "") + "</div>";
}
function providerEdit(id) {
  const ps = (lastSettings.llm || {}).providers || [];
  const p = ps.find(x => x.id === id) ||
    { name: "", protocol: "openai", endpoint: "", model: "", enabled: true, key_set: false, temperature: null, max_tokens: null };
  const sel = (v, want) => (v === want ? " selected" : "");
  const body =
    field("展示名", '<input id="pvName" class="mfield__input" value="' + esc(p.name) + '">') +
    field("协议",
      '<select id="pvProtocol" class="mfield__sel">' +
        '<option value="openai"' + sel(p.protocol, "openai") + ">OpenAI 兼容（/chat/completions）</option>" +
        '<option value="anthropic"' + sel(p.protocol, "anthropic") + ">Anthropic Messages（/v1/messages）</option>" +
      "</select>") +
    field("端点", '<input id="pvEndpoint" class="mfield__input" value="' + esc(p.endpoint || "") + '" placeholder="https://api.stepfun.com/v1">') +
    field("模型名", '<input id="pvModel" class="mfield__input" value="' + esc(p.model) + '">') +
    field("API key",
      '<input id="pvKey" class="mfield__input" type="password" value="" placeholder="' +
        (p.key_set ? "已设置；留空 = 保持不变" : "只写不回显") + '">') +
    field("启用",
      '<select id="pvEnabled" class="mfield__sel">' +
        '<option value="1"' + (p.enabled ? " selected" : "") + ">启用</option>" +
        '<option value="0"' + (!p.enabled ? " selected" : "") + ">停用</option>" +
      "</select>") +
    field("温度（可选）", '<input id="pvTemp" class="mfield__input" value="' + esc(p.temperature == null ? "" : p.temperature) + '" placeholder="留空 = 使用全局默认">') +
    field("max_tokens（可选）", '<input id="pvMaxTokens" class="mfield__input" value="' + esc(p.max_tokens == null ? "" : p.max_tokens) + '" placeholder="留空 = 使用全局默认">');
  openModal(id ? "编辑 Provider · " + p.name : "新增 Provider", body, async () => {
    const name = document.getElementById("pvName").value.trim();
    const protocol = document.getElementById("pvProtocol").value;
    const endpoint = document.getElementById("pvEndpoint").value.trim();
    const model = document.getElementById("pvModel").value.trim();
    const key = document.getElementById("pvKey").value;
    const enabled = document.getElementById("pvEnabled").value === "1";
    const temp = document.getElementById("pvTemp").value.trim();
    const maxTokens = document.getElementById("pvMaxTokens").value.trim();
    if (!name || !endpoint || !model) { toast("展示名 / 端点 / 模型名不能为空", "err"); return; }
    const provider = { name: name, protocol: protocol, endpoint: endpoint, model: model, enabled: enabled };
    if (id) provider.id = id;
    if (key) provider.api_key = key;
    if (temp !== "") provider.temperature = temp;
    if (maxTokens !== "") provider.max_tokens = maxTokens;
    const data = await providerPost({ action: "save", provider: provider });
    if (data && data.ok) {
      closeModal();
      await load();
      toast("已保存 provider：" + name);
    }
  });
}
// M3 Embedding 编辑：modal 表单（挂 body 下，不受 5s 轮询清空）。端点/key 是
// 凭据，用密码框只写不回显（留空=保持不变）；保存时逐个走 writeSetting
// （单键 + 两段确认），未改动的非凭据项跳过以减少确认次数。
function embeddingEdit() {
  const emb = ((lastSettings.model_config || {}).embedding) || {};
  const body =
    field("模型名", '<input id="emModel" class="mfield__input" value="' + esc(emb.model || "") + '" placeholder="text-embedding-3-small">') +
    field("维度", '<input id="emDim" class="mfield__input" value="' + esc(emb.dim || "") + '" placeholder="2048">') +
    field("端点", '<input id="emEndpoint" class="mfield__input" type="password" value="" placeholder="' +
      (emb.endpoint_set ? "已设置；留空 = 保持不变" : "https://...（留空走本地 hash 降级）") + '">') +
    field("API Key", '<input id="emKey" class="mfield__input" type="password" value="" placeholder="' +
      (emb.key_set ? "已设置；留空 = 保持不变" : "只写不回显") + '">');
  openModal("编辑 Embedding 配置", body, async () => {
    const model = document.getElementById("emModel").value.trim();
    const dim = document.getElementById("emDim").value.trim();
    const endpoint = document.getElementById("emEndpoint").value.trim();
    const key = document.getElementById("emKey").value.trim();
    // 不提前关框：每个 writeSetting 的确认框会暂存编辑框，任一确认取消都
    // 带原值恢复；全部写成功才在此收尾（旧实现先关框，取消一处就全丢）。
    // 取消任一键即中止剩余（框已带着原值回来，改完可整单重试）
    if (model && model !== (emb.model || "")) { if (!await writeSetting("EMBEDDING_MODEL", model)) return; }
    if (dim && dim !== (emb.dim || "")) { if (!await writeSetting("EMBEDDING_DIM", dim)) return; }
    if (endpoint) { if (!await writeSetting("EMBEDDING_BASE_URL", endpoint)) return; }
    if (key) { if (!await writeSetting("EMBEDDING_API_KEY", key)) return; }
    closeModal();
  });
}
// M4 搜索源 CRUD：多源按顺序 fallback。照搬 provider* 但无 set_active（顺序即
// 优先级），格式下拉动态渲染（数据源 = 后端 model_config.search.formats，
// 即 search_providers.FORMATS 注册表——加格式只改后端）。key 密码框只写不回显。
function searchProviderPanel(d) {
  const s = ((d.model_config || {}).search) || {};
  const ps = s.providers || [];
  const fmtNames = (s.formats || []).map(f => f.value).join(" / ");
  const degraded = s.degraded
    ? '<div class="row" style="color:var(--warn)">search-providers.json 损坏：运行态已回落 ' +
      'env 单源（SEARCH_API_KEY）。请修复或删除该文件后重载。</div>'
    : "";
  const rows = ps.map((p, i) => {
    const pid = esc(p.id);
    const meta = esc(p.format) + " · " + (p.endpoint ? esc(p.endpoint) : "默认端点") +
      (p.key_set ? " · key 已设置" : " · 无 key") + (p.enabled ? "" : " · 已停用");
    return '<div class="wrow" data-pid="' + pid + '"><span class="wk"><b>' + esc(p.name) + '</b> ' +
      '<span style="color:var(--muted)">' + pid + '</span>' +
      '<span style="color:var(--muted);font-size:11px">' + meta + '</span></span>' +
      rowActsMenu(
        (p.enabled ? "" : chip("已停用", "chip--muted")) +
        '<button type="button" class="btn" data-search-action="test" data-pid="' + pid + '"><span>测试</span></button>' +
        '<button type="button" class="btn" data-search-action="edit" data-pid="' + pid + '"><span>编辑</span></button>' +
        (i > 0 ? '<button type="button" class="btn" data-search-action="move" data-pid="' + pid + '" data-dir="-1"><span>↑</span></button>' : '') +
        (i < ps.length - 1 ? '<button type="button" class="btn" data-search-action="move" data-pid="' + pid + '" data-dir="1"><span>↓</span></button>' : '') +
        '<button type="button" class="btn btn--danger" data-search-action="delete" data-pid="' + pid + '"><span>删除</span></button>') +
      "</div>";
  }).join("");
  return '<div class="sgrp-h">搜索源（' + ps.length + '，按顺序 fallback）</div>' +
    degraded +
    (rows || '<div class="row row__v--muted">尚未配置搜索源</div>') +
    '<div class="wrow"><span class="wk">新增搜索源' +
    '<span style="color:var(--muted);font-size:11px">' + esc(fmtNames) + '；key 只写不回显</span></span>' +
    '<button type="button" class="btn btn--solid" data-search-action="edit"><span>新增</span></button></div>';
}
async function searchProviderPost(body) {
  let res = await doPost("api/settings/search/providers", body);
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return null;
  }
  if (res.data.need_confirm) {
    const pv = res.data.preview || {};
    const ok = await confirmDialog(
      "确认 " + (res.data.action || "搜索源") + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(res.data.action || "搜索源") + "</span>" +
        '<div class="mfield__hint">' + esc(JSON.stringify(pv)) + "</div>" +
        '<div class="mfield__hint">key 不回显</div></div>',
      "确认");
    if (!ok) return null;
    res = await doPost("api/settings/search/providers", {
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
async function searchProviderTest(ev, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "测试中…");
  const res = await doPost("api/settings/search/providers", { action: "test", id: id });
  done();
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  toast(res.data.ok ? "连接正常：" + id : res.data.detail, res.data.ok ? "ok" : "err");
}
async function searchProviderAct(ev, action, id) {
  const ps = ((lastSettings.model_config || {}).search || {}).providers || [];
  const p = ps.find(x => x.id === id);
  const label = p ? (p.name + " / " + p.format) : id;
  const done = setBusy(ev && ev.target && ev.target.closest("button"), action === "delete" ? "删除中…" : "保存中…");
  const data = await searchProviderPost({ action: action, id: id });
  done();
  if (data && data.ok) {
    await load();
    flashRow(id);
    toast(action === "delete" ? "已删除搜索源：" + label : "已更新搜索源：" + label);
  }
}
async function searchProviderMove(id, dir) {
  const ps = ((lastSettings.model_config || {}).search || {}).providers || [];
  const idx = ps.findIndex(x => x.id === id);
  const j = idx + dir;
  if (idx < 0 || j < 0 || j >= ps.length) return;
  const ids = ps.map(x => x.id);
  [ids[idx], ids[j]] = [ids[j], ids[idx]];
  const data = await searchProviderPost({ action: "reorder", ids: ids });
  if (data && data.ok) { await load(); toast("已更新搜索源顺序"); }
}
function searchProviderEdit(id) {
  const s = ((lastSettings.model_config || {}).search) || {};
  const ps = s.providers || [];
  const p = ps.find(x => x.id === id) ||
    { name: "", format: "bocha", endpoint: "", key_set: false, enabled: true };
  const sel = (v, want) => (v === want ? " selected" : "");
  // 格式下拉数据源 = model_config.search.formats（后端 FORMATS 注册表）；异常
  // 缺失时回落「仅当前值」保证编辑弹窗可用
  const formats = (s.formats && s.formats.length)
    ? s.formats
    : [{ value: p.format, label: p.format }];
  const fmtOptions = formats.map(f =>
    '<option value="' + esc(f.value) + '"' + sel(p.format, f.value) + ">" +
    esc(f.label || f.value) + "</option>").join("");
  const body =
    field("展示名", '<input id="spName" class="mfield__input" value="' + esc(p.name) + '">') +
    field("格式",
      '<select id="spFormat" class="mfield__sel">' + fmtOptions + "</select>") +
    field("端点（可选）", '<input id="spEndpoint" class="mfield__input" value="' + esc(p.endpoint || "") + '" placeholder="留空用格式默认端点">') +
    field("API key",
      '<input id="spKey" class="mfield__input" type="password" value="" placeholder="' +
        (p.key_set ? "已设置；留空 = 保持不变" : "只写不回显") + '">') +
    field("启用",
      '<select id="spEnabled" class="mfield__sel">' +
        '<option value="1"' + (p.enabled ? " selected" : "") + ">启用</option>" +
        '<option value="0"' + (!p.enabled ? " selected" : "") + ">停用</option>" +
      "</select>");
  openModal(id ? "编辑搜索源 · " + p.name : "新增搜索源", body, async () => {
    const name = document.getElementById("spName").value.trim();
    const format = document.getElementById("spFormat").value;
    const endpoint = document.getElementById("spEndpoint").value.trim();
    const key = document.getElementById("spKey").value;
    const enabled = document.getElementById("spEnabled").value === "1";
    if (!name) { toast("展示名不能为空", "err"); return; }
    const provider = { name: name, format: format, endpoint: endpoint, enabled: enabled };
    if (id) provider.id = id;
    if (key) provider.api_key = key;
    const data = await searchProviderPost({ action: "save", provider: provider });
    if (data && data.ok) {
      closeModal();
      await load();
      toast("已保存搜索源：" + name);
    }
  });
}
function clusterBody(c, fromSettings = false) {
  const gate = c.gate_key ? c.items.find(it => it.key === c.gate_key) : null;
  const rest = c.items.filter(it => !gate || it.key !== gate.key);
  const groups = new Map();
  rest.forEach(it => {
    const g = it.group || "其他";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(it);
  });
  if (fromSettings && c.id === "tts") {
    return '<div class="wrow" style="border-bottom:none"><span class="wk">语音合成配置' +
      '<span style="color:var(--muted);font-size:11px">已移至顶层「语音」标签（数据与接口同源）</span></span>' +
      '<button class="btn" onclick="setView(\'tts\')"><span>前往语音</span></button></div>';
  }
  let html = (c.id === "llm"
    ? '<div class="wrow" style="border-bottom:none"><span class="wk">LLM Provider 管理' +
      '<span style="color:var(--muted);font-size:11px">已移至顶层「模型」标签（数据与接口同源）</span></span>' +
      '<button class="btn" onclick="setView(\'model\')"><span>前往模型</span></button></div>'
    : "") +
    (gate ? settingRow(gate, c) : "");
  groups.forEach((items, name) => {
    html += '<div class="sgrp-h">' + esc(name) + "</div>" +
      items.map(it => settingRow(it, c)).join("");
  });
  return html;
}
let CLUSTERS = [];
let currentCluster = "llm";
let clusterSearch = "";
// P4：「仅看已设置 / 未设置」过滤（"" / "set" / "unset"），与搜索词叠加
let clusterFilter = "";
function itemHay(it) {
  return (it.key + " " + (it.label || "") + " " + (it.description || "")).toLowerCase();
}
function itemPassSet(it) {
  if (clusterFilter === "set") return !!it.is_set;
  if (clusterFilter === "unset") return !it.is_set;
  return true;
}
function renderClusterNav() {
  const nav = document.getElementById("clusterNav");
  if (!nav) return;
  nav.innerHTML = CLUSTERS.map(c => {
    const on = c.id === currentCluster;
    const open = on ? '<button class="cbtn is-on"' : '<button class="cbtn"';
    const off = c.gate_key && c.gate_value === false
      ? '<span class="cbtn__off">关</span>' : "";
    // 可写 N / 危险 M：簇内计数直接放在按钮上，扫一眼就知道哪一簇危险键多
    const cnt = '<span class="cbtn__n">' + num(c.writable) + "/" + num(c.danger || 0) + "</span>";
    return open + ' onclick="selectCluster(\'' + c.id + '\')">' +
      esc(c.title) + off + cnt + "</button>";
  }).join("");
}
function renderClusterPanel() {
  const box = document.getElementById("clusterPanel");
  if (!box) return;
  if (clusterSearch || clusterFilter) {
    const q = clusterSearch.toLowerCase();
    const hits = [];
    CLUSTERS.forEach(c => {
      const clusterHit = (c.title + " " + (c.description || "")).toLowerCase().includes(q);
      c.items.forEach(it => {
        if ((clusterHit || itemHay(it).includes(q)) && itemPassSet(it)) hits.push([it, c]);
      });
    });
    const byCluster = new Map();
    hits.forEach(([it, c]) => {
      if (!byCluster.has(c.id)) byCluster.set(c.id, { c: c, items: [] });
      byCluster.get(c.id).items.push(it);
    });
    const head = (clusterSearch ? "搜索结果" : "已设置过滤") +
      (clusterFilter === "set" ? " · 仅已设置" : clusterFilter === "unset" ? " · 仅未设置" : "");
    box.innerHTML = panel(head, num(hits.length) + " 项", hits.length
      ? Array.from(byCluster.values()).map(({ c, items }) =>
          '<div class="sgrp-h">' + esc(c.title) + "（" + items.length + "）</div>" +
          items.map(it => settingRow(it, c)).join("")
        ).join("")
      : '<div class="row row__v--muted">没有匹配的设置项（可试键名或说明）。</div>');
    return;
  }
  const c = CLUSTERS.find(x => x.id === currentCluster) || CLUSTERS[0];
  if (!c) { box.innerHTML = ""; return; }
  const meta = num(c.total) + " 项 · 可写 " + num(c.writable) + " 项 · 危险 " + num(c.danger || 0) + " 项" +
    (c.gate_key ? (c.enabled ? " · 已开启" : " · 簇已关闭") : "");
  box.innerHTML = panel(c.title, meta, clusterBody(c, true));
}
function selectCluster(id) {
  currentCluster = id;
  clusterSearch = "";
  clusterFilter = "";
  const inp = document.getElementById("settingSearch");
  if (inp) inp.value = "";
  const sel = document.getElementById("settingFilter");
  if (sel) sel.value = "";
  renderClusterNav();
  renderClusterPanel();
}
function initClusters(d) {
  CLUSTERS = d.clusters || [];
  if (!CLUSTERS.find(c => c.id === currentCluster)) {
    currentCluster = (CLUSTERS[0] || {}).id || "";
  }
  const inp = document.getElementById("settingSearch");
  if (inp && inp.value !== clusterSearch) inp.value = clusterSearch;
  const sel = document.getElementById("settingFilter");
  if (sel && sel.value !== clusterFilter) sel.value = clusterFilter;
  renderClusterNav();
  renderClusterPanel();
}
function filterSettings(q) {
  clusterSearch = (q || "").trim();
  renderClusterPanel();
}
function setSettingFilter(v) {
  clusterFilter = v || "";
  renderClusterPanel();
}
function settingEditor(it) {
  const raw = (it.value === null || it.value === undefined) ? "" : String(it.value);
  // 未设置时预选默认值：否则下拉会落到第一项（例如温度默认 0.7 会显示成 0）
  const cur = raw !== "" ? raw : String(it.default == null ? "" : it.default);
  if (it.secret) {
    // 凭据永不回显：输入框留空 = 不修改现有值；看不清自己敲了什么用「显示」
    return '<input id="modalValue" type="password" class="mfield__input" value="" ' +
      'placeholder="留空表示不修改" autocomplete="new-password">' +
      '<button type="button" class="btn mfield__toggle" id="modalSecretToggle">显示</button>';
  }
  if (it.kind === "bool") {
    const on = !["0", "false", "no", "off", ""].includes(cur.trim().toLowerCase());
    return '<select id="modalValue" class="mfield__sel">' +
      '<option value="true"' + (on ? " selected" : "") + ">开</option>" +
      '<option value="false"' + (!on ? " selected" : "") + ">关</option>" +
      "</select>";
  }
  if (it.options && it.options.length) {
    const opts = it.options.slice();
    if (cur && !opts.includes(cur)) opts.push(cur);
    return '<select id="modalValue" class="mfield__sel" onchange="toggleCustom(this)">' +
      opts.map(o => '<option value="' + esc(o) + '"' + (o === cur ? " selected" : "") + ">" + esc(o) + "</option>").join("") +
      '<option value="__custom">自定义…</option></select>' +
      '<input id="modalCustom" class="mfield__input" style="margin-top:6px;display:none" value="' + esc(cur) + '">';
  }
  return '<input id="modalValue" class="mfield__input" value="' + esc(cur) + '">';
}
function toggleCustom(sel) {
  const inp = document.getElementById("modalCustom");
  if (!inp) return;
  inp.style.display = sel.value === "__custom" ? "" : "none";
  if (sel.value === "__custom") inp.focus();
}
function toggleSecret() {
  const el = document.getElementById("modalValue");
  if (!el) return;
  const show = el.type === "password";
  el.type = show ? "text" : "password";
  const b = document.getElementById("modalSecretToggle");
  if (b) b.textContent = show ? "隐藏" : "显示";
}
function readSettingValue() {
  const el = document.getElementById("modalValue");
  let v = el ? el.value : "";
  if (v === "__custom") {
    const c = document.getElementById("modalCustom");
    v = c ? c.value : "";
  }
  return v;
}
// P4：本次会话写过、但要重启才生效的键；设置页顶部据此显示「待重启」提示条。
// 存页面内存而不是后端——它描述的是"这个浏览器会话里我改过什么"，重启后页面重载自然清空。
const PENDING_BOOT = new Set();
async function writeSetting(key, value, rev, opts) {
  // P5 乐观锁：rev 是打开设置页时看到的版本号，写入时带回；
  // 被别人改过就 409，避免后写静默覆盖前写。
  const clear = !!(opts && opts.clear);
  const lock = rev ? { base_rev: rev } : {};
  const extra = clear ? { clear: true } : {};
  let res = await doPost("api/settings/write", { key: key, value: value, ...extra, ...lock });
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return false;
  }
  if (res.data.need_confirm) {
    const tail = res.data.effective === "live" ? "保存后立即生效。" : "保存后需重启才生效。";
    // 凭据的旧值/新值一律不显示（后端只回掩码），只说明动作本身
    const change = res.data.secret
      ? (res.data.clear ? "将清除 " + key + " 的现有值。" : "将覆盖 " + key + " 的现有值。")
      : esc(String(res.data.old ?? "（未设置）")) + " → " + esc(String(res.data.new));
    const warn = res.data.warning
      ? '<div class="mfield__hint mfield__hint--warn">' + esc(res.data.warning) + "</div>"
      : "";
    const ok = await confirmDialog("确认写入",
      '<div class="mfield"><span class="mfield__label">' + esc(key) + "</span>" +
        '<div class="mfield__hint">' + change + "</div>" +
        '<div class="mfield__hint">' + esc(tail) + "</div>" + warn + "</div>",
      "确认写入");
    if (!ok) return false;
    res = await doPost("api/settings/write", {
      key: key, value: value, base_rev: rev || "", ...extra,
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
    });
  }
  if (res.status === 409 && res.data.detail === "stale_revision") {
    toast("这个设置项已被别人改过，已刷新为最新值，请重新编辑", "err");
    load();
    return false;
  }
  if (res.status === 200 && res.data.ok) {
    if (res.data.effective === "boot") PENDING_BOOT.add(key);
    toast((res.data.effective === "live" ? "已生效：" : "已保存（重启后生效）：") + key);
    load();
    return true;
  }
  toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
  return false;
}
function editKey(key) {
  const it = SETTINGS_INDEX.get(key);
  if (!it) { toast("未知设置项：" + key, "err"); return; }
  const body =
    field(it.label || it.key,
      '<div class="mfield__hint"><span class="mono">' + esc(it.key) + "</span> · " +
        (it.live ? "即时生效" : "重启生效") + " · 默认 " + esc(it.default || "—") + "</div>" +
      (it.description ? '<div class="mfield__hint">' + esc(it.description) + "</div>" : "") +
      (it.warning ? '<div class="mfield__hint mfield__hint--warn">' + esc(it.warning) + "</div>" : ""),
      "") +
    field("值", settingEditor(it)) +
    (it.can_clear
      ? '<div class="mfield">' +
        '<button type="button" class="btn mfield__toggle" id="modalClearBtn">清除此值</button>' +
        '<div class="mfield__hint">把该键写成空字符串（等同删掉这一行）。</div></div>'
      : "");
  openModal("修改 · " + (it.label || it.key), body, async () => {
    const v = readSettingValue();
    if (v === "" && it.secret) {
      // 凭据留空 = 不修改（值不回显，用户没法"确认原值"），直接收起不写
      closeModal();
      toast("未修改：" + key + "（留空表示不修改现有值）");
      return;
    }
    if (v === "" && !it.can_clear) { toast("值不能为空", "err"); return; }
    // 不先关编辑表单：writeSetting 里的 confirmDialog 会把它暂存，取消确认
    // 自动带原值恢复（旧实现这里关掉，确认一取消填的值就全没了）
    await writeSetting(key, v, it.rev);
  });
  const tb = document.getElementById("modalSecretToggle");
  if (tb) tb.onclick = toggleSecret;
  const cb = document.getElementById("modalClearBtn");
  if (cb) cb.onclick = async () => {
    const ok = await confirmDialog("清除此值？",
      '<div class="mfield"><span class="mfield__label">' + esc(key) + "</span>" +
      '<div class="mfield__hint">将把该键写成空字符串（等同未设置）。</div></div>',
      "清除");
    if (!ok) return;
    const done = await writeSetting(key, "", it.rev, { clear: true });
    if (done) closeModal();
  };
}
async function rebootBot() {
  // 原生 confirm 换页内 confirmDialog（弹窗口径统一：2026-10-31 起所有
  // 确认走同一 modal，不用浏览器原生框——样式/行为与页面其余部分割裂）
  const ok = await confirmDialog("确认重启 bot？",
    '<div class="mfield"><div class="mfield__hint">会先保存状态（防抖 flush + 归档），重启期间无法应答。</div></div>',
    "继续");
  if (!ok) return;
  let res = await doPost("api/reboot", { reason: "web-ui" });
  if (res.status !== 200) {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
    return;
  }
  if (res.data.need_confirm) {
    const ok = await confirmDialog("确认：立即重启",
      '<div class="mfield"><div class="mfield__hint">方式：' + esc(res.data.strategy) + "</div>" +
        '<div class="mfield__hint">恢复时间取决于看门狗（通常几秒）。</div></div>',
      "立即重启");
    if (!ok) return;
    res = await doPost("api/reboot", {
      confirm_token: res.data.confirm_token,
      confirm_nonce: res.data.confirm_nonce,
      reason: "web-ui",
    });
  }
  if (res.status === 200 && res.data.ok) {
    toast("重启指令已接受（" + res.data.strategy + "），页面将在数秒内断开……");
  } else {
    toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err");
  }
}
// 「模型」标签：LLM provider 管理面板。数据与接口和设置页完全同源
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
          '<button class="btn" onclick="embeddingEdit()"><span>编辑</span></button></div>') +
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
    return '<div class="wrow" data-mid="' + pid + '"><span class="wk"><b>' + esc(p.name) + '</b> ' +
      '<span style="color:var(--muted)">' + pid + '</span> ' + state +
      '<span style="color:var(--muted);font-size:11px">' + meta + '</span></span>' +
      rowActsMenu(
        '<button type="button" class="btn" data-mcp-action="test" data-mid="' + pid + '"><span>测试</span></button>' +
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
    const ok = await confirmDialog(
      "确认 " + (res.data.action || "MCP 配置") + "？",
      '<div class="mfield"><span class="mfield__label">' + esc(res.data.action || "MCP 配置") + "</span>" +
        '<div class="mfield__hint">' + esc(JSON.stringify(pv)) + "</div>" +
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
async function mcpTest(ev, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "测试中…");
  const res = await doPost("api/settings/mcp/servers", { action: "test", id: id, allow_stdio_test: true });
  done();
  if (res.status !== 200) { toast("失败：" + (res.data.detail || JSON.stringify(res.data)), "err"); return; }
  toast(res.data.ok ? res.data.detail : (res.data.detail || "连接失败"), res.data.ok ? "ok" : "err");
}
async function mcpAct(ev, action, id) {
  const done = setBusy(ev && ev.target && ev.target.closest("button"), "删除中…");
  const data = await mcpPost({ action: action, id: id });
  done();
  if (!data || !data.ok) return;
  await load();
  toast("已删除 MCP server：" + id + "（重启后生效）");
}
function mcpEdit(id) {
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
    field("stdio args（每行一个）", '<textarea id="mvArgs" class="mfield__input" rows="3">' + esc((p.args || []).join("\n")) + "</textarea>") +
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
    const server = {
      id: document.getElementById("mvId").value.trim(),
      name: document.getElementById("mvName").value.trim(),
      transport: document.getElementById("mvTransport").value,
      endpoint: document.getElementById("mvEndpoint").value.trim(),
      command: document.getElementById("mvCommand").value.trim(),
      args: document.getElementById("mvArgs").value.split("\n").map(x => x.trim()).filter(Boolean),
      cwd: document.getElementById("mvCwd").value.trim(),
      allowed_roots: document.getElementById("mvRoots").value.split("\n").map(x => x.trim()).filter(Boolean),
      connect_timeout: Number(document.getElementById("mvConnect").value),
      read_timeout: Number(document.getElementById("mvRead").value),
      reconnect_initial: Number(document.getElementById("mvBackoff").value),
      reconnect_max: Number(document.getElementById("mvBackoffMax").value),
      sampling_enabled: document.getElementById("mvSampling").checked,
      elicitation_enabled: document.getElementById("mvElicitation").checked,
      enabled: document.getElementById("mvEnabled").checked,
    };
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
    const payload = { action: "save", server: server };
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
async function personaFillFromFile(input) {
  const f = input.files && input.files[0];
  if (!f) return;
  const text = await f.text();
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
    html += '<section class="sec">' + secHead("S3", "全部设置", "WRITE") +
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
/* ---- 记忆星云 ----------------------------------------------------------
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

function logUrl() { return "api/logs?" + logParams(); }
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
// ---------- 主动联系（nudge） ----------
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
    '<button class="btn" data-id="' + esc(j.id) + '" onclick="cronRun(this.dataset.id)"><span>试跑</span></button>' +
    '<button class="btn" data-id="' + esc(j.id) + '" onclick="openCronForm(this.dataset.id)"><span>编辑</span></button>' +
    '<button class="btn" data-id="' + esc(j.id) + '" onclick="cronDelete(\'agent_turn\',this.dataset.id)"><span>删除</span></button>' +
    "</div>";
}

function cronRemRow(r) {
  const next = r.next_run ? new Date(r.next_run * 1000).toLocaleString() : "—";
  return '<div class="row"><span class="row__k">' + esc(r.message || "提醒") + "</span>" +
    '<span class="row__v"><span class="mono">' + esc(r.kind === "cron" ? r.cron : "一次性") +
    "</span> · " + esc(r.target) + " · 下次 " + esc(next) + "</span></div>" +
    '<div class="cnav" style="margin:-6px 0 12px">' +
    '<button class="btn" data-id="' + esc(r.id) + '" onclick="openCronForm(this.dataset.id)"><span>编辑</span></button>' +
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

function openCronForm(id) {
  const d = lastCron || {};
  const owner = d.default_owner || "";
  let f = {
    id: "", kind: "agent_turn", name: "", freq: "daily", time: "09:00",
    date: "", weekdays: [0, 1, 2, 3, 4], day: 1, cron: "", message: "",
    target: "private:" + owner, targets: ["private:" + owner], trusted: false, owner: owner,
    enabled: true, delete_after_run: false,
  };
  if (id) {
    let hit = (d.jobs || []).find(x => x.id === id);
    if (hit) {
      f = {
        ...f, id: hit.id, kind: "agent_turn", name: hit.name, freq: "custom",
        cron: hit.cron, message: hit.message, target: hit.to,
        targets: hit.targets && hit.targets.length ? hit.targets : [hit.to],
        trusted: !!hit.trusted, owner: hit.owner || owner,
        enabled: !!hit.enabled, delete_after_run: !!hit.delete_after_run,
      };
    } else {
      hit = (d.reminders || []).find(x => String(x.id) === String(id));
      if (hit) {
        const once = hit.kind !== "cron";
        f = {
          ...f, id: String(hit.id), kind: "reminder", name: "提醒",
          freq: once ? "once" : "custom", cron: hit.cron || "",
          message: hit.message, target: hit.target, targets: [hit.target], trusted: false,
          owner: owner, enabled: true, delete_after_run: once,
        };
        if (once && hit.next_run) {
          const dt = new Date(hit.next_run * 1000);
          const p = n => String(n).padStart(2, "0");
          f.date = dt.getFullYear() + "-" + p(dt.getMonth() + 1) + "-" + p(dt.getDate());
          f.time = p(dt.getHours()) + ":" + p(dt.getMinutes());
        }
      }
    }
  }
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
  return {
    id: cronCurrentId || "",
    kind: val("crKind"),
    name: name,
    freq: val("crFreq"),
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
    delete_after_run: cronCurrentDelete,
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
  const pv = await doPost("api/cron/preview",
    { action: "toggle", kind: "agent_turn", id: id, enabled: enabled });
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const r = await doPost("api/cron/toggle", {
    kind: "agent_turn", id: id, enabled: enabled,
    confirm_token: pv.data.confirm_token, confirm_nonce: pv.data.confirm_nonce,
  });
  if (r.status !== 200) {
    toast("失败：" + (r.data.detail || JSON.stringify(r.data)), "err");
    return;
  }
  toast((enabled ? "已启用：" : "已停用：") + id);
  load();
}

async function cronRun(id) {
  const ok = await confirmDialog("确认试跑",
    '<div class="mfield"><span class="mfield__label">' + esc(id) + "</span>" +
    '<div class="mfield__hint">试跑会真实执行引擎/工具并投递结果，once 任务成功后会被停用。</div></div>',
    "确认试跑");
  if (!ok) return;
  const pv = await doPost("api/cron/preview", { action: "run", kind: "agent_turn", id: id });
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const r = await doPost("api/cron/run", {
    id: id,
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
  const pv = await doPost("api/cron/preview", { action: "delete", kind: kind, id: id });
  if (pv.status !== 200) {
    toast("失败：" + (pv.data.detail || JSON.stringify(pv.data)), "err");
    return;
  }
  const r = await doPost("api/cron/delete", {
    kind: kind, id: id,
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

function renderBackup(d) {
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
</script>
</body>
</html>"""
