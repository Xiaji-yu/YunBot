"""自包含管理页面的内联样式。"""

_STYLE = r"""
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
.nebwrap{display:flex;flex-direction:column;gap:10px;width:min(96vw,1920px);
  margin-left:50%;transform:translateX(-50%)}
.nebhd{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.nebhd .mono{color:var(--muted)}
.nebhd .btn{margin-left:0}
.nebhd .btn:first-of-type{margin-left:auto}
.nebbody{display:block}
.nebcanvas{position:relative;height:min(74vh,820px);min-height:420px;border:1px solid #1a2b3c;
  background:#04060c;overflow:hidden;touch-action:none;cursor:grab;
  box-shadow:inset 0 0 60px rgba(0,0,0,.65)}
.nebcanvas:active{cursor:grabbing}
.nebcanvas canvas{position:absolute;left:0;top:0;width:100%;height:100%;display:block}
/* 覆盖层只用来画 hover 高亮：不设 pointer-events:none 它会吃掉所有
   pointerdown/pointermove，主画布上的拖动/滚轮/点击全部失效（实测踩过） */
.nebcanvas canvas#nebCv2{pointer-events:none}
.nebhud{position:absolute;inset:0;pointer-events:none;z-index:1;font-family:var(--mono);
  font-size:11px;letter-spacing:.14em;color:rgba(155,205,230,.62)}
.nebcorner{position:absolute;width:18px;height:18px;border-color:rgba(111,184,216,.55);
  border-style:solid;border-width:0}
.nebcorner--tl{left:12px;top:12px;border-left-width:1px;border-top-width:1px}
.nebcorner--tr{right:12px;top:12px;border-right-width:1px;border-top-width:1px}
.nebcorner--bl{left:12px;bottom:12px;border-left-width:1px;border-bottom-width:1px}
.nebcorner--br{right:12px;bottom:12px;border-right-width:1px;border-bottom-width:1px}
.nebcrosshair{position:absolute;left:50%;top:50%;width:18px;height:18px;margin:-9px 0 0 -9px;opacity:.45}
.nebcrosshair::before,.nebcrosshair::after{content:'';position:absolute;background:rgba(170,225,245,.85)}
.nebcrosshair::before{left:8px;top:0;width:1px;height:18px}
.nebcrosshair::after{left:0;top:8px;width:18px;height:1px}
.nebhud__aim{position:absolute;left:38px;top:28px;color:rgba(170,225,245,.72)}
.nebhud__zoom{position:absolute;right:38px;top:28px;color:rgba(255,211,132,.72)}
.nebhud__pos{position:absolute;right:38px;bottom:28px;color:rgba(170,225,245,.62)}
.nebtip{position:absolute;left:38px;bottom:28px;color:#9fc5d8;font-size:12px;letter-spacing:.1em;
  line-height:1.75;pointer-events:none;text-shadow:0 0 10px rgba(0,0,0,.8)}
.nebcard{position:absolute;left:10px;top:10px;z-index:2;border:1px solid #245069;
  background:rgba(6,12,22,.9);color:#d5e8f2;padding:7px 10px;font-size:10px;line-height:1.7;
  min-width:172px;pointer-events:none;box-shadow:0 0 18px rgba(30,100,140,.25)}
.nebcard:empty{display:none}
.nebcard b{color:#f4ecd6}
.nebcard i{color:#80a8bd;font-style:normal}
.nebhud__detail{position:absolute;left:16px;top:16px;z-index:3;display:none;
  width:min(300px,calc(100% - 32px));max-height:calc(100% - 32px);overflow:auto;
  border:1px solid rgba(92,176,212,.45);background:rgba(5,11,20,.94);
  color:#d6e6f0;padding:11px 12px;font-size:12px;line-height:1.65;
  box-shadow:0 0 28px rgba(20,80,120,.35);backdrop-filter:blur(4px)}
.nebhud__detail--open{display:block}
.nebhud__detail .nebdhd{border-bottom-color:#1a3548}
.nebhud__detail .nebdhd b{color:#eef7fc}
.nebhud__detail .nebdrow{border-bottom-color:rgba(92,176,212,.14)}
.nebhud__detail .nebdrow u,.nebhud__detail .nebdmeta{color:#7fa7bd}
.nebhud__detail .nebdtxt{color:#d6e6f0}
.nebhud__detail .nebdph{color:#86a9bc}
.nebhud__detail .btn{background:transparent;border-color:#2c5068;color:#cde4f0}
.nebdetail{border:1px solid #1a3548;background:#07101c;color:#d6e6f0;padding:11px 12px;
  height:min(74vh,820px);min-height:420px;overflow:auto;font-size:12px;line-height:1.65}
/* 详情区外壳：桌面隐藏；窄屏变可折叠底部区（默认收起） */
.nebsheet{display:none;flex-direction:column;min-width:0}
.nebsheet__bar{display:none}
.nebsheet__hint{font-style:normal;color:var(--muted)}
.nebdhd{display:flex;align-items:center;gap:8px;margin:0 0 9px;padding-bottom:7px;
  border-bottom:1px solid var(--line-soft)}
.nebdhd b{font-size:12px;font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis}
.nebdhd .btn{margin-left:auto;padding:3px 8px;font-size:10px}
.nebdrow{padding:7px 0;border-bottom:1px solid rgba(92,176,212,.14)}
.nebdrow:last-child{border-bottom:0}
.nebdrow u{display:block;text-decoration:none;color:#7fa7bd;font-size:10px;
  font-family:var(--mono);letter-spacing:.08em;margin:0 0 3px}
.nebdtxt{white-space:pre-wrap;word-break:break-word;color:#d6e6f0}
.nebdmeta{color:#7fa7bd;font-size:10px;margin:9px 0 0;letter-spacing:.04em}
.nebdph{color:#86a9bc;font-size:11px}
.neblegend{display:flex;gap:16px;flex-wrap:wrap;color:var(--muted)}
.neblegend span{display:flex;align-items:center;gap:6px}
.nebdot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#8a8782}
.nebdot--fact{background:#f4ecd6;box-shadow:0 0 6px #f4ecd6}
.nebdot--session{background:#7dc4e8;box-shadow:0 0 5px #7dc4e8}
.nebdot--user{background:#ffd384;box-shadow:0 0 7px #ffd384}
.nebdot--orbit{background:#5e84a8}
.nebgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));
  border-top:1px solid var(--line)}
.nebcell{padding:9px 12px 9px 0;border-bottom:1px solid var(--line)}
.nebcell b{display:block;font-family:var(--mono);font-size:15px}
.nebcell i{display:block;font-style:normal;font-size:11px;color:var(--muted)}
@media (max-width:900px){
  .nebsheet{display:flex}
  .nebhud__detail{display:none!important}
  .nebdetail{height:auto;max-height:340px;min-height:0}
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
.gate__tag--r{top:64px;left:auto;right:clamp(24px,5vw,72px);color:var(--muted)}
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
  display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px 12px;
  font-size:11.5px;color:var(--muted)}
.gate__row a{color:var(--ink-soft);text-decoration:none}
.gate__row a:hover{color:var(--ink);text-decoration:underline}
.gate__row .gate__beta{display:inline-flex;align-items:center;min-height:44px;padding:0 2px;
  color:var(--ink);text-decoration:underline;text-underline-offset:3px;font-weight:600}
.gate__row .gate__beta:hover{color:var(--ink)}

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
/* 页面切入：JS 给目标容器挂 .view--enter，并给子元素写 [data-enter-item] 与 --enter-i；
   子元素按序号依次由下向上归位（opacity + translateY），总时长随条目封顶 <= 0.8s */
@keyframes view-rise{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:translateY(0)}}
.view--enter [data-enter-item]{animation:view-rise .34s var(--ease) both;
  animation-delay:calc(var(--enter-i,0) * 45ms)}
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
  .nebcanvas{height:min(64dvh,560px);min-height:360px}
  .nebhud__aim{left:26px;top:20px;font-size:9px}
  .nebhud__zoom{right:26px;top:20px;font-size:9px}
  .nebhud__pos{right:26px;bottom:20px;font-size:9px}
  .nebtip{left:26px;bottom:20px;font-size:9px}
  .nebcorner--tl,.nebcorner--bl{left:8px}
  .nebcorner--tr,.nebcorner--br{right:8px}
  .nebcorner--tl,.nebcorner--tr{top:8px}
  .nebcorner--bl,.nebcorner--br{bottom:8px}
  /* 星云详情改可折叠底部区：默认收起（只留 44px 折叠条），点一个点或点条展开 */
  .nebsheet{display:flex;position:sticky;bottom:0;z-index:5;background:#050a12}
  .nebsheet__bar{display:flex;align-items:center;justify-content:space-between;gap:10px;
    width:100%;min-height:44px;padding:8px 12px;background:#0a1522;
    border:1px solid #1c3750;color:#cfe2ef;cursor:pointer;text-align:left}
  .nebsheet__hint{color:#7fa7bd}
  .nebsheet:not(.nebsheet--open) .nebdetail{display:none}
  .nebsheet--open .nebdetail{height:auto;max-height:46dvh;min-height:0;border-top:0}
}
@media (max-width:360px){
  /* 极窄屏（320px）三列仍会互相贴住：状态行让位，页面内「协议端」卡片仍可见在线状态 */
  .hdr__right{display:none}
  #logoutBtn{padding:0 10px}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.001ms!important;animation-delay:0s!important;transition-duration:.001ms!important}
  /* 减弱动态：不播放子元素上浮，不保留透明/位移首帧，内容始终可见 */
  .view--enter [data-enter-item]{animation:none!important;opacity:1!important;transform:none!important}
}

/* 主题切换（蓝图线条 / 经典墨绿，与新版共用 localStorage 键） ---------------- */
.theme-switch{display:inline-flex;align-items:center;gap:1px;padding:1px;
  border:1px solid var(--line);background:var(--paper);border-radius:2px}
.theme-switch__btn{border:0;background:transparent;color:var(--ink-soft);
  font-family:var(--sans);font-size:11px;font-weight:600;line-height:1;
  padding:6px 9px;cursor:pointer;min-height:28px;white-space:nowrap}
.theme-switch__btn:hover{background:var(--paper-2);color:var(--ink)}
.theme-switch__btn[aria-pressed="true"]{background:var(--ink);color:var(--paper)}
.hdr__theme{flex:0 0 auto}
.gate__theme{position:absolute;top:18px;right:clamp(24px,5vw,72px);z-index:2}
.hdr__btn{padding:0 12px}
.hdr__beta{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;
  height:44px;min-width:44px;padding:0 10px;border:1px solid var(--line-soft);
  background:var(--paper);color:var(--ink);font-family:var(--mono);font-size:11px;
  letter-spacing:.08em;text-decoration:none;white-space:nowrap;
  transition:border-color .2s var(--ease),background-color .2s var(--ease),color .2s var(--ease)}
.hdr__beta:hover,.hdr__beta:focus-visible{border-color:var(--ink);background:var(--ink);color:var(--paper)}
.pwdmodal{z-index:120;align-items:flex-start;overflow-y:auto;padding:24px}
.pwdmodal .gate__panel{margin-top:auto;margin-bottom:auto}
.pwd-cancel{border:0;background:none;color:var(--ink-soft);font:inherit;
  letter-spacing:inherit;text-transform:none;padding:0;cursor:pointer;text-decoration:underline;
  text-underline-offset:3px}
.pwdmodal .gate__welcome{font-size:clamp(22px,4vw,28px)}
.pwdmodal .gate__form{padding-top:26px}
.pwdmodal .gate__submit{margin-top:26px}

@media (max-width:760px){
  .gate__theme{top:16px;right:16px}
  .gate__theme .theme-switch__btn{padding:8px 10px;min-height:36px}
}
@media (max-width:640px){
  .hdr__in{gap:5px}
  .hdr__right{display:none}
  .hdr__theme .theme-switch__btn{padding:0 6px;font-size:10px;min-height:36px}
  .hdr__beta{padding:0 8px;font-size:10.5px}
  #pwdBtn,#logoutBtn{height:44px;padding:0 8px}
  .pwdmodal{padding:14px 12px}
  .pwdmodal .gate__form{padding:18px 14px 14px}
  .pwdmodal .gate__welcome{font-size:20px}
}
@media (max-width:360px){
  .hdr__mark{display:none}
  .hdr__in{gap:4px}
  .hdr__theme .theme-switch__btn{padding:0 4px}
  #pwdBtn,#logoutBtn{padding:0 7px}
}

/* 经典墨绿备案主题：在旧版页面也可切回原配色与圆角 ------------------------- */
html[data-theme="classic"]{
  --paper:#f5f7f6; --paper-2:#edf2f0; --ink:#142a26; --ink-soft:#364f49;
  --muted:#5c706b; --line:#748881; --line-soft:#dce6e2; --white:#ffffff;
  --alert:#a33a2b; --accent:#08745c; --accent-soft:#def3ea;
}
html[data-theme="classic"] .gate{
  background-image:radial-gradient(circle,rgba(8,116,92,.10) 1px,transparent 1.1px);
}
html[data-theme="classic"] .gate__card{
  border-radius:12px;overflow:hidden;border-color:var(--line-soft);
  box-shadow:0 18px 50px -30px rgb(24 32 29/.55)
}
html[data-theme="classic"] .panel{border-color:var(--line-soft);border-radius:12px;
  overflow:hidden;box-shadow:0 2px 5px rgb(12 61 47/.05)}
html[data-theme="classic"] .btn{border-radius:7px}
html[data-theme="classic"] .tab{border-radius:7px}
html[data-theme="classic"] .gate__submit{border-radius:7px;letter-spacing:.12em;text-indent:.12em}
html[data-theme="classic"] .theme-switch{border-radius:7px;border-color:var(--line-soft)}
html[data-theme="classic"] .theme-switch__btn[aria-pressed="true"]{background:var(--accent);color:var(--paper)}
html[data-theme="classic"] .pwdmodal .gate__form{padding:26px 28px 20px}
html[data-theme="classic"] .hdr{border-bottom-color:var(--line-soft)}

"""
