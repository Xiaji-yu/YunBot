"""自包含管理页面的 HTML 模板与内联资源组装。

CSS/JS 保持内联，避免运行时静态文件依赖；模板使用 raw string，确保转义原样交给浏览器。
"""

from .web_page_parts import _SCRIPT, _STYLE

_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>YunBot 总览</title>
<script>
(function(){try{var v=localStorage.getItem("yunbot_ui_theme");document.documentElement.dataset.theme=v==="classic"?"classic":"blueprint";}catch(e){document.documentElement.dataset.theme="blueprint";}})();
</script>
<style>__YUNBOT_WEB_PAGE_STYLE__</style>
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
    <div class="theme-switch hdr__theme" role="group" aria-label="界面主题">
      <button type="button" class="theme-switch__btn" data-theme-set="blueprint" aria-pressed="true" onclick="setTheme('blueprint')">蓝图</button>
      <button type="button" class="theme-switch__btn" data-theme-set="classic" aria-pressed="false" onclick="setTheme('classic')">经典</button>
    </div>
    <a class="hdr__beta" id="betaLink" href="/agent-beta/" aria-label="切换到新版界面" hidden>新版</a>
    <button class="btn hdr__btn" id="pwdBtn" onclick="openPasswordModal()" hidden><span>修改密码</span></button>
    <button class="btn" id="logoutBtn" onclick="logout()" hidden><span>退出</span></button>
  </div>
</header>
<div class="hatch"></div>

<!-- 登录门：全屏面板 + 四角准星 + 侧刻度尺 + 延伸线（对位标记语言，版式参照 xiaji-home） -->
<div id="login" class="gate">
  <div class="gate__tag mono">&#9679; YunBot</div>
  <div class="gate__tag gate__tag--r mono">PRIVATE AREA &middot; 内部</div>
  <span class="gate__foot mono">QQ BOT AGENT &middot; CONTROL</span>
  <span class="gate__foot gate__foot--r mono">&#9679; SECURED &middot; PASSWORD 认证</span>
  <div class="theme-switch gate__theme" role="group" aria-label="界面主题">
    <button type="button" class="theme-switch__btn" data-theme-set="blueprint" aria-pressed="true" onclick="setTheme('blueprint')">蓝图线条</button>
    <button type="button" class="theme-switch__btn" data-theme-set="classic" aria-pressed="false" onclick="setTheme('classic')">经典墨绿</button>
  </div>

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
          <span>PASSWORD + 2FA 登录</span>
        </div>

        <h1 class="gate__welcome">欢迎回来</h1>
        <p class="gate__sub">输入访问密码与 2FA 验证码进入控制台；首次登录需先修改初始密码。</p>

        <div class="gate__labelrow">
          <label class="gate__label mono" for="tok">访问密码</label>
          <span class="gate__labelen mono">PASSWORD</span>
        </div>
        <div class="gate__field" id="gateField" onanimationend="gateErrorEnd()">
          <input id="tok" class="gate__input" type="password" placeholder="输入访问密码"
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
        <p class="gate__caps mono">开启写面（AGENT_WEB_WRITE=1）且 2FA 开启时必填 &middot; 私聊 bot 发「/2fa」获取或「/2fa off」关闭 &middot; 只读部署可留空</p>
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
          <a class="gate__beta" href="/agent-beta/">切换到新版 &rarr;</a>
        </div>
      </form>
    </div>
  </section>
</div>

<!-- 修改密码 / 首次登录强制改密：独立弹层（强制态不可取消、不可点遮罩关闭） -->
<div id="pwdModal" class="gate pwdmodal" role="dialog" aria-modal="true" aria-labelledby="pwdModalWelcome" hidden>
  <span class="gate__tag mono">&#9679; YunBot 账户安全</span>
  <span class="gate__tag gate__tag--r mono">PRIVATE AREA &middot; 内部</span>
  <div class="theme-switch gate__theme" role="group" aria-label="界面主题">
    <button type="button" class="theme-switch__btn" data-theme-set="blueprint" aria-pressed="true" onclick="setTheme('blueprint')">蓝图线条</button>
    <button type="button" class="theme-switch__btn" data-theme-set="classic" aria-pressed="false" onclick="setTheme('classic')">经典墨绿</button>
  </div>
  <section class="gate__panel">
    <div class="gate__card">
      <form class="gate__form" id="pwdForm" onsubmit="return savePassword(event)">
        <header class="gate__bar mono">
          <span id="pwdModalTitle">修改访问密码</span>
          <span id="pwdModalMode">PASSWORD</span>
        </header>
        <div class="gate__no mono">
          <span>02 &middot; PASSWORD</span>
          <span>本机持久化 &middot; 不随更新覆盖</span>
        </div>
        <h1 class="gate__welcome" id="pwdModalWelcome">修改访问密码</h1>
        <p class="gate__sub" id="pwdModalSub">输入当前密码并设置新密码；新密码至少 12 位，保存在服务端 data/state。</p>

        <div class="gate__labelrow">
          <label class="gate__label mono" for="pwdCur">当前密码</label>
          <span class="gate__labelen mono">CURRENT</span>
        </div>
        <div class="gate__field">
          <input id="pwdCur" class="gate__input" type="password" placeholder="输入当前访问密码" autocomplete="current-password" spellcheck="false">
        </div>

        <div class="gate__labelrow" style="margin-top:18px">
          <label class="gate__label mono" for="pwdNew">新密码</label>
          <span class="gate__labelen mono">NEW PASSWORD</span>
        </div>
        <div class="gate__field">
          <input id="pwdNew" class="gate__input" type="password" placeholder="至少 12 位，不含空白" autocomplete="new-password" spellcheck="false">
        </div>

        <div class="gate__labelrow" style="margin-top:18px">
          <label class="gate__label mono" for="pwdConfirm">确认新密码</label>
          <span class="gate__labelen mono">CONFIRM</span>
        </div>
        <div class="gate__field">
          <input id="pwdConfirm" class="gate__input" type="password" placeholder="再次输入新密码" autocomplete="new-password" spellcheck="false">
        </div>
        <p class="gate__caps mono">12&ndash;128 位 ASCII 可见字符 &middot; 修改后其他旧会话失效</p>
        <div id="pwdErr" class="gate__err" role="alert"></div>

        <button class="gate__submit" id="pwdSubmit" type="submit">保存新密码</button>
        <div class="gate__row mono">
          <button type="button" class="pwd-cancel" id="pwdCancel" onclick="closePwdModal()">取消</button>
          <span>密码仅保存为加盐摘要</span>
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

<script>__YUNBOT_WEB_PAGE_SCRIPT__</script>
</body>
</html>"""

# Keep the style and script inline: the management page must remain usable offline.
_PAGE = _PAGE.replace("__YUNBOT_WEB_PAGE_STYLE__", _STYLE, 1)
_PAGE = _PAGE.replace("__YUNBOT_WEB_PAGE_SCRIPT__", _SCRIPT, 1)
